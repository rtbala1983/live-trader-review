#!/usr/bin/env python3
"""
minute_screener.py — Iteration 1: solid intraday screener.

Watches a watchlist on 1-minute bars and emits signals. Signals only — no orders,
no broker, no money. Designed so the live loop will call `scan_live()` once a
minute; `replay_day()` replays a historical session bar-by-bar with no look-ahead
for validation.

Signals (ported from Rtb's kiro / app_google / gap-and-go code, quirks removed):
  1. OR_BREAKOUT   — 15-min opening-range break: close crosses above OR high.
  2. VWAP_BREAKOUT — app_google rule: close above first-10-min high AND above VWAP.
  3. BULL_FLAG     — kiro rule: 2%+ flagpole in 3-5 bars, low-volume pullback
                     (pullback avg vol <= 0.5x pole vol), then close > flag high.
"""
import yfinance as yf
import pandas as pd
import numpy as np

OR_MINUTES = 15


def fetch_intraday(ticker, period="5d", interval="1m"):
    df = yf.download(ticker, period=period, interval=interval,
                     auto_adjust=True, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()


def fetch_intraday_batch(tickers, period="1d", interval="1m"):
    """One batched download for the whole watchlist -> {ticker: 1m-bar DataFrame}.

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


def detect_bar_signals(bars, i, or_high, or_low, first10_high, fired):
    """Evaluate signals at bar i using ONLY bars[0..i]. Returns list of signal names."""
    out = []
    row = bars.iloc[i]
    prev = bars.iloc[i - 1]
    vwap = session_vwap(bars.iloc[: i + 1]).iloc[-1]
    close, prev_close = float(row["Close"]), float(prev["Close"])

    # 1. Opening-range breakout (fresh cross above OR high)
    if i >= OR_MINUTES and "OR_BREAKOUT" not in fired:
        if close > or_high and prev_close <= or_high:
            out.append("OR_BREAKOUT")

    # 2. VWAP breakout (app_google): above first-10-min high AND above VWAP
    if i >= 10 and "VWAP_BREAKOUT" not in fired:
        prev_vwap = session_vwap(bars.iloc[:i]).iloc[-1]
        if (close > first10_high and close > vwap
                and (prev_close <= first10_high or prev_close <= prev_vwap)):
            out.append("VWAP_BREAKOUT")

    # 3. Bull flag (kiro): pole 3-5 bars gaining >=2%, quiet pullback, break of flag high
    if i >= 10 and "BULL_FLAG" not in fired:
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
            if close > flag_high * 1.001 and prev_close <= flag_high * 1.001:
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
        for sig in detect_bar_signals(bars, i, or_high, or_low, first10_high, fired):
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
    """One pass of the production loop: read today's watchlist, scan the current
    session's 1m bars, return alerts. The every-minute orchestrator calls this."""
    import json
    from pathlib import Path
    wl_path = Path(watchlist_path or Path(__file__).parent / "watchlist.json")
    if not wl_path.exists():
        return {"error": f"no watchlist at {wl_path} — run watchlist_builder.py after the daily screen"}
    wl = json.loads(wl_path.read_text())
    tickers = [e["ticker"] for e in wl["tickers"]]
    frames = fetch_intraday_batch(tickers)
    alerts = []
    last_date = None
    for t in tickers:
        df = frames.get(t)
        if df is None or df.empty:
            continue
        last_date = df.index[-1].date()
        day_df = df[df.index.date == last_date]
        alerts.extend(replay_day(t, day_df))
    return {"date": str(last_date) if last_date else None,
            "tickers_scanned": len(frames), "alerts": alerts}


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
