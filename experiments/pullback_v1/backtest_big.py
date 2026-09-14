"""Scaled-up backtest for the pullback-swing experiment (Rtb's 1h recipe).

Same 3-phase strategy as backtest.py, but:
  - mid_timeframe = 1h, RSI(14) + MACD on the 1h chart (per Rtb 2026-09-12)
  - daily 200-SMA macro filter
  - universe = S&P 500 (~500 liquid tickers), ~2y of 1h data
  - batched downloads (single-shot yfinance gets throttled at this size)

Reuses backtest.py's download/extract/simulate/metrics + the no-lookahead
selftest gate. Run: ~/workspace/venv/bin/python backtest_big.py
                    --config config_1h_2y_big.yaml --out results_1h_2y_big.json
"""

import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest as bt  # noqa: E402
import pullback_signal as ps  # noqa: E402

NY = "America/New_York"
DL_BATCH = 60


def load_config(path):
    with open(path) as f:
        cfg = yaml.safe_load(f)
    if "universe_file" in cfg:
        base = os.path.dirname(os.path.abspath(path))
        with open(os.path.join(base, cfg["universe_file"])) as f:
            cfg["universe"] = [t.strip() for t in f if t.strip()]
    return cfg


def download_batched(tickers, start, end, interval, period=None):
    """Per-batch yfinance download -> {ticker: extracted ohlcv} (None on failure)."""
    out = {}
    for i in range(0, len(tickers), DL_BATCH):
        b = tickers[i:i + DL_BATCH]
        print(f"  batch {i // DL_BATCH + 1}/{(len(tickers) + DL_BATCH - 1) // DL_BATCH} "
              f"({len(b)} tickers, {interval}) ...", flush=True)
        try:
            raw = bt.download(b, start, end, interval, period=period)
        except RuntimeError as e:
            print(f"    batch failed: {e}", flush=True)
            for t in b:
                out[t] = None
            continue
        for t in b:
            try:
                df = bt.extract_ticker(raw, t)
                out[t] = df if len(df) else None
            except Exception:
                out[t] = None
        time.sleep(3)
    return out


def run_backtest(cfg):
    tickers = cfg["universe"]
    start = pd.Timestamp(cfg["start"], tz=NY)
    end = pd.Timestamp(cfg["end"], tz=NY) + pd.Timedelta(days=1)
    dl_start = (start - pd.Timedelta(days=12)).strftime("%Y-%m-%d")
    dl_end = end.strftime("%Y-%m-%d")
    variants = (("scalper", cfg["exits_scalper"]),
                ("swing", cfg["exits_swing"]),
                ("swing_trail", cfg["exits_swing_trail"]))

    print(f"Downloading 1h data for {len(tickers)} tickers (batched) ...", flush=True)
    h1 = download_batched(tickers, dl_start, dl_end, "1h")
    print(f"Downloading daily data for {len(tickers)} tickers (batched) ...", flush=True)
    dly_map = download_batched(tickers, None, None, "1d", period="3y")

    all_trades, per_ticker = [], {}
    for t in tickers:
        df1, dly = h1.get(t), dly_map.get(t)
        if df1 is None or dly is None or len(df1) < 200:
            per_ticker[t] = {"signals": 0, "bars": 0, "skipped": True}
            continue
        if df1.index.tz is None:
            df1.index = df1.index.tz_localize(NY)
        df1 = df1[(df1.index >= pd.Timestamp(dl_start, tz=NY))
                  & (df1.index < pd.Timestamp(dl_end, tz=NY))]
        if len(df1) < 200:
            per_ticker[t] = {"signals": 0, "bars": len(df1), "skipped": True}
            continue
        m = ps.prepare_mid(df1, cfg)
        phases = ps.compute_phases(dly, m, cfg)
        signals = ps.generate_signals(dly, df1, cfg)
        assert (signals.index == m.index).all()

        w = (m.index >= start) & (m.index < end)
        funnel = {
            "phase1_bars": int((phases["phase1"] & w).sum()),
            "setup_bars": int((phases["setup"] & w).sum()),
            "trigger_bars": int((phases["trigger"] & w).sum()),
        }
        sig_idx = np.flatnonzero(signals.to_numpy() & np.asarray(w))
        trades = []
        blocked_until = -1
        for i in sig_idx:
            if i <= blocked_until:
                continue
            entry_px = float(m["open"].iloc[i])
            for variant, vcfg in variants:
                vc = dict(vcfg)
                vc.setdefault("stop_buffer_pct", cfg.get("stop_buffer_pct", 0.005))
                res = bt.simulate(m, phases, i, entry_px, variant, vc)
                if res is None:
                    continue
                exit_px, j, reason = res
                blocked_until = max(blocked_until, j)
                pnl = (exit_px / entry_px - 1) * 100
                trades.append({
                    "ticker": t, "variant": variant,
                    "entry_time": m.index[i].isoformat(),
                    "exit_time": m.index[j].isoformat(),
                    "entry_px": round(entry_px, 4), "exit_px": round(exit_px, 4),
                    "pnl_pct": round(pnl, 4),
                    "hold_hours": round((m.index[j] - m.index[i]).total_seconds() / 3600, 1),
                    "exit_reason": reason,
                })
        all_trades.extend(trades)
        per_ticker[t] = {"signals": int(len(sig_idx)), "bars": int(w.sum()), **funnel}
    return all_trades, per_ticker


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = load_config(args.config)
    out_path = args.out or os.path.join(
        os.path.dirname(os.path.abspath(args.config)), "results_1h_2y_big.json")

    if not bt._selftest():
        print("ABORTING: no-lookahead selftest failed")
        sys.exit(2)

    trades, per_ticker = run_backtest(cfg)
    summary = {}
    for variant in ("scalper", "swing", "swing_trail"):
        summary[variant] = bt.metrics([t for t in trades if t["variant"] == variant])

    with open(out_path, "w") as f:
        json.dump({"config": {k: v for k, v in cfg.items() if k != "universe"},
                   "universe": cfg["universe"], "per_ticker": per_ticker,
                   "summary": summary, "trades": trades}, f, indent=2, default=str)

    # Rtb 2026-09-12: display only variants 1 (scalper) and 3 (swing_trail)
    print("\n================ BACKTEST SUMMARY (1h recipe, big universe) ================")
    print(f"config: mid_timeframe={cfg['mid_timeframe']} rsi_source={cfg.get('rsi_source')} "
          f"sma={cfg['sma_period']} rsi=[{cfg['rsi_low']},{cfg['rsi_high']}] "
          f"macd={cfg['macd_fast']}/{cfg['macd_slow']}/{cfg['macd_signal']} ema={cfg['ema_period']} "
          f"universe={len(cfg['universe'])}")
    hdr = (f"{'variant':<11} {'trades':>6} {'win%':>6} {'avgWin%':>8} {'avgLoss%':>9} "
           f"{'exp%':>7} {'PF':>6} {'maxDD%':>7} {'avgHold':>8}")
    print(hdr)
    print("-" * len(hdr))
    for variant in ("scalper", "swing_trail"):
        m = summary[variant]
        if m["trades"] == 0:
            print(f"{variant:<11} {'0':>6}  (no trades)")
            continue
        ah = m["avg_hold_hours"]
        hold = f"{ah / 24:.1f}d" if ah >= 48 else f"{ah:.1f}h"
        print(f"{variant:<11} {m['trades']:>6} {m['win_rate_pct']:>6} {m['avg_win_pct']:>8} "
              f"{m['avg_loss_pct']:>9} {m['expectancy_pct']:>7} {m['profit_factor']:>6} "
              f"{m['max_drawdown_pct']:>7} {hold:>8}")
    print(f"\nresults written to {out_path}")


if __name__ == "__main__":
    main()
