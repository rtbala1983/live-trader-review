#!/usr/bin/env python3
"""run_loop.py — one pass of the live-trader loop.

  python run_loop.py --dry-run   # default: scan signals, print what WOULD trade
  python run_loop.py --paper      # place real orders on the Tradier SANDBOX

Flow: scan_live() -> for each new signal (no open position, under max) ->
enter emulated bracket -> reconcile() watchdog -> log.
"""
import sys
import json
import argparse
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from minute_screener import scan_live
import executor as X
import positions as P
import earnings as E

CFG = json.loads((HERE / "config.json").read_text())
LOG = HERE / "trades.log"


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def load_sentiment():
    """Yesterday/today's StockTwits scores from the morning watchlist build.
    Returns {} on any problem — sentiment is annotation-only, never a gate."""
    try:
        d = json.loads((HERE / "sentiment.json").read_text())
        return d.get("sentiment", {}) or {}
    except Exception:
        return {}


def sentiment_tag(sym, senti):
    s = senti.get(sym, {})
    if not s or "score" not in s:
        return ""
    return (f" sentiment {s['score']:+.2f} "
            f"({s['bullish']}B/{s['bearish']}b/{s['messages']}msg)")


def load_scores():
    """Screening scores from the morning watchlist build (watchlist.json).
    Returns {ticker: {'score': float, 'screener': str}}; {} on any problem —
    scores are annotation-only, never a gate."""
    try:
        d = json.loads((HERE / "watchlist.json").read_text())
        out = {}
        for t in d.get("tickers", []):
            out[t["ticker"]] = {"score": t.get("score"),
                                "screener": t.get("screener")}
        return out
    except Exception:
        return {}


def score_tag(sym, scores):
    s = scores.get(sym)
    if not s or s.get("score") is None:
        return ""
    return f" screen {s['score']:.1f} ({s.get('screener') or '?'})"


def market_open_now():
    """True during the regular session, Mon-Fri 09:30-16:00 America/New_York.

    Evaluated in Eastern time so the Phoenix clock time shifts correctly
    with daylight saving (07:30-14:00 MST in winter, 06:30-13:00 in summer).
    Fixed 2026-12-14 per Rtb: stick to actual market hours.
    """
    import datetime
    from zoneinfo import ZoneInfo
    now = datetime.datetime.now(ZoneInfo("America/New_York"))
    if now.weekday() >= 5:
        return False
    return datetime.time(9, 30) <= now.time() < datetime.time(16, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", action="store_true",
                    help="place real orders on Tradier sandbox (default is dry-run)")
    a = ap.parse_args()
    mode = "PAPER" if a.paper else "DRY-RUN"
    if a.paper and not market_open_now():
        log("market closed (Mon-Fri 09:30-16:00 ET only) — no trading this tick")
        return
    log(f"--- loop start [{mode}] ---")

    # watchdog first: repair yesterday's state before opening anything new
    if a.paper:
        for act in X.reconcile():
            log(f"watchdog: {act}")

    # earnings guard: never hold through an announcement — flatten open
    # positions that report today or next session (paper only)
    if a.paper and CFG.get("earnings_exit", True):
        for pos in P.open_positions():
            sym = pos["symbol"]
            is_blocked, edate = E.blocked(sym)
            if is_blocked:
                px = X.last_price(sym)
                X.flatten(sym)
                P.close_position(sym, "earnings-exit", px)
                log(f"EARNINGS EXIT {sym}: reports {edate}, flattened @ ~{px}")

    r = scan_live()
    if r.get("error"):
        log(f"scan error: {r['error']}")
        return
    alerts = r.get("alerts", [])
    log(f"scanned {r.get('tickers_scanned')} tickers, {len(alerts)} signals")
    senti = load_sentiment()
    scores = load_scores()

    for al in alerts:
        sym = al["ticker"]
        if P.get_position(sym) or P.traded_today(sym):
            continue
        if len(P.open_positions()) >= CFG["max_positions"]:
            log(f"SKIP {sym}: max positions reached")
            continue
        if CFG.get("earnings_exit", True):
            is_blocked, edate = E.blocked(sym)
            if is_blocked:
                log(f"SKIP {sym}: earnings {edate} — no entries into earnings")
                continue
        px = X.last_price(sym)
        if not px:
            log(f"SKIP {sym}: no quote")
            continue
        qty = max(1, int(CFG["position_notional"] // px))
        if a.paper:
            rec = X.enter_bracket(sym, qty, signal=al["signal"])
            if rec:
                P.mark_traded(sym)
                sc = scores.get(sym, {})
                if sc.get("score") is not None:
                    P.update_position(sym, screen_score=sc["score"],
                                      screen_screener=sc.get("screener"))
                log(f"BUY {sym} x{qty} @ {rec['entry_price']} [{al['signal']}] "
                    f"R={rec['risk']} stop {rec['stop_price']} "
                    f"T1 {rec['t1_price']} T2 {rec['t2_price']}"
                    f"{score_tag(sym, scores)}"
                    f"{sentiment_tag(sym, senti)}")
            else:
                log(f"FAIL {sym}: entry did not fill")
        else:
            r_, s_, t1_, t2_ = X.entry_levels(sym, px)
            log(f"WOULD BUY {sym} x{qty} @ ~{px} "
                f"R~{r_} stop ~{s_} T1 ~{t1_} T2 ~{t2_} [{al['signal']}]"
                f"{score_tag(sym, scores)}"
                f"{sentiment_tag(sym, senti)}")

    if a.paper:
        for act in X.reconcile():
            log(f"watchdog: {act}")
    log("--- loop end ---")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Never let one bad tick kill the loop: log it, exit 0, next tick retries.
        log(f"TICK ERROR: {type(e).__name__}: {e}")
