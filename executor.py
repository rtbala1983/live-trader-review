#!/usr/bin/env python3
"""Tradier paper executor — emulated bracket orders + watchdog.

Tradier has no native bracket/OCO order, so the bracket is emulated:
  1. place entry (market, day)
  2. wait for fill -> record fill price
  3. compute risk R from hourly ATR(14): R = max(atr_stop_mult * ATR, min_r_pct * entry)
  4. immediately place the stop-loss (entry - R) as a resting GTC broker order
     (GTC so it survives overnight/weekends — positions are held until the
     stop or the targets exit them; there is no EOD flatten)

Exits are adaptive (InvexGlobal-style R-multiples), enforced in software by
the per-minute watchdog (reconcile): the sandbox rejects a resting limit-sell
target while the stop order is already open for the same shares ("more shares
than your long position"), so only the stop rests at the broker.
  - T1 = entry + 1.6*R: sell half (qty>=2) and move the stop to breakeven;
    with 1 share, just move the stop to breakeven.
  - T2 = entry + 3.0*R: exit the rest at market.
Downside protection is always broker-side; targets are executed as market
exits by the loop.

The watchdog `reconcile()` runs every minute and repairs anything the
emulation left inconsistent: stop filled -> close record; T1/T2 levels hit ->
scale / exit at market; missing stop -> re-place; anything unrepairable gets
flattened.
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


def atr(symbol, n=None):
    """ATR(n) over the configured bar interval (default 1h, 1mo history).
    Interval/period/n come from config.json (atr_interval/atr_period/atr_n).
    Returns None if unavailable."""
    n = n or CFG.get("atr_n", 14)
    interval = CFG.get("atr_interval", "1h")
    period = CFG.get("atr_period", "1mo")
    import yfinance as yf
    import pandas as pd
    try:
        df = yf.download(symbol, period=period, interval=interval, progress=False,
                         auto_adjust=True, timeout=20)
    except Exception:
        return None
    if df is None or len(df) < n + 2:
        return None
    hi = df["High"]; lo = df["Low"]; cl = df["Close"]
    if isinstance(hi, pd.DataFrame):
        hi, lo, cl = hi.iloc[:, 0], lo.iloc[:, 0], cl.iloc[:, 0]
    prev_cl = cl.shift(1)
    tr = pd.concat([hi - lo, (hi - prev_cl).abs(), (lo - prev_cl).abs()], axis=1).max(axis=1)
    return float(tr.ewm(alpha=1 / n, adjust=False).mean().iloc[-1])


def entry_levels(symbol, ref_px):
    """Adaptive exit levels from ATR: R = max(atr_stop_mult*ATR, min_r_pct*ref).
    ATR uses the configured interval (default 1h). Falls back to min_r_pct
    if ATR unavailable."""
    atr_v = atr(symbol)
    r = CFG["atr_stop_mult"] * atr_v if atr_v else 0
    r = max(r, CFG["min_r_pct"] * ref_px)
    stop_px = round(ref_px - r, 2)
    t1_px = round(ref_px + CFG["t1_r_mult"] * r, 2)
    t2_px = round(ref_px + CFG["t2_r_mult"] * r, 2)
    return round(r, 2), stop_px, t1_px, t2_px


def enter_bracket(symbol, qty, tag=None, signal=None):
    """Place entry + adaptive bracket. Returns position record, or None if entry failed."""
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
    risk, stop_px, t1_px, t2_px = entry_levels(symbol, fill_px)

    # GTC so the stop survives overnight/weekends at the broker — positions
    # are held until the stop or target exits them (no EOD flatten).
    stop_o = T.place_order(acct, symbol, "sell", fill_qty, "stop",
                           stop=stop_px, duration="gtc",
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
        "target_price": t2_px,   # compat alias; real levels are t1_price/t2_price
        "risk": risk,
        "t1_price": t1_px,
        "t2_price": t2_px,
        "scaled": False,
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


def _move_stop(acct, pos, new_stop_px, new_qty, reason):
    """Cancel the working stop and re-place it at new_stop_px for new_qty (GTC).
    Returns (ok, action_msg)."""
    sym = pos["symbol"]
    if pos.get("stop_order_id"):
        T.cancel_order(acct, pos["stop_order_id"], prod=PROD)
    r = T.place_order(acct, sym, "sell", new_qty, "stop", stop=new_stop_px,
                      duration="gtc",
                      tag=f"{CFG['tag_prefix']}-{reason}-{int(time.time())}-stop",
                      prod=PROD)
    new_id = (r.get("order") or {}).get("id")
    if new_id:
        P.update_position(sym, stop_order_id=new_id, stop_price=new_stop_px,
                          qty=new_qty)
        return True, (f"{sym} [{pos.get('signal')}]: stop moved to {new_stop_px} "
                      f"for {new_qty} sh ({reason})")
    return False, f"{sym} [{pos.get('signal')}]: FAILED to move stop ({reason})"


def reconcile():
    """Watchdog: repair any inconsistency between tracked state and the broker.
    Stop-loss rests at the broker; T1/T2 targets are enforced in software:
    T1 (entry+1.6R) -> sell half (qty>=2) and move stop to breakeven;
    T2 (entry+3.0R) -> exit the rest at market.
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

        # stop filled -> close the record ONLY if the broker holds nothing.
        # A filled stop may have covered fewer shares than the tracked
        # position (stale/partial stop: ASX 2026-09-23, a 6-sh breakeven stop
        # filled against an 11-sh position and the old code closed all 11,
        # leaving 5 sh live with no stop and a blind tracker). When shares
        # remain, shrink the record to the remainder and fall through so the
        # missing-stop branch below re-places protection.
        if stop_st == "filled":
            if has_pos:
                remain = abs(broker_pos[sym])
                P.update_position(sym, qty=remain, stop_order_id=None)
                actions.append(f"{sym} [{pos.get('signal')}]: stop filled but "
                               f"broker still holds {remain} sh — record "
                               f"shrunk, re-placing stop")
            else:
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

        # T2 (entry + 3.0R) hit -> exit everything at market, cancel the stop
        px = last_price(sym)
        t2 = pos.get("t2_price") or pos.get("target_price")
        t1 = pos.get("t1_price")
        if px and t2 and px >= t2:
            P.update_position(sym, status="closing", close_reason="take-profit-T2",
                              close_price=px,
                              close_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
            flatten(sym)
            P.close_position(sym, "take-profit-T2", px)
            actions.append(f"{sym} [{pos.get('signal')}]: T2 hit @ {px}, exited")
            continue

        # T1 (entry + 1.6R) hit -> scale: sell half (qty>=2), move stop to breakeven
        if px and t1 and not pos.get("scaled") and px >= t1:
            qty = abs(broker_pos[sym])
            entry_px = pos["entry_price"]
            if qty >= 2:
                sell_qty = int(qty // 2)
                remain = qty - sell_qty
                # Move the stop FIRST: the broker rejects the scale-down sell
                # while the old full-qty stop is still open ("more shares than
                # your long position" — hit on ASX 2026-09-22). Cancel/replace
                # the stop, then sell into the freed-up order budget.
                ok, msg = _move_stop(acct, pos, round(entry_px, 2), remain, "t1-breakeven")
                sell_note = ""
                if ok:
                    r = T.place_order(acct, sym, "sell", sell_qty, "market",
                                      duration="day",
                                      tag=f"{CFG['tag_prefix']}-t1-scale", prod=PROD)
                    sell_id = (r.get("order") or {}).get("id")
                    try:
                        sell_st = (T.get_order(acct, sell_id, prod=PROD)
                                   .get("order", {}).get("status")) if sell_id else "unknown"
                    except Exception:
                        sell_st = "unknown"
                    if sell_st in ("rejected", "expired", "canceled"):
                        sell_note = (f" WARNING: t1-scale sell {sell_id} {sell_st} — "
                                     f"tracker/broker drift, reconcile manually")
                P.update_position(sym, scaled=True)
                actions.append(f"{sym} [{pos.get('signal')}]: T1 hit @ {px}, "
                               f"sold {sell_qty}, riding {remain} | {msg}{sell_note}")
            else:
                ok, msg = _move_stop(acct, pos, round(entry_px, 2), qty, "t1-breakeven")
                P.update_position(sym, scaled=True)
                actions.append(f"{sym} [{pos.get('signal')}]: T1 hit @ {px}, "
                               f"1 share -> stop to breakeven | {msg}")
            if not ok:
                flatten(sym, qty)
                P.close_position(sym, "t1-breakeven-failed-flattened")
                actions.append(f"{sym} [{pos.get('signal')}]: breakeven stop failed, flattened")
            continue

        # stop missing/rejected -> re-place it; give up and flatten if it won't stick
        if stop_st not in ("open", "partially_filled"):
            qty = abs(broker_pos[sym])
            r = T.place_order(acct, sym, "sell", qty, "stop", stop=pos["stop_price"],
                              duration="gtc",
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
