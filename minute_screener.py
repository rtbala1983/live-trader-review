#!/usr/bin/env python3
"""
minute_screener.py — intraday signal engine (entry side).

Live path (used by run_loop.py every minute): scans HOURLY bars and emits
signals evaluated at the latest bar. The loop still ticks every 60s; signals
simply evolve as hourly bars form and complete.

Signals (ported from Rtb's kiro / app_google / gap-and-go code, quirks removed,
translated to the hourly timeframe):
  1. OR_BREAKOUT   — first-hour range break: hourly close crosses above the
                     first hourly bar's high.
  2. VWAP_BREAKOUT — hourly close above first-hour high AND above session VWAP.
  3. BULL_FLAG     — 2%+ flagpole in 3-5 hourly bars, low-volume pullback,
                     then close > flag high.

replay_day()/scan_watchlist() keep the original 1-minute logic for historical
validation of the intraday patterns.
"""
import yfinance as yf
import pandas as pd
import numpy as np

OR_MINUTES = 15          # 1-minute validation path: opening-range length

# Live signal timeframe (entries). The loop still ticks every minute; signals
# are evaluated on these bars as they form/complete.
BAR_INTERVAL = "1h"
BAR_PERIOD = "5d"          # history fetched per scan (pattern context)
OR_BARS = 1                # opening range = first OR_BARS bars of the session
FIRSTN_BARS = 1            # breakout reference = high of first FIRSTN_BARS bars
MIN_BARS = 10              # minimum bars of history before pattern signals arm

# Entry confirmation filters (added 2026-12-14 per Rtb):
# 1. Volume confirmation: breakout bar volume must be at least
#    VOLUME_CONFIRM_MULT x the median volume of the prior VOLUME_LOOKBACK bars.
# 2. Market filter: no new long entries while SPY trades below its session VWAP.
VOLUME_CONFIRM_MULT = 1.5
VOLUME_LOOKBACK = 20
MARKET_TICKER = "SPY"


def fetch_intraday(ticker, period="5d", interval="1m"):
    df = yf.download(ticker, period=period, interval=interval,
                     auto_adjust=True, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()


def fetch_intraday_batch(tickers, period="1d", interval="1m"):
    """One batched download for the whole watchlist -> {ticker: bar DataFrame}.

    The per-minute loop calls this once per tick instead of one request per
    ticker, which keeps us far under yfinance's throttle limits."""
    df = yf.download(tickers, period=period, interval=interval,
                     auto_adjust=True, progress=False)
    out = {}
    if df.empty:
        return out
    if isinstance(df.columns, pd.MultiIndex):
        in_lvl1 = set(df.columns.get_level_values(1))
        for t in tickers:
            if t in in_lvl1:
                sub = df.xs(t, level=1, axis=1).dropna(how="all")
                if not sub.empty:
                    out[t] = sub
    elif len(tickers) == 1:
        out[tickers[0]] = df.dropna()
    return out


def session_vwap(bars):
    """Session-anchored VWAP from bars[0..i]."""
    tp = (bars["High"] + bars["Low"] + bars["Close"]) / 3.0
    cum_tpv = (tp * bars["Volume"]).cumsum()
    cum_v = bars["Volume"].cumsum().replace(0, np.nan)
    return cum_tpv / cum_v


def volume_confirmed(bars, i):
    """True when bar i's volume is at least VOLUME_CONFIRM_MULT x the median
    volume of the prior VOLUME_LOOKBACK bars. Fail-open only when there is
    not enough volume history to judge."""
    if i < 5:
        return True
    prior = bars["Volume"].iloc[max(0, i - VOLUME_LOOKBACK):i]
    prior = prior[prior > 0]
    if len(prior) < 5:
        return True
    return float(bars["Volume"].iloc[i]) >= VOLUME_CONFIRM_MULT * float(prior.median())


def market_filter_ok(spy_df):
    """True when SPY's latest close is above today's session VWAP.
    Returns (ok, close, vwap); fail-open (True, None, None) with no data."""
    from zoneinfo import ZoneInfo
    import datetime
    if spy_df is None or spy_df.empty:
        return True, None, None
    today = datetime.datetime.now(ZoneInfo("America/Phoenix")).date()
    sess = spy_df[[d == today for d in spy_df.index.date]]
    if sess.empty:
        return True, None, None
    vwap = float(session_vwap(sess).iloc[-1])
    close = float(sess["Close"].iloc[-1])
    return close > vwap, close, vwap


def detect_bar_signals(bars, i, or_high, or_low, firstn_high, fired,
                       sess_start=0, or_bars=OR_MINUTES, min_bars=10):
    """Evaluate signals at bar i using ONLY bars[0..i] for pattern context,
    with session-anchored levels (VWAP) from bars[sess_start..i].
    Returns list of signal names."""
    out = []
    row = bars.iloc[i]
    prev = bars.iloc[i - 1]
    sess = bars.iloc[sess_start:i + 1]
    vwap = session_vwap(sess).iloc[-1]
    close, prev_close = float(row["Close"]), float(prev["Close"])

    # 1. Opening-range breakout (fresh cross above OR high), after OR complete
    if i >= sess_start + or_bars and "OR_BREAKOUT" not in fired:
        if close > or_high and prev_close <= or_high and volume_confirmed(bars, i):
            out.append("OR_BREAKOUT")

    # 2. VWAP breakout: above first-N-bar high AND above session VWAP
    if i >= min_bars and "VWAP_BREAKOUT" not in fired:
        prev_vwap = session_vwap(sess.iloc[:-1]).iloc[-1] if len(sess) > 1 else vwap
        if (close > firstn_high and close > vwap
                and (prev_close <= firstn_high or prev_close <= prev_vwap)
                and volume_confirmed(bars, i)):
            out.append("VWAP_BREAKOUT")

    # 3. Bull flag: pole 3-5 bars gaining >=2%, quiet pullback, break of flag high
    if i >= min_bars and "BULL_FLAG" not in fired:
        for pole_len in (3, 4, 5):
            ps = i - pole_len  # pole starts here; bars[ps..i] = pole + 1 pullback bar min
            if ps < 5:
                continue
            pole = bars.iloc[ps: ps + pole_len]
            pole_gain = (pole["High"].max() - pole["Low"].min()) / pole["Low"].min()
            if pole_gain < 0.02:
                continue
            pullback = bars.iloc[ps + pole_len: i + 1]
            if len(pullback) < 2:
                continue
            pb_range = (pullback["High"].max() - pullback["Low"].min()) / pullback["Low"].min()
            if pb_range > pole_gain * 0.5:  # pullback must be tight vs the pole
                continue
            if pullback["Volume"].mean() > pole["Volume"].mean() * 0.5:
                continue  # volume must dry up in the pullback
            flag_high = float(pole["High"].max())
            if (close > flag_high * 1.001 and prev_close <= flag_high * 1.001
                    and float(row["Volume"]) > float(pullback["Volume"].mean())):
                out.append("BULL_FLAG")
                break
    return out


def replay_day(ticker, day_df):
    """Replay one session bar-by-bar. Returns list of alert dicts."""
    bars = day_df.reset_index(drop=True)
    if len(bars) < 30:
        return []
    first = bars.iloc[:OR_MINUTES]
    or_high, or_low = float(first["High"].max()), float(first["Low"].min())
    first10_high = float(bars.iloc[:10]["High"].max())
    fired, alerts = set(), []
    for i in range(1, len(bars)):
        for sig in detect_bar_signals(bars, i, or_high, or_low, first10_high, fired,
                                      sess_start=0, or_bars=OR_MINUTES, min_bars=10):
            fired.add(sig)
            alerts.append({
                "ticker": ticker,
                "time": str(bars.index[i]) if False else None,
                "signal": sig,
                "price": round(float(bars.iloc[i]["Close"]), 2),
                "bar": i,
            })
    # stamp times from original index
    idx = day_df.index
    for a in alerts:
        a["time"] = str(idx[a["bar"]])
        del a["bar"]
    return alerts


def replay_hourly(ticker, df):
    """Evaluate hourly signals over today's session. df: multi-day 1h bars.
    The opening range is today's first hourly bar; the session VWAP is anchored
    at today's first bar; the bull-flag pattern may draw on recent history.
    Returns list of alert dicts for bars evaluated today."""
    from zoneinfo import ZoneInfo
    import datetime
    if df is None or df.empty or len(df) < MIN_BARS + 2:
        return []
    today = datetime.datetime.now(ZoneInfo("America/Phoenix")).date()
    dates = df.index.date
    if dates[-1] != today:
        return []  # no bars yet today (pre-market) — nothing to evaluate
    pos = [k for k, d in enumerate(dates) if d == today]
    f0 = pos[0]
    first = df.iloc[f0:f0 + FIRSTN_BARS]
    or_high, or_low = float(first["High"].max()), float(first["Low"].min())
    firstn_high = float(first["High"].max())
    alerts, fired = [], set()
    for i in pos[1:]:  # today's bars after the opening-range bar(s)
        for sig in detect_bar_signals(df, i, or_high, or_low, firstn_high, fired,
                                      sess_start=f0, or_bars=OR_BARS,
                                      min_bars=MIN_BARS):
            fired.add(sig)
            alerts.append({"ticker": ticker, "signal": sig,
                           "price": round(float(df.iloc[i]["Close"]), 2),
                           "time": str(df.index[i])})
    return alerts


def scan_watchlist(tickers, period="5d"):
    """Replay every available session for each ticker. Returns {ticker: {date: [alerts]}}."""
    results = {}
    for t in tickers:
        df = fetch_intraday(t, period=period)
        if df.empty:
            continue
        days = {}
        for date, day_df in df.groupby(df.index.date):
            alerts = replay_day(t, day_df)
            if alerts:
                days[str(date)] = alerts
        results[t] = days
    return results


def scan_live(watchlist_path=None):
    """One pass of the production loop: read today's watchlist, scan HOURLY
    bars, return alerts. The every-minute orchestrator calls this; signals
    evolve as hourly bars form and complete."""
    import json
    from pathlib import Path
    wl_path = Path(watchlist_path or Path(__file__).parent / "watchlist.json")
    if not wl_path.exists():
        return {"error": f"no watchlist at {wl_path} — run watchlist_builder.py after the daily screen"}
    wl = json.loads(wl_path.read_text())
    tickers = [e["ticker"] for e in wl["tickers"]]
    frames = fetch_intraday_batch(tickers + [MARKET_TICKER],
                                  period=BAR_PERIOD, interval=BAR_INTERVAL)
    mkt_ok, spy_close, spy_vwap = market_filter_ok(frames.get(MARKET_TICKER))
    alerts = []
    last_date = None
    for t in tickers:
        df = frames.get(t)
        if df is None or df.empty:
            continue
        last_date = df.index[-1].date()
        alerts.extend(replay_hourly(t, df))
    if not mkt_ok:
        alerts = []  # market filter: no new longs while SPY is below session VWAP
    return {"date": str(last_date) if last_date else None,
            "tickers_scanned": len([t for t in tickers if t in frames]),
            "alerts": alerts, "market_ok": mkt_ok,
            "spy_close": spy_close, "spy_vwap": spy_vwap}


if __name__ == "__main__":
    watchlist = ["NVDA", "HOOD", "AAPL", "TSLA", "AMD"]
    print(f"Replaying 1m bars for {watchlist} (last ~5 sessions)...\n")
    results = scan_watchlist(watchlist)
    total = 0
    for t, days in results.items():
        for date, alerts in days.items():
            for a in alerts:
                total += 1
                print(f"{date} {a['time'][11:16]}  {t:5s}  {a['signal']:13s}  @ ${a['price']}")
    print(f"\n{total} signals total.")
