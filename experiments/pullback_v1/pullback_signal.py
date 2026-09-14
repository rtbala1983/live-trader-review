"""3-phase swing-trade signal: daily trend gate -> mid-TF pullback -> mid-TF trigger.

Phase 1 (daily bars): latest completed daily close > N-day SMA (macro uptrend).
Phase 2 (mid TF, 1h or 4h): RSI(14) in [rsi_low, rsi_high] AND price resting near
    support (recent swing low over `swing_lookback` mid bars, or the daily
    `daily_ma_period`-SMA as fallback when enabled). A phase-2 bar ARMS the
    trigger for `trigger_window` bars (the phases are sequential, not same-bar).
Phase 3 (mid TF): while armed, a bullish MACD crossover AND candle close above
    `ema_period`-EMA fires the trigger (macro uptrend must still hold; a close
    below the setup's swing low invalidates the setup).
Entry is placed at the NEXT mid-TF bar's open after the trigger bar (no lookahead).

Pure pandas/numpy. No Freqtrade dependency. All resampling internal, driven by cfg.
"""

import numpy as np
import pandas as pd

NY = "America/New_York"


def prepare_mid(df_1h, cfg):
    """Resample 1h OHLCV to cfg['mid_timeframe'] ('1h' passthrough, '4h' resample).

    4h bins are anchored at 09:30 ET so each US session yields two bars:
    09:30-13:30 and 13:30-16:00.
    """
    tf = cfg.get("mid_timeframe", "1h")
    df = df_1h.copy()
    if df.index.tz is None:
        df.index = df.index.tz_localize(NY)
    else:
        df.index = df.index.tz_convert(NY)
    df = df.sort_index()
    if tf == "1h":
        return df
    if tf == "4h":
        anchor = df.index[0].normalize() + pd.Timedelta(hours=9, minutes=30)
        agg = {"open": "first", "high": "max", "low": "min",
               "close": "last", "volume": "sum"}
        out = df.resample("4h", origin=anchor).agg(agg)
        return out.dropna(subset=["open", "high", "low", "close"])
    raise ValueError(f"unsupported mid_timeframe: {tf!r}")


def _wilder_rsi(close, period):
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _daily_lookup(df_daily, m, field_fn):
    """Map a daily series onto the mid-TF index using only COMPLETED daily bars.

    For a mid bar at timestamp t, uses the daily value as of the previous
    calendar day (forward-filled), so the in-progress daily bar is never seen.
    """
    d = df_daily.copy()
    if d.index.tz is None:
        d.index = d.index.tz_localize(NY)
    else:
        d.index = d.index.tz_convert(NY)
    d = d.sort_index()
    d.index = d.index.normalize()
    d = d[~d.index.duplicated(keep="last")]
    vals = field_fn(d)
    cal = pd.date_range(d.index.min(), d.index.max() + pd.Timedelta(days=5), freq="D")
    vals = vals.reindex(cal, method="ffill")
    keys = (m.index.tz_convert(NY).normalize() - pd.Timedelta(days=1))
    return pd.Series(vals.reindex(keys).to_numpy(), index=m.index)


def compute_phases(df_daily, m, cfg):
    """Return DataFrame (indexed like m) with phase masks + indicator columns.

    Columns: phase1, rsi, rsi_ok, phase2, macd, macd_sig, macd_cross, ema,
    ema_ok, phase3, all, swing_low, sma_daily, near_swing, near_ma.
    Every value at row i uses only data available at the close of bar i.
    """
    close, high, low = m["close"], m["high"], m["low"]

    # ---- Phase 1: daily macro trend (no lookahead via _daily_lookup) ----
    sma_period = int(cfg.get("sma_period", 200))

    def _trend(d):
        return (d["close"] > d["close"].rolling(sma_period).mean()).astype(float)

    phase1 = _daily_lookup(df_daily, m, _trend).fillna(0.0).astype(bool)

    # ---- Phase 2: pullback — RSI source per cfg (Rtb 2026-09-12: daily) ----
    rsi_period = int(cfg.get("rsi_period", 14))
    if cfg.get("rsi_source", "mid") == "daily":
        # Daily RSI mapped onto mid-TF bars using only COMPLETED daily bars
        # (no lookahead, via _daily_lookup).
        rsi = _daily_lookup(df_daily, m,
                            lambda d: _wilder_rsi(d["close"], rsi_period))
    else:
        rsi = _wilder_rsi(close, rsi_period)
    rsi_ok = (rsi >= cfg.get("rsi_low", 30)) & (rsi <= cfg.get("rsi_high", 40))

    swing_lookback = int(cfg.get("swing_lookback", 50))
    # shift(1): swing low known at bar i covers bars i-N..i-1 (never bar i itself)
    swing_low = low.rolling(swing_lookback).min().shift(1)

    prox = float(cfg.get("support_proximity_pct", 0.015))
    near_swing = (close >= swing_low) & ((close - swing_low) / swing_low <= prox)

    sma_daily = _daily_lookup(
        df_daily, m,
        lambda d: d["close"].rolling(int(cfg.get("daily_ma_period", 50))).mean(),
    )
    near_ma = pd.Series(False, index=m.index)
    if cfg.get("use_daily_ma_support", True):
        near_ma = (sma_daily.notna() & (sma_daily > 0)
                   & ((close - sma_daily).abs() / sma_daily <= prox))

    phase2 = (rsi_ok & (near_swing | near_ma)).fillna(False)

    # ---- Phase 3: MACD bullish cross + close above EMA ----
    macd_line = (close.ewm(span=int(cfg.get("macd_fast", 12)), adjust=False).mean()
                 - close.ewm(span=int(cfg.get("macd_slow", 26)), adjust=False).mean())
    macd_sig = macd_line.ewm(span=int(cfg.get("macd_signal", 9)), adjust=False).mean()
    macd_cross = (macd_line.shift(1) <= macd_sig.shift(1)) & (macd_line > macd_sig)
    ema = close.ewm(span=int(cfg.get("ema_period", 20)), adjust=False).mean()
    ema_ok = close > ema
    phase3 = (macd_cross & ema_ok).fillna(False)

    all_ok = (phase1 & phase2 & phase3).fillna(False)

    all_ok = (phase1 & phase2 & phase3).fillna(False)

    out = pd.DataFrame({
        "phase1": phase1.astype(bool),
        "rsi": rsi,
        "rsi_ok": rsi_ok.fillna(False).astype(bool),
        "swing_low": swing_low,
        "sma_daily": sma_daily,
        "near_swing": near_swing.fillna(False).astype(bool),
        "near_ma": near_ma.fillna(False).astype(bool),
        "phase2": phase2.astype(bool),
        "macd": macd_line,
        "macd_sig": macd_sig,
        "macd_cross": macd_cross.fillna(False).astype(bool),
        "ema": ema,
        "ema_ok": ema_ok.fillna(False).astype(bool),
        "phase3": phase3.astype(bool),
        "all": all_ok.astype(bool),
    }, index=m.index)
    # Sequential semantics: setup (phases 1+2) arms the trigger (phase 3).
    # "trigger" is the tradable event; keep "all" as the same-bar conjunction
    # for diagnostics.
    trig = compute_triggers(out, m, cfg)
    out["setup"] = trig["setup"]
    out["armed"] = trig["armed"]
    out["trigger"] = trig["trigger"]
    return out


def compute_triggers(ph, m, cfg):
    """Setup -> trigger state machine (the strategy's phases are sequential).

    A Phase-2 setup bar (macro uptrend + RSI pullback into [rsi_low, rsi_high]
    near support) ARMS the trigger for `trigger_window` mid-TF bars. While
    armed, a Phase-3 bar (bullish MACD crossover + close above EMA, macro
    uptrend still holding) fires the TRIGGER. The setup is invalidated if a
    later bar CLOSES below the setup's swing low (support broken).

    Returns DataFrame with setup / armed / trigger, indexed like ph.
    Every value at row i uses only data available at the close of bar i.
    """
    window = int(cfg.get("trigger_window", 20))
    n = len(ph)
    setup = (ph["phase1"].to_numpy() & ph["phase2"].to_numpy())
    p3 = ph["phase3"].to_numpy()
    p1 = ph["phase1"].to_numpy()
    close = m["close"].to_numpy()
    sw = ph["swing_low"].to_numpy()

    trig = np.zeros(n, dtype=bool)
    arm = np.zeros(n, dtype=bool)
    armed_until = -1
    armed_sw = np.nan
    last_setup = -1
    for i in range(n):
        if setup[i] and np.isfinite(sw[i]):
            armed_until = i + window
            armed_sw = sw[i]
            last_setup = i
        is_armed = i <= armed_until and np.isfinite(armed_sw)
        # invalidate only after the setup bar itself, on a close below support
        if is_armed and i > last_setup and close[i] < armed_sw:
            is_armed = False
            armed_until = -1
        arm[i] = is_armed
        if is_armed and p3[i] and p1[i]:
            trig[i] = True
            armed_until = -1  # disarm after trigger; a later setup re-arms
    return pd.DataFrame({"setup": setup, "armed": arm, "trigger": trig},
                        index=ph.index)


def generate_signals(df_daily, df_mid_1h, cfg):
    """Boolean entry signals aligned to the resampled mid-TF index.

    Trigger evaluated on bar t -> entry marked at bar t+1 (tradable open).
    """
    m = prepare_mid(df_mid_1h, cfg)
    phases = compute_phases(df_daily, m, cfg)
    sig = phases["trigger"].shift(1).fillna(False).astype(bool)
    sig.index = m.index
    return sig
