#!/usr/bin/env python3
"""Full bracket self-test on Tradier sandbox (run during market hours).

1-share F emulated bracket -> verify stop+target working -> flatten ->
verify flat. Exits non-zero if the entry doesn't fill.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import executor as X
import positions as P

rec = X.enter_bracket("F", 1, tag="livetrader-selftest")
assert rec, "entry did not fill — run during market hours"
print("entered:", rec["symbol"], rec["qty"], "@", rec["entry_price"],
      "stop", rec["stop_price"], "target", rec["target_price"])

orders = X._order_map(X.account())
f_orders = [o for o in orders.values() if o.get("symbol") == "F"]
print("F orders:", [(o["id"], o["type"], o["status"]) for o in f_orders])
# stop rests at the broker; the take-profit is enforced in software by reconcile()
assert rec["stop_order_id"], "stop missing!"
print("reconcile:", X.reconcile())

X.flatten("F", rec["qty"])
P.close_position("F", "selftest-flatten")
orders = X._order_map(X.account())
left = [o for o in orders.values()
        if o.get("symbol") == "F" and o.get("status") in ("open", "partially_filled")]
pos = [p for p in X.T.get_positions(X.account()) if p.get("symbol") == "F"]
print("working orders left:", len(left), "| F position left:", pos)
assert not left and not pos, "not flat!"
print("SELFTEST PASS")
