"""Isolated backtest for the pullback-swing experiment (3-phase strategy).

Usage:
    ~/workspace/venv/bin/python backtest.py --config config.yaml [--out results_1h.json]

Downloads 1h data (~1 month + warmup) + daily data (2y) for the universe,
runs pullback_signal.generate_signals(), and simulates three exit variants per
trade (scalper fixed, swing structure-stop + 2R, swing + trailing). No
compounding; per-trade % P&L only. No lookahead: conditions evaluated on bar t
enter at bar t+1's open (verified by _selftest() on synthetic data before the
real run).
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
import pullback_signal as ps  # noqa: E402

NY = "America/New_York"


def load_config(path):
    with open(path) as f:
        return yaml.safe_load(f)


def download(tickers, start, end, interval, period=None, tries=3):
    """Single yfinance request with retries (1h history allows ~730d, so 1mo is one shot)."""
    kw = dict(interval=interval, auto_adjust=True, progress=False, threads=True)
    if period:
        kw["period"] = period
    else:
        kw["start"], kw["end"] = start, end
    last_err = None
    for attempt in range(tries):
        try:
            df = yf.download(tickers, **kw)
            if df is not None and len(df) > 0:
                return df
            last_err = "empty result"
        except Exception as e:  # noqa: BLE001
            last_err = repr(e)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"yfinance {interval} download failed after {tries} tries: {last_err}")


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


def simulate(m, phases, entry_i, entry_px, variant, vcfg):
    """Walk mid-TF bars forward from entry; return (exit_px, exit_pos, reason) or None.

    Conservative: if stop and target both print in one bar, the stop fills first.
    """
    h = m["high"].to_numpy()
    low = m["low"].to_numpy()
    c = m["close"].to_numpy()
    ts = m.index
    n = len(m)
    if entry_i + 1 >= n:
        return None
    if variant == "scalper":
        target = entry_px * (1 + vcfg["target_pct"])
        stop = entry_px * (1 - vcfg["stop_pct"])
        for j in range(entry_i + 1, n):
            if low[j] <= stop:
                return stop, j, "stop"
            if h[j] >= target:
                return target, j, "target"
        return c[-1], n - 1, "expired"
    # swing variants: structure stop under the swing low known at entry
    sw = float(phases["swing_low"].iloc[entry_i])
    if not np.isfinite(sw):
        return None
    stop = sw * (1 - float(vcfg.get("stop_buffer_pct", 0.005)))
    if stop >= entry_px:  # gapped below support: invalid trade
        return None
    R = entry_px - stop
    target = entry_px + float(vcfg["risk_reward"]) * R
    use_trail = bool(vcfg.get("use_trail", False))
    trail = float(vcfg.get("trail_pct", 0.03))
    deadline = ts[entry_i] + pd.Timedelta(days=int(vcfg.get("max_hold_days", 20)))
    peak, floor = entry_px, stop
    for j in range(entry_i + 1, n):
        if h[j] > peak:
            peak = h[j]
        if use_trail:
            tf = peak * (1 - trail)
            if tf > floor:
                floor = tf
        if low[j] <= floor:
            return floor, j, ("trail" if floor > stop else "stop")
        if h[j] >= target:
            return target, j, "target"
        if ts[j] >= deadline:
            return c[j], j, "max_hold"
    return c[-1], n - 1, "expired"


def _selftest():
    """No-lookahead verification on synthetic data. Prints PASS/FAIL."""
    rng = np.random.default_rng(7)
    # Daily bars must cover the hourly range (phase 1 maps each hourly bar to
    # the prior completed daily bar; dates outside daily coverage -> NaN).
    bdays = pd.date_range("2025-01-01", periods=500, freq="B", tz=NY)
    rets = rng.normal(0.002, 0.008, len(bdays))
    dc = 100 * np.exp(np.cumsum(rets))
    d = pd.DataFrame({"open": dc * 0.999, "high": dc * 1.004,
                      "low": dc * 0.996, "close": dc, "volume": 1e6}, index=bdays)
    hidx = pd.date_range("2026-08-01 09:30", periods=800, freq="h", tz=NY)
    hc = 100 + np.cumsum(rng.normal(0, 0.15, 800))
    hc[700:730] -= np.linspace(0, 6, 30)   # planted dip
    hc[730:] += np.linspace(0, 6, 70)       # planted recovery
    h = pd.DataFrame({"open": hc, "high": hc + 0.2, "low": hc - 0.2,
                      "close": hc, "volume": 1e5}, index=hidx)
    cfg = {"mid_timeframe": "1h", "sma_period": 200, "rsi_period": 14,
           "rsi_low": 30, "rsi_high": 40, "swing_lookback": 50,
           "support_proximity_pct": 0.015, "use_daily_ma_support": True,
           "daily_ma_period": 50, "macd_fast": 12, "macd_slow": 26,
           "macd_signal": 9, "ema_period": 20,
           # generous window here: the selftest verifies the setup->trigger
           # mechanics, not the production window size
           "trigger_window": 60}
    m = ps.prepare_mid(h, cfg)
    ph = ps.compute_phases(d, m, cfg)
    sig = ps.generate_signals(d, h, cfg)
    checks = []
    expected = ph["trigger"].shift(1).fillna(False).astype(bool).to_numpy()
    checks.append(("entry_is_next_bar", bool((sig.to_numpy() == expected).all())))
    checks.append(("no_signal_bar0", not bool(sig.iloc[0])))
    # the planted dip+recovery must produce at least one setup and one trigger
    checks.append(("synthetic_setup", bool(ph["setup"].any())))
    checks.append(("synthetic_trigger", bool(ph["trigger"].any())))
    cols = ["rsi", "macd", "macd_sig", "ema", "swing_low", "sma_daily",
            "phase1", "phase2", "phase3", "all", "setup", "armed", "trigger"]
    trunc_ok = True
    for k in (120, 400, len(m) - 1):
        ph_tr = ps.compute_phases(d, m.iloc[:k + 1], cfg)
        a = ph.iloc[k][cols].fillna(-9999).to_numpy(dtype=float)
        b = ph_tr.iloc[k][cols].fillna(-9999).to_numpy(dtype=float)
        if not np.allclose(a, b, rtol=1e-9, atol=1e-9):
            trunc_ok = False
    checks.append(("truncate_stable", trunc_ok))
    ok = all(v for _, v in checks)
    print("SELFTEST " + ("PASS" if ok else "FAIL"),
          {k: v for k, v in checks}, flush=True)
    return ok


def run_backtest(cfg):
    tickers = cfg["universe"]
    start = pd.Timestamp(cfg["start"], tz=NY)
    end = pd.Timestamp(cfg["end"], tz=NY) + pd.Timedelta(days=1)
    dl_start = (start - pd.Timedelta(days=12)).strftime("%Y-%m-%d")
    dl_end = end.strftime("%Y-%m-%d")
    variants = (("scalper", cfg["exits_scalper"]),
                ("swing", cfg["exits_swing"]),
                ("swing_trail", cfg["exits_swing_trail"]))

    print(f"Downloading 1h data for {len(tickers)} tickers ...", flush=True)
    raw_1h = download(tickers, dl_start, dl_end, "1h")
    print(f"Downloading daily data for {len(tickers)} tickers ...", flush=True)
    raw_daily = download(tickers, None, None, "1d", period="2y")

    all_trades, per_ticker = [], {}
    for t in tickers:
        df1 = extract_ticker(raw_1h, t)
        if df1.index.tz is None:
            df1.index = df1.index.tz_localize(NY)
        df1 = df1[(df1.index >= pd.Timestamp(dl_start, tz=NY))
                  & (df1.index < pd.Timestamp(dl_end, tz=NY))]
        dly = extract_ticker(raw_daily, t)
        if len(df1) < 200:
            print(f"  {t}: only {len(df1)} 1h bars, skipped")
            per_ticker[t] = {"signals": 0, "bars": len(df1)}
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
                res = simulate(m, phases, i, entry_px, variant, vc)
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
        nv = len([x for x in trades if x["variant"] == "scalper"])
        print(f"  {t}: {len(sig_idx)} signals ({funnel['phase1_bars']}/"
              f"{funnel['setup_bars']}/{funnel['trigger_bars']} phase funnel), "
              f"{nv} trades/variant")
    return all_trades, per_ticker


def metrics(trades):
    pnls = np.array([t["pnl_pct"] for t in trades], dtype=float)
    n = len(pnls)
    if n == 0:
        return {"trades": 0}
    wins = pnls[pnls > 0]
    losses = pnls[pnls <= 0]
    gp, gl = wins.sum(), -losses.sum()
    cum = np.cumsum(pnls)
    dd = float((np.maximum.accumulate(cum) - cum).max())
    holds = [t["hold_hours"] for t in trades]
    return {
        "trades": n,
        "win_rate_pct": round(100 * len(wins) / n, 1),
        "avg_win_pct": round(float(wins.mean()), 3) if len(wins) else 0.0,
        "avg_loss_pct": round(float(losses.mean()), 3) if len(losses) else 0.0,
        "expectancy_pct": round(float(pnls.mean()), 3),
        "profit_factor": round(float(gp / gl), 3) if gl > 0 else float("inf"),
        "max_drawdown_pct": round(dd, 3),
        "avg_hold_hours": round(float(np.mean(holds)), 1),
        "total_pnl_pct": round(float(pnls.sum()), 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = load_config(args.config)
    out_path = args.out or os.path.join(
        os.path.dirname(os.path.abspath(args.config)), "results.json")

    if not _selftest():
        print("ABORTING: no-lookahead selftest failed")
        sys.exit(2)

    trades, per_ticker = run_backtest(cfg)
    summary = {}
    for variant in ("scalper", "swing", "swing_trail"):
        summary[variant] = metrics([t for t in trades if t["variant"] == variant])

    with open(out_path, "w") as f:
        json.dump({"config": {k: v for k, v in cfg.items() if k != "universe"},
                   "universe": cfg["universe"], "per_ticker": per_ticker,
                   "summary": summary, "trades": trades}, f, indent=2, default=str)

    print("\n================ BACKTEST SUMMARY ================")
    print(f"config: mid_timeframe={cfg['mid_timeframe']} "
          f"sma={cfg['sma_period']} rsi=[{cfg['rsi_low']},{cfg['rsi_high']}] "
          f"macd={cfg['macd_fast']}/{cfg['macd_slow']}/{cfg['macd_signal']} ema={cfg['ema_period']}")
    hdr = (f"{'variant':<11} {'trades':>6} {'win%':>6} {'avgWin%':>8} {'avgLoss%':>9} "
           f"{'exp%':>7} {'PF':>6} {'maxDD%':>7} {'avgHold':>8}")
    print(hdr)
    print("-" * len(hdr))
    for variant in ("scalper", "swing", "swing_trail"):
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
