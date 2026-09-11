#!/usr/bin/env python3
"""
watchlist_builder.py — Daily pre-screen -> minute-screener watchlist handoff.

Reads the frozen v1 daily screen output (latest_screen.json), takes the top-N
candidates from each of the 3 screeners, dedupes by ticker (keeping the best
score), and writes watchlist.json for the minute screener to consume.

The v1 screen itself is never modified; this only reads its output.
"""
import json
from datetime import date
from pathlib import Path

GOAL_DIR = Path.home() / "workspace/goals/daily-swing-trade-stock-screen/hidden_files"
LATEST = GOAL_DIR / "latest_screen.json"
OUT = Path.home() / "workspace/live-trader/watchlist.json"

TOP_N_PER_SCREENER = 10


def build(top_n=TOP_N_PER_SCREENER):
    data = json.loads(LATEST.read_text())
    best = {}  # ticker -> entry
    for name, screener in data["screeners"].items():
        cands = sorted(screener.get("candidates", []),
                       key=lambda c: c.get("score", 0), reverse=True)[:top_n]
        for c in cands:
            t = c["ticker"]
            entry = {"ticker": t, "score": c.get("score"),
                     "setup": c.get("setup"), "screener": name,
                     "price": c.get("price"), "rsi14": c.get("rsi14")}
            if t not in best or (c.get("score", 0) or 0) > (best[t]["score"] or 0):
                best[t] = entry
    watchlist = {
        "date": str(date.today()),
        "source": "daily-swing-trade-screen v1 (frozen)",
        "count": len(best),
        "tickers": sorted(best.values(), key=lambda e: e["score"] or 0, reverse=True),
    }
    OUT.write_text(json.dumps(watchlist, indent=2))
    return watchlist


if __name__ == "__main__":
    wl = build()
    print(f"Wrote {OUT} — {wl['count']} tickers for {wl['date']}:")
    print(", ".join(e["ticker"] for e in wl["tickers"]))
