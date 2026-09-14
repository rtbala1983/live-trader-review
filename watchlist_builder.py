#!/usr/bin/env python3
"""
watchlist_builder.py — Daily pre-screen -> minute-screener watchlist handoff.

Reads the v2 all-stocks screen output (latest_screen_all.json), takes the top-N
candidates from each of the 3 screeners, dedupes by ticker (keeping the best
score), and writes watchlist.json for the minute screener to consume.

Universe: all US common stocks, mid-cap and above (market cap >= $2B).
No price filter, no S&P 500 restriction. The v2 screen itself is never
modified; this only reads its output.
"""
import json
import os
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
GOAL_DIR = Path.home() / "workspace/goals/daily-swing-trade-stock-screen/hidden_files"
LATEST = GOAL_DIR / "latest_screen_all.json"
OUT = HERE / "watchlist.json"
SENTI_OUT = HERE / "sentiment.json"

TOP_N_PER_SCREENER = 10


def build(top_n=TOP_N_PER_SCREENER):
    if not LATEST.exists():
        raise FileNotFoundError(f"no v2 screen output at {LATEST}")
    age_h = (time.time() - os.path.getmtime(LATEST)) / 3600
    if age_h > 48:
        print(f"WARNING: {LATEST.name} is {age_h:.1f}h old — watchlist may be stale")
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
        "source": "v2 all-stocks screen (mid-cap+, no price filter, no S&P 500 restriction)",
        "count": len(best),
        "tickers": sorted(best.values(), key=lambda e: e["score"] or 0, reverse=True),
    }
    OUT.write_text(json.dumps(watchlist, indent=2))

    # StockTwits sentiment annotation (once daily; ~20 API calls, well under
    # the unauthenticated rate limit). Log-only: never gates entries.
    try:
        from stocktwits import score_watchlist
        syms = [e["ticker"] for e in watchlist["tickers"]]
        senti = score_watchlist(syms)
        SENTI_OUT.write_text(json.dumps(
            {"date": str(date.today()), "sentiment": senti}, indent=2))
        ok = sum(1 for v in senti.values() if "error" not in v)
        print(f"sentiment: {ok}/{len(senti)} tickers scored -> {SENTI_OUT.name}")
    except Exception as e:
        print(f"sentiment pull skipped: {type(e).__name__}: {e}")

    return watchlist


if __name__ == "__main__":
    wl = build()
    print(f"Wrote {OUT} — {wl['count']} tickers for {wl['date']}:")
    print(", ".join(e["ticker"] for e in wl["tickers"]))
