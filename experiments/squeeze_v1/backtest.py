"""Isolated backtest for the squeeze-breakout experiment.

Usage:
    ~/workspace/venv/bin/python backtest.py --config config.yaml [--out results.json]

Downloads 1m data (yfinance, ~60d max) + daily data (2y) for the universe,
runs squeeze_signal.generate_signals(), and simulates two exit variants per
trade (scalper fixed target/stop, swing trailing-stop). No compounding;
per-trade % P&L only. No lookahead: a signal at 1m bar t enters at t's open
(signals are already placed at the first tradable bar after the signal bar
closes -- see squeeze_signal.py).
"""

import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd
import yaml
import yfinance as yf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from squeeze_signal import generate_signals  # noqa: E402


def load_config(path):
    with open(path) as f:
        return yaml.safe_load(f)


def download_1m(tickers, days=60, chunk_days=7, tries=3):
    """Download 1m bars in <=7d chunks (yfinance allows max ~8d of 1m per request)."""
    end = pd.Timestamp.now(tz="America/New_York").normalize() + pd.Timedelta(days=1)
    start = end - pd.Timedelta(days=days)
    chunks = []
    cur = start
    while cur < end:
        nxt = min(cur + pd.Timedelta(days=chunk_days), end)
        last_err = None
        for attempt in range(tries):
            try:
                df = yf.download(
                    tickers, start=cur.strftime("%Y-%m-%d"), end=nxt.strftime("%Y-%m-%d"),
                    interval="1m", auto_adjust=True, progress=False, threads=True,
                )
                if df is not None and len(df) > 0:
                    chunks.append(df)
                    break
                last_err = "empty result"
            except Exception as e:  # noqa: BLE001
                last_err = repr(e)
            time.sleep(5 * (attempt + 1))
        else:
            print(f"  WARNING: chunk {cur.date()}->{nxt.date()} failed: {last_err}")
        time.sleep(1.5)  # be polite between chunks
        cur = nxt
    if not chunks:
        raise RuntimeError("yfinance 1m download failed: no chunks retrieved")
    out = pd.concat(chunks)
    out = out[~out.index.duplicated(keep="first")].sort_index()
    return out


def download_daily(tickers, tries=3):
    last_err = None
    for attempt in range(tries):
        try:
            df = yf.download(
                tickers, period="2y", interval="1d",
                auto_adjust=True, progress=False, threads=True,
            )
            if df is not None and len(df) > 0:
                return df
            last_err = "empty result"
        except Exception as e:  # noqa: BLE001
            last_err = repr(e)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"yfinance daily download failed after {tries} tries: {last_err}")


def extract_ticker(raw, ticker):
    """Pull one ticker's OHLCV out of a yfinance multi-ticker frame (either layout)."""
    cols = raw.columns
    if isinstance(cols, pd.MultiIndex):
        lvl0 = list(cols.get_level_values(0))
        if ticker in lvl0:  # (ticker, field) layout
            sub = raw[ticker]
        else:  # (field, ticker) layout
            sub = pd.DataFrame({f: raw[(f, ticker)] for f in ["Open", "High", "Low", "Close", "Volume"]})
    else:  # single ticker
        sub = raw
    out = pd.DataFrame({
        "open": sub["Open"], "high": sub["High"],
        "low": sub["Low"], "close": sub["Close"], "volume": sub["Volume"],
    })
    return out.dropna(subset=["open", "high", "low", "close"])


def simulate(df, entry_idx, entry_px, variant_cfg, variant):
    """Walk 1m bars forward from entry; return (exit_px, exit_time, reason).

    Numpy-backed inner loop (no per-bar pandas overhead).
    """
    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    low = df["low"].to_numpy()
    c = df["close"].to_numpy()
    ts = df.index
    n = len(df)
    if entry_idx + 1 >= n:
        return None
    if variant == "scalper":
        target = entry_px * (1 + variant_cfg["target_pct"])
        stop = entry_px * (1 - variant_cfg["stop_pct"])
        for j in range(entry_idx + 1, n):
            # conservative: if both hit in one bar, stop fills first
            if low[j] <= stop:
                return stop, ts[j], "stop"
            if h[j] >= target:
                return target, ts[j], "target"
        return c[-1], ts[-1], "expired_eod"
    # swing: trailing stop + hard stop + max hold
    stop = entry_px * (1 - variant_cfg["stop_pct"])
    trail = variant_cfg["trail_pct"]
    deadline = ts[entry_idx] + pd.Timedelta(days=int(variant_cfg["max_hold_days"]))
    peak = entry_px
    for j in range(entry_idx + 1, n):
        if h[j] > peak:
            peak = h[j]
        floor = stop if stop > peak * (1 - trail) else peak * (1 - trail)
        if low[j] <= floor:
            return floor, ts[j], "trail" if floor > stop else "stop"
        if ts[j] >= deadline:
            return c[j], ts[j], "max_hold"
    return c[-1], ts[-1], "expired_eod"


def run_backtest(cfg):
    tickers = cfg["universe"]
    start = pd.Timestamp(cfg["start"], tz="America/New_York")
    end = pd.Timestamp(cfg["end"], tz="America/New_York") + pd.Timedelta(days=1)

    print(f"Downloading 1m data for {len(tickers)} tickers ...", flush=True)
    raw_1m = download_1m(tickers)
    print(f"Downloading daily data for {len(tickers)} tickers ...", flush=True)
    raw_daily = download_daily(tickers)

    all_trades = []
    per_ticker = {}
    for t in tickers:
        df = extract_ticker(raw_1m, t)
        df = df[(df.index >= start) & (df.index < end)]
        dly = extract_ticker(raw_daily, t)
        if dly.index.tz is None:  # daily bars come back tz-naive; pin to NY
            dly.index = dly.index.tz_localize("America/New_York")
        dly = dly[dly.index < end]
        if len(df) < 500:
            print(f"  {t}: only {len(df)} 1m bars, skipped")
            per_ticker[t] = {"signals": 0, "bars": len(df)}
            continue
        signals = generate_signals(df, cfg, df_daily=dly)
        n_sig = int(signals.sum())
        trades = []
        in_pos = False
        sig_idx = df.index.get_indexer(signals[signals].index)
        for k, ts in enumerate(signals[signals].index):
            i = sig_idx[k]
            if in_pos:
                continue
            entry_px = float(df["open"].iloc[i])
            in_pos = True
            for variant, vcfg in (("scalper", cfg["exits_scalper"]), ("swing", cfg["exits_swing"])):
                res = simulate(df, i, entry_px, vcfg, variant)
                if res is None:
                    continue
                exit_px, exit_ts, reason = res
                pnl = (exit_px / entry_px - 1) * 100
                trades.append({
                    "ticker": t, "variant": variant,
                    "entry_time": df.index[i].isoformat(), "exit_time": exit_ts.isoformat(),
                    "entry_px": round(entry_px, 4), "exit_px": round(exit_px, 4),
                    "pnl_pct": round(pnl, 4),
                    "hold_min": round((exit_ts - df.index[i]).total_seconds() / 60, 1),
                    "exit_reason": reason,
                })
            in_pos = False
        all_trades.extend(trades)
        per_ticker[t] = {"signals": n_sig, "bars": len(df)}
        print(f"  {t}: {n_sig} signals, {len([x for x in trades if x['variant']=='scalper'])} trades/variant")

    return all_trades, per_ticker


def metrics(trades):
    pnls = np.array([t["pnl_pct"] for t in trades], dtype=float)
    n = len(pnls)
    if n == 0:
        return {"trades": 0}
    wins = pnls[pnls > 0]
    losses = pnls[pnls <= 0]
    gross_profit = wins.sum()
    gross_loss = -losses.sum()
    cum = np.cumsum(pnls)
    dd = float((np.maximum.accumulate(cum) - cum).max()) if n else 0.0
    holds = [t["hold_min"] for t in trades]
    return {
        "trades": n,
        "win_rate_pct": round(100 * len(wins) / n, 1),
        "avg_win_pct": round(float(wins.mean()), 3) if len(wins) else 0.0,
        "avg_loss_pct": round(float(losses.mean()), 3) if len(losses) else 0.0,
        "expectancy_pct": round(float(pnls.mean()), 3),
        "profit_factor": round(float(gross_profit / gross_loss), 3) if gross_loss > 0 else float("inf"),
        "max_drawdown_pct": round(dd, 3),
        "avg_hold_min": round(float(np.mean(holds)), 1),
        "total_pnl_pct": round(float(pnls.sum()), 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg_path = args.config
    out_path = args.out or os.path.join(os.path.dirname(os.path.abspath(cfg_path)), "results.json")
    cfg = load_config(cfg_path)

    trades, per_ticker = run_backtest(cfg)

    summary = {}
    for variant in ("scalper", "swing"):
        vt = [t for t in trades if t["variant"] == variant]
        summary[variant] = metrics(vt)

    results = {
        "config": {k: v for k, v in cfg.items() if k != "universe"},
        "universe": cfg["universe"],
        "per_ticker": per_ticker,
        "summary": summary,
        "trades": trades,
    }
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2, default=str)

    print("\n================ BACKTEST SUMMARY ================")
    print(f"config: timeframe={cfg['timeframe']} trend_tf={cfg['trend_timeframe']} "
          f"bb={cfg['bb_window']}/{cfg['bb_std']} squeeze={cfg['squeeze_mode']}")
    hdr = f"{'variant':<8} {'trades':>6} {'win%':>6} {'avgWin%':>8} {'avgLoss%':>9} {'exp%':>7} {'PF':>6} {'maxDD%':>7} {'avgHold':>9}"
    print(hdr)
    print("-" * len(hdr))
    for variant in ("scalper", "swing"):
        m = summary[variant]
        if m["trades"] == 0:
            print(f"{variant:<8} {'0':>6}  (no trades)")
            continue
        ah = m["avg_hold_min"]
        hold = f"{ah/60:.1f}h" if ah >= 120 else f"{ah:.0f}m"
        print(f"{variant:<8} {m['trades']:>6} {m['win_rate_pct']:>6} {m['avg_win_pct']:>8} "
              f"{m['avg_loss_pct']:>9} {m['expectancy_pct']:>7} {m['profit_factor']:>6} "
              f"{m['max_drawdown_pct']:>7} {hold:>9}")
    print(f"\nresults written to {out_path}")


if __name__ == "__main__":
    main()
