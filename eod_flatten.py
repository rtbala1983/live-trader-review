"""EOD flatten: market-close every open/closing position and mark records closed."""
import sys, time
sys.path.insert(0, "/home/hatch/workspace/live-trader")
import executor, positions as P

done = []
for pos in [p for p in executor.load_all() if p.get("status") in ("open", "closing")]:
    sym, qty = pos["symbol"], pos.get("qty")
    try:
        executor.flatten(sym, qty)
        P.close_position(sym, "eod-flatten", None)
        done.append(f"{sym} x{qty}")
    except Exception as e:
        print(f"ERROR flattening {sym}: {e}", file=sys.stderr)
time.sleep(3)
remaining = [p["symbol"] for p in executor.load_all() if p.get("status") in ("open", "closing")]
print("FLATTENED:", ", ".join(done) if done else "none")
print("REMAINING_OPEN:", ", ".join(remaining) if remaining else "none")
