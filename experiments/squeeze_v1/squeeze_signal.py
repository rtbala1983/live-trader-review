"""Isolated experiment: Bollinger-squeeze breakout entry signal.

Adapted from the E0V1E Freqtrade community strategy (see reference_E0V1E.py
in this directory). Pure pandas/numpy -- no Freqtrade dependency.
Does NOT touch live trading code.

Formulation implemented here (per experiment spec):
    squeeze (bandwidth contraction) -> breakout above the upper band,
    confirmed by a higher-timeframe trend filter and a volume spike,
    with a regular-session guard (crypto strategies don't need one; stocks do).

IMPORTANT NOTE on fidelity: the actual E0V1E.py entry is a *mean-reversion
dip-buy* (Heikin-Ashi close below the lower band + a band-*expansion* filter
+ 1h ROCR filter), not a classic squeeze-breakout. This module implements the
classic squeeze-breakout formulation described in the experiment spec; the
reference file is kept so the difference is auditable.

No-lookahead design:
  - yfinance 1m bars are labelled by bar OPEN. Signal bars are built with
    resample(label='left', closed='left'), so a signal bar [t, t+tf) is
    complete at t+tf.
  - generate_signals() returns a boolean Series on the INPUT 1m index, with
    True placed at the first 1m bar *after* the signal bar closes
    (timestamp = signal_bar_time + timeframe). The backtest enters at that
    bar's open -- i.e. "signal on bar t trades at open of t+1".
"""

import numpy as np
import pandas as pd

SESSION_OPEN = "09:30"
SESSION_CLOSE = "16:00"
NY_TZ = "America/New_York"


def _to_pandas_freq(tf: str) -> str:
    """Normalise '1m'/'5m'/'15m'/'1h' style strings to pandas offset aliases."""
    tf = tf.strip().lower()
    if tf.endswith("m") and not tf.endswith("min"):
        return tf[:-1] + "min"
    return tf


def _resample_ohlcv(df_1m: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Resample 1m OHLCV to a slower timeframe. Index labels = bar OPEN."""
    freq = _to_pandas_freq(tf)
    agg = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }
    out = df_1m.resample(freq, label="left", closed="left").agg(agg)
    return out.dropna(subset=["open", "high", "low", "close"])


def _bollinger(close: pd.Series, window: int, std: float):
    middle = close.rolling(window).mean()
    sd = close.rolling(window).std(ddof=1)
    upper = middle + std * sd
    lower = middle - std * sd
    bandwidth = (upper - lower) / middle
    return middle, upper, lower, bandwidth


def _session_mask(idx: pd.DatetimeIndex, skip_open_min: int, skip_close_min: int) -> pd.Series:
    """True for bars inside the regular session *outside* the guarded edges.

    Guards the first `skip_open_min` minutes after 09:30 and the last
    `skip_close_min` minutes before 16:00 (both America/New_York).
    """
    ny = idx.tz_convert(NY_TZ)
    t = ny.time
    open_t = pd.Timestamp(SESSION_OPEN).time()
    close_t = pd.Timestamp(SESSION_CLOSE).time()
    guard_open = (pd.Timestamp(SESSION_OPEN) + pd.Timedelta(minutes=skip_open_min)).time()
    guard_close = (pd.Timestamp(SESSION_CLOSE) - pd.Timedelta(minutes=skip_close_min)).time()
    in_session = (t >= open_t) & (t < close_t)
    outside_guard = (t >= guard_open) & (t < guard_close)
    return pd.Series(in_session & outside_guard, index=idx)


def generate_signals(df_1m: pd.DataFrame, cfg: dict, df_daily: pd.DataFrame | None = None) -> pd.Series:
    """Boolean entry signals on the 1m index (True = enter at this bar's open).

    df_1m: columns open/high/low/close/volume, tz-aware DatetimeIndex.
    cfg:    experiment config dict (see config.yaml).
    df_daily: optional daily OHLCV, used only when trend_timeframe == '1d'.
    """
    timeframe = cfg.get("timeframe", "5m")
    trend_tf = cfg.get("trend_timeframe", "1h")
    bb_window = int(cfg.get("bb_window", 20))
    bb_std = float(cfg.get("bb_std", 2.0))
    bw_lookback = int(cfg.get("bandwidth_lookback", 50))
    squeeze_mode = cfg.get("squeeze_mode", "lowest")          # 'lowest' | 'percentile'
    squeeze_pct = float(cfg.get("squeeze_percentile", 10))    # used when mode == 'percentile'
    squeeze_recency = int(cfg.get("squeeze_recency", 5))      # squeeze within last N bars (0 = same bar)
    breakout_mode = cfg.get("breakout_mode", "close_cross")  # 'close_cross' | 'close_above' | 'high_cross'
    volume_mult = float(cfg.get("volume_mult", 1.5))
    volume_lookback = int(cfg.get("volume_lookback", 20))
    use_trend = bool(cfg.get("use_trend_filter", True))
    trend_ema_period = int(cfg.get("trend_ema_period", 50))
    skip_open_min = int(cfg.get("skip_open_min", 15))
    skip_close_min = int(cfg.get("skip_close_min", 10))

    sig = _resample_ohlcv(df_1m, timeframe)
    if len(sig) < bb_window + bw_lookback + 5:
        return pd.Series(False, index=df_1m.index)

    _mid, upper, lower, bandwidth = _bollinger(sig["close"], bb_window, bb_std)

    # --- Squeeze: bandwidth at/below its N-period low, or below N-period percentile ---
    if squeeze_mode == "percentile":
        thresh = bandwidth.rolling(bw_lookback).quantile(squeeze_pct / 100.0)
    else:  # 'lowest'
        thresh = bandwidth.rolling(bw_lookback).min()
    squeezed = bandwidth <= thresh
    if squeeze_recency > 0:
        # squeeze on the signal bar OR within the previous `squeeze_recency` bars
        # (the breakout bar itself usually expands bandwidth, ending the squeeze)
        squeezed = squeezed | squeezed.shift(1).rolling(squeeze_recency, min_periods=1).max().astype(bool)

    # --- Breakout above the upper band ---
    if breakout_mode == "close_above":
        breakout = sig["close"] > upper
    elif breakout_mode == "high_cross":
        breakout = (sig["high"] > upper) & (sig["high"].shift(1) <= upper.shift(1))
    else:  # 'close_cross'
        breakout = (sig["close"] > upper) & (sig["close"].shift(1) <= upper.shift(1))

    entry = squeezed & breakout

    # --- Volume confirmation ---
    vol_ma = sig["volume"].rolling(volume_lookback).mean()
    entry = entry & (sig["volume"] > volume_mult * vol_ma)

    # --- Higher-timeframe trend filter: close above EMA(trend) ---
    if use_trend:
        if trend_tf == "1d" and df_daily is not None and len(df_daily) >= trend_ema_period + 5:
            trend_close = df_daily["close"]
        else:
            trend_close = _resample_ohlcv(df_1m, trend_tf)["close"]
        ema = trend_close.ewm(span=trend_ema_period, adjust=False).mean()
        # align trend EMA to signal bars (forward-fill: only completed trend bars)
        ema_on_sig = ema.reindex(sig.index, method="ffill")
        entry = entry & (sig["close"] > ema_on_sig)

    # --- Session guard (stocks only; crypto strategies have no session) ---
    ok_session = _session_mask(sig.index, skip_open_min, skip_close_min)
    entry = entry & ok_session

    entry = entry.fillna(False).astype(bool)

    # Map signal-bar times -> first 1m bar after the signal bar closes.
    tf_delta = pd.Timedelta(_to_pandas_freq(timeframe))
    actionable_ts = entry[entry].index + tf_delta
    out = pd.Series(False, index=df_1m.index)
    valid = actionable_ts[actionable_ts.isin(df_1m.index)]
    out.loc[valid] = True
    return out
