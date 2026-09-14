#!/usr/bin/env python3
"""stocktwits.py — StockTwits social-sentiment pull for the live-trader.

Uses the public (unauthenticated) StockTwits API:
  streams/symbol/<SYM>.json  ->  recent messages tagging $SYM
Each message carries entities.sentiment.basic = "Bullish" | "Bearish" | None
(user-tagged; untagged messages count as neutral).

get_sentiment(symbol) -> {
  "symbol": ..., "as_of": iso-utc, "messages": n,
  "bullish": b, "bearish": s, "neutral": u,
  "score": (b - s) / max(1, b + s),   # -1..+1 over tagged messages only
  "sample": [{"body","sentiment","created_at"} ... up to 5],
}
On any failure returns {"symbol":..., "error": ...} — callers must tolerate it
(sentiment is an annotation, never a gate).

Rate limits: unauthenticated callers get roughly ~200 req/hour. This module is
designed for ONCE-DAILY use (morning watchlist annotation), NOT per-minute
polling inside the trading loop.
"""
import json
import time
import urllib.request
import urllib.parse
from datetime import datetime, timezone

API = "https://api.stocktwits.com/api/2/streams/symbol/{sym}.json?limit={limit}"
TIMEOUT = 15


def fetch_messages(symbol, limit=30):
    url = API.format(sym=urllib.parse.quote(symbol.upper()), limit=limit)
    req = urllib.request.Request(
        url, headers={"User-Agent": "live-trader-sentiment/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = json.load(r)
    if data.get("response", {}).get("status") != 200:
        raise RuntimeError(
            f"StockTwits status {data.get('response', {}).get('status')}")
    return data.get("messages", [])


def get_sentiment(symbol, limit=30):
    """Score recent StockTwits chatter for $SYMBOL. Never raises."""
    try:
        msgs = fetch_messages(symbol, limit=limit)
    except Exception as e:  # network/API hiccup -> degrade, don't break the loop
        return {"symbol": symbol.upper(), "error": f"{type(e).__name__}: {e}"}
    b = s = u = 0
    sample = []
    for m in msgs:
        sent = (m.get("entities") or {}).get("sentiment") or {}
        basic = sent.get("basic")
        if basic == "Bullish":
            b += 1
        elif basic == "Bearish":
            s += 1
        else:
            u += 1
        if len(sample) < 5:
            body = (m.get("body") or "").replace("\n", " ").strip()
            sample.append({"body": body[:200], "sentiment": basic,
                           "created_at": m.get("created_at")})
    tagged = b + s
    score = round((b - s) / tagged, 2) if tagged else 0.0
    return {
        "symbol": symbol.upper(),
        "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "messages": len(msgs),
        "bullish": b,
        "bearish": s,
        "neutral": u,
        "score": score,  # -1 (all bearish) .. +1 (all bullish); 0 = mixed/untagged
        "sample": sample,
    }


def score_watchlist(symbols, limit=30, pause=1.0):
    """Sentiment for a list of symbols, pausing between calls. Returns dict."""
    out = {}
    for sym in symbols:
        out[sym] = get_sentiment(sym, limit=limit)
        time.sleep(pause)
    return out


if __name__ == "__main__":
    import sys
    syms = sys.argv[1:] or ["DVN"]
    for sym in syms:
        r = get_sentiment(sym)
        if "error" in r:
            print(f"{sym}: ERROR {r['error']}")
            continue
        print(f"${r['symbol']}: score {r['score']:+.2f} "
              f"({r['bullish']}B/{r['bearish']}b/{r['neutral']}n "
              f"of {r['messages']} msgs)")
        for s in r["sample"][:3]:
            tag = s["sentiment"] or "no-tag"
            print(f"   [{tag}] {s['body'][:100]}")
