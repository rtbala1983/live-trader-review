#!/usr/bin/env python3
"""Tradier paper executor — emulated bracket orders + watchdog.

Tradier has no native bracket/OCO order, so the bracket is emulated:
  1. place entry (market, day)
  2. wait for fill -> record fill price
  3. immediately place the stop-loss as a resting broker order

The take-profit is enforced in software by the per-minute watchdog
(reconcile): the sandbox rejects a resting limit-sell target while the stop
order is already open for the same shares ("more shares than your long
position"), so only the stop rests at the broker. Downside protection is
always broker-side; the target is executed as a market exit by the loop.

The watchdog `reconcile()` runs every minute and repairs anything the
emulation left inconsistent: stop filled -> close record; target level hit ->
market exit + cancel stop; missing stop -> re-place; anything unrepairable
gets flattened.
"""
import sys
import time
import json
from pathlib import Path

sys.path.insert(0, str(Path.home() / "workspace/skills/tradier/bin"))
sys.path.insert(0, str(Path(__file__).parent))
import tradier_api as T
import positions as P

CFG = json.loads((Path(__file__).parent / "config.json").read_text())
PROD = CFG.get("env", "sandbox") == "live"
_acct = None


def account():
    global _acct
    if _acct is None:
        _acct = T.get_account_id(prod=PROD)
    return _acct


def last_price(symbol):
    q = T.get_quote(symbol, prod=PROD)
    if not q:
        return None
    return float(q[0].get("last") or q[0].get("close") or 0)


def enter_bracket(symbol, qty, stop_pct=None, target_pct=None, tag=None, signal=None):
    """Place entry + stop + target. Returns position record, or None if entry failed."""
    stop_pct = CFG["stop_pct"] if stop_pct is None else stop_pct
    target_pct = CFG["target_pct"] if target_pct is None else target_pct
    tag = tag or f"{CFG['tag_prefix']}-{int(time.time())}"
    acct = account()

    entry = T.place_order(acct, symbol, "buy", qty, "market",
                          duration="day", tag=tag + "-entry", prod=PROD)
    entry_id = (entry.get("order") or {}).get("id")
    if not entry_id:
        return None
    filled = T.wait_for_fill(acct, entry_id, timeout=CFG["entry_timeout_s"], prod=PROD)
    if filled.get("status") != "filled":
        T.cancel_order(acct, entry_id, prod=PROD)
        return None
    fill_px = float(filled.get("avg_fill_price") or filled.get("price") or 0)
    fill_qty = float(filled.get("exec_quantity") or qty)
    stop_px = round(fill_px * (1 - stop_pct), 2)
    tgt_px = round(fill_px * (1 + target_pct), 2)

    stop_o = T.place_order(acct, symbol, "sell", fill_qty, "stop",
                           stop=stop_px, duration="day",
                           tag=tag + "-stop", prod=PROD)
    # NOTE: the take-profit is NOT placed as a resting order. The sandbox
    # rejects a limit-sell target while the stop is open for the same shares
    # ("more shares than your long position"). The watchdog enforces the
    # target in software instead (see reconcile).
    rec = {
        "symbol": symbol, "qty": fill_qty, "signal": signal,
        "entry_order_id": entry_id, "entry_price": fill_px,
        "entry_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "stop_order_id": (stop_o.get("order") or {}).get("id"),
        "stop_price": stop_px,
        "target_order_id": None,
        "target_price": tgt_px,
        "status": "open",
    }
    P.add_position(rec)
    return rec


def _order_map(acct):
    return {str(o.get("id")): o for o in T.get_orders(acct, prod=PROD, include_tags=True)}


def flatten(symbol, qty=None):
    """Cancel all working orders for symbol and market-close any position."""
    acct = account()
    for oid, o in _order_map(acct).items():
        if o.get("symbol") == symbol and o.get("status") in ("open", "partially_filled"):
            T.cancel_order(acct, oid, prod=PROD)
    if qty is None:
        for p in T.get_positions(acct, prod=PROD):
            if p.get("symbol") == symbol:
                qty = abs(float(p.get("quantity") or 0))
    if qty:
        side = "sell"
        T.place_order(acct, symbol, side, qty, "market", duration="day",
                      tag=f"{CFG['tag_prefix']}-flatten", prod=PROD)


def reconcile():
    """Watchdog: repair any inconsistency between tracked state and the broker.
    Stop-loss rests at the broker; the take-profit is enforced in software:
    when the quote reaches the target level, exit at market and cancel the stop.
    Returns a list of human-readable actions taken."""
    acct = account()
    actions = []
    orders = _order_map(acct)
    broker_pos = {p.get("symbol"): float(p.get("quantity") or 0)
                  for p in T.get_positions(acct, prod=PROD)}
    now = time.time()

    # finish any exit that was interrupted mid-flight ("closing" records)
    for pos in [p for p in load_all() if p.get("status") == "closing"]:
        sym = pos["symbol"]
        has_pos = abs(broker_pos.get(sym, 0)) > 0
        if not has_pos:
            P.close_position(sym, pos.get("close_reason") or "take-profit",
                             pos.get("close_price"))
            actions.append(f"{sym} [{pos.get('signal')}]: exit confirmed filled")
            continue
        # exit order still pending after 5 min -> retry the flatten
        try:
            closed_at = time.mktime(time.strptime(pos.get("close_time", ""),
                                                  "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, TypeError):
            closed_at = now
        if now - closed_at > 300:
            flatten(sym)
            P.update_position(sym, close_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
            actions.append(f"{sym} [{pos.get('signal')}]: exit still pending, re-flattened")

    for pos in P.open_positions():
        sym = pos["symbol"]
        stop = orders.get(str(pos.get("stop_order_id")), {})
        stop_st = stop.get("status")
        has_pos = abs(broker_pos.get(sym, 0)) > 0

        # stop filled -> close the record (target was software-only, nothing to cancel)
        if stop_st == "filled":
            P.close_position(sym, "stop-loss", pos["stop_price"])
            actions.append(f"{sym} [{pos.get('signal')}]: stop-loss filled")
            continue

        # position gone but stop still working (manual close?) -> cancel stop
        if not has_pos:
            if stop_st in ("open", "partially_filled"):
                T.cancel_order(acct, pos.get("stop_order_id"), prod=PROD)
            P.close_position(sym, "position-gone-stop-canceled")
            actions.append(f"{sym} [{pos.get('signal')}]: no broker position, stale stop canceled")
            continue

        # take-profit level hit -> market exit, cancel the stop
        px = last_price(sym)
        if px and px >= pos["target_price"]:
            P.update_position(sym, status="closing", close_reason="take-profit",
                              close_price=px,
                              close_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
            flatten(sym)
            P.close_position(sym, "take-profit", px)
            actions.append(f"{sym} [{pos.get('signal')}]: take-profit hit @ {px}, stop canceled")
            continue

        # stop missing/rejected -> re-place it; give up and flatten if it won't stick
        if stop_st not in ("open", "partially_filled"):
            qty = abs(broker_pos[sym])
            r = T.place_order(acct, sym, "sell", qty, "stop", stop=pos["stop_price"],
                              duration="day",
                              tag=f"{CFG['tag_prefix']}-repair-{int(now)}-stop",
                              prod=PROD)
            new_id = (r.get("order") or {}).get("id")
            if new_id:
                P.update_position(sym, stop_order_id=new_id)
                actions.append(f"{sym} [{pos.get('signal')}]: re-placed missing stop")
            else:
                flatten(sym, qty)
                P.close_position(sym, "stop-repair-failed-flattened")
                actions.append(f"{sym} [{pos.get('signal')}]: could not re-place stop, flattened")
    return actions


def load_all():
    return P.load()["positions"]
