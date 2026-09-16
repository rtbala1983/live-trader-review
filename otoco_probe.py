#!/usr/bin/env python3
"""OTOCO sandbox probe — one-off, approved by Rtb for Monday 2026-09-14 morning.

Question: does Tradier's sandbox actually support class=otoco
(entry limit -> OCO pair: limit target + stop), per docs.tradier.com?

Plan: 1 share F. Leg0 = limit buy at ask+0.01 (fills immediately).
Leg1 = limit sell +4% (take-profit). Leg2 = stop sell -2% (stop-loss).
Verify: order accepted -> entry fills -> both children rest working.
Then cancel the complex order and flatten any residual position so the
account is left clean. Nothing is held.

Logs to otoco_probe.log; prints VERDICT lines at the end.
"""
import sys
import time
import json
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path.home() / "workspace/skills/tradier/bin"))
import tradier_api as T

LOG = HERE / "otoco_probe.log"
SYM = "F"


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def main():
    verdicts = []
    acct = T.get_account_id()
    log(f"account {acct}")

    q = T.get_quote(SYM)[0]
    ask = float(q.get("ask") or q.get("last") or 0)
    if not ask:
        log(f"no quote for {SYM}; abort")
        print("VERDICT: ABORT no-quote")
        return
    entry = round(ask + 0.01, 2)
    target = round(entry * 1.04, 2)
    stop = round(entry * 0.98, 2)
    log(f"quote ask={ask} -> entry limit {entry}, target {target}, stop {stop}")

    data = {
        "class": "otoco", "duration": "day", "tag": "otoco-probe-1",
        "symbol[0]": SYM, "side[0]": "buy", "quantity[0]": 1,
        "type[0]": "limit", "price[0]": entry,
        "symbol[1]": SYM, "side[1]": "sell", "quantity[1]": 1,
        "type[1]": "limit", "price[1]": target,
        "symbol[2]": SYM, "side[2]": "sell", "quantity[2]": 1,
        "type[2]": "stop", "stop[2]": stop,
    }
    r = T.api("POST", f"/accounts/{acct}/orders", data=data)
    log(f"place response: {json.dumps(r)[:500]}")
    oid = (r.get("order") or {}).get("id")
    if not oid:
        verdicts.append("FAIL otoco-not-accepted")
        log(f"OTOCO rejected: {json.dumps(r)[:300]}")
    else:
        verdicts.append("PASS otoco-accepted")
        log(f"complex order id {oid}")
        o = T.wait_for_fill(acct, oid, timeout=90)
        log(f"parent status after wait: {o.get('status')}")
        det = T.get_order(acct, oid)
        legs = T.as_list((det.get("order") or {}).get("leg"))
        log(f"legs: {json.dumps(legs)[:600]}")
        working = [l for l in T.as_list(
            T.api("GET", f"/accounts/{acct}/orders").get("orders", {}).get("order"))
            if l.get("status") in ("open", "pending")]
        log(f"working orders now: {[(w.get('id'), w.get('class'), w.get('type'), w.get('status')) for w in working]}")
        if o.get("status") == "filled":
            verdicts.append("PASS entry-filled")
        else:
            verdicts.append(f"WARN entry-status={o.get('status')}")
        # cleanup: cancel the whole complex order, then flatten leftovers
        T.cancel_order(acct, oid)
        log(f"cancel sent for {oid}")
        time.sleep(3)
        for p in T.get_positions(acct):
            if p.get("symbol") == SYM and float(p.get("quantity") or 0) > 0:
                qn = int(float(p["quantity"]))
                cr = T.place_order(acct, SYM, "sell", qn, "market",
                                   duration="day", tag="otoco-probe-flatten")
                log(f"flatten {SYM} x{qn}: {json.dumps(cr)[:200]}")
        time.sleep(5)
        left = [p for p in T.get_positions(acct) if p.get("symbol") == SYM]
        work2 = [w for w in T.as_list(
            T.api("GET", f"/accounts/{acct}/orders").get("orders", {}).get("order"))
            if w.get("status") in ("open", "pending")]
        if not left and not work2:
            verdicts.append("PASS cleanup-clean")
        else:
            verdicts.append(f"WARN leftover positions={left} working={len(work2)}")

    print("PROBE DONE")
    for v in verdicts:
        print(f"VERDICT: {v}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"PROBE ERROR: {type(e).__name__}: {e}")
        print(f"VERDICT: ERROR {type(e).__name__}")
