#!/usr/bin/env python3
"""Tradier paper executor — emulated bracket orders + watchdog.

Tradier has no native bracket/OCO order, so the bracket is emulated:
  1. place entry (market, day)
  2. wait for fill -> record fill price
  3. immediately place stop-loss (stop) + take-profit (limit) sell orders

The watchdog `reconcile()` runs every minute and repairs anything the
emulation left inconsistent: fills one exit -> cancels the other; a position
with missing exits gets them re-placed; anything unrepairable gets flattened.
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
    tgt_o = T.place_order(acct, symbol, "sell", fill_qty, "limit",
                          price=tgt_px, duration="day",
                          tag=tag + "-target", prod=PROD)
    rec = {
        "symbol": symbol, "qty": fill_qty, "signal": signal,
        "entry_order_id": entry_id, "entry_price": fill_px,
        "entry_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "stop_order_id": (stop_o.get("order") or {}).get("id"),
        "stop_price": stop_px,
        "target_order_id": (tgt_o.get("order") or {}).get("id"),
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
    Returns a list of human-readable actions taken."""
    acct = account()
    actions = []
    orders = _order_map(acct)
    broker_pos = {p.get("symbol"): float(p.get("quantity") or 0)
                  for p in T.get_positions(acct, prod=PROD)}

    for pos in P.open_positions():
        sym = pos["symbol"]
        stop = orders.get(str(pos.get("stop_order_id")), {})
        tgt = orders.get(str(pos.get("target_order_id")), {})
        stop_st, tgt_st = stop.get("status"), tgt.get("status")
        has_pos = abs(broker_pos.get(sym, 0)) > 0

        # one exit filled -> cancel the other, close the position record
        if stop_st == "filled" or tgt_st == "filled":
            winner = pos["stop_order_id"] if stop_st == "filled" else pos["target_order_id"]
            loser = pos["target_order_id"] if stop_st == "filled" else pos["stop_order_id"]
            T.cancel_order(acct, loser, prod=PROD)
            reason = "stop-loss" if stop_st == "filled" else "take-profit"
            px = pos["stop_price"] if stop_st == "filled" else pos["target_price"]
            P.close_position(sym, reason, px)
            actions.append(f"{sym} [{pos.get('signal')}]: {reason} filled, other exit canceled")
            continue

        # position gone but exits still working (manual close?) -> cancel exits
        if not has_pos:
            for oid in (pos.get("stop_order_id"), pos.get("target_order_id")):
                if orders.get(str(oid), {}).get("status") in ("open", "partially_filled"):
                    T.cancel_order(acct, oid, prod=PROD)
            P.close_position(sym, "position-gone-exits-canceled")
            actions.append(f"{sym} [{pos.get('signal')}]: no broker position, stale exits canceled")
            continue

        # orphan: position exists but an exit is missing/rejected -> re-place it
        missing = []
        if stop_st not in ("open", "partially_filled"):
            missing.append("stop")
        if tgt_st not in ("open", "partially_filled"):
            missing.append("target")
        if missing:
            qty = abs(broker_pos[sym])
            tag = f"{CFG['tag_prefix']}-repair-{int(time.time())}"
            if "stop" in missing:
                r = T.place_order(acct, sym, "sell", qty, "stop", stop=pos["stop_price"],
                                  duration="day", tag=tag + "-stop", prod=PROD)
                pos["stop_order_id"] = (r.get("order") or {}).get("id")
            if "target" in missing:
                r = T.place_order(acct, sym, "sell", qty, "limit", price=pos["target_price"],
                                  duration="day", tag=tag + "-target", prod=PROD)
                pos["target_order_id"] = (r.get("order") or {}).get("id")
            if pos["stop_order_id"] and pos["target_order_id"]:
                P.update_position(sym, stop_order_id=pos["stop_order_id"],
                                  target_order_id=pos["target_order_id"])
                actions.append(f"{sym} [{pos.get('signal')}]: re-placed missing exit(s) {missing}")
            else:
                flatten(sym, qty)
                P.close_position(sym, "exit-repair-failed-flattened")
                actions.append(f"{sym} [{pos.get('signal')}]: could not re-place exits, flattened")
    return actions
