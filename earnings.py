#!/usr/bin/env python3
"""earnings.py — earnings-date guard for the paper loop.

Rule (per Rtb 2026-09-13): never hold a position through an earnings
announcement. A stop-loss can't protect against an overnight earnings gap,
so flatten during the last regular session before it:
  - earnings date == today         -> exit today (AMC today; BMO today already
                                      gapped at the open — exit anyway)
  - earnings date == next session  -> exit today (BMO tomorrow)
"Next session" = next Mon-Fri; the loop only runs weekdays anyway.

Same guard gates entries: don't open a position that would report within
the window.

Data: yfinance get_earnings_dates (fail-open: unknown date -> no action).
Lookups cached per (symbol, day) in earnings_cache.json — one Yahoo hit per
symbol per day at most.
"""
import json
import datetime
from pathlib import Path

HERE = Path(__file__).parent
CACHE = HERE / "earnings_cache.json"


def _load_cache():
    try:
        return json.loads(CACHE.read_text())
    except Exception:
        return {}


def _save_cache(c):
    try:
        CACHE.write_text(json.dumps(c))
    except Exception:
        pass


def next_session(d):
    """Next Mon-Fri date after d."""
    n = d + datetime.timedelta(days=1)
    while n.weekday() >= 5:
        n += datetime.timedelta(days=1)
    return n


def next_earnings_date(sym, today=None):
    """Next upcoming earnings date for sym, or None if unknown.

    Cached per symbol per day."""
    today = today or datetime.date.today()
    c = _load_cache()
    ent = c.get(sym)
    if ent and ent.get("asof") == str(today):
        v = ent.get("next_earnings")
        return datetime.date.fromisoformat(v) if v else None
    nxt = None
    try:
        import yfinance as yf
        df = yf.Ticker(sym).get_earnings_dates(limit=8)
        if df is not None and not df.empty:
            # upcoming rows have no reported EPS yet
            up = df[df["Reported EPS"].isna()]
            if not up.empty:
                nxt = up.index.min().date()
    except Exception:
        nxt = None
    c[sym] = {"asof": str(today), "next_earnings": str(nxt) if nxt else None}
    _save_cache(c)
    return nxt


def blocked(sym, today=None):
    """True if sym reports today or next session (don't hold / don't enter).

    Returns (blocked_bool, earnings_date_or_None)."""
    today = today or datetime.date.today()
    d = next_earnings_date(sym, today)
    if d is None:
        return False, None
    if today <= d <= next_session(today):
        return True, d
    return False, d
