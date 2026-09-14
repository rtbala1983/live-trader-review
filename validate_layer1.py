"""Layer-1 counterfactual validation: the 9 paper trades from Fri 2026-09-11.

Point-in-time discipline: all indicators (SMA200, MACD, screener hits) computed
on daily bars through Thu 2026-09-10's close only (yfinance end=2026-09-11,
exclusive). Exits reconstructed from 1-min bars at the EOD-flatten timestamps.
"""
import sys, json
import pandas as pd
import numpy as np
import yfinance as yf

sys.path.insert(0, "/home/hatch/workspace/goals/daily-swing-trade-stock-screen/hidden_files")
from screen import base_metrics, screen_breakout, screen_pullback, screen_volume_movers

TRADES = [
    # symbol, qty, entry_px, signal, flatten_time_utc
    ("DVN",  10,  49.89, "OR_BREAKOUT",   "2026-09-11T19:50:33"),
    ("OXY",   8,  61.15, "OR_BREAKOUT",   "2026-09-11T19:50:34"),
    ("HPQ",  14,  34.88, "VWAP_BREAKOUT", "2026-09-11T19:50:36"),
    ("VZ",    9,  50.65, "OR_BREAKOUT",   "2026-09-11T19:50:38"),
    ("COP",   3, 136.66, "OR_BREAKOUT",   "2026-09-11T19:50:39"),
    ("TECH",  6,  72.34, "VWAP_BREAKOUT", "2026-09-11T19:52:11"),
    ("NEM",   3, 126.48, "VWAP_BREAKOUT", "2026-09-11T19:52:13"),
    ("EOG",   3, 147.11, "OR_BREAKOUT",   "2026-09-11T19:52:15"),
    ("LYB",   7,  63.72, "OR_BREAKOUT",   "2026-09-11T19:52:17"),
]
SYMS = [t[0] for t in TRADES]

def macd_state(close):
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    sig = macd.ewm(span=9, adjust=False).mean()
    return float(macd.iloc[-1]), float(sig.iloc[-1]), float((macd - sig).iloc[-1])

def main():
    out = []
    # daily data through 9/10 (end is exclusive) — for indicators
    daily = yf.download(SYMS, period="1y", end="2026-09-11", interval="1d",
                        group_by="ticker", auto_adjust=True, progress=False, threads=True)
    # 1-min bars for 9/11 — for exit reconstruction
    mins = yf.download(SYMS, period="2d", interval="1m",
                       group_by="ticker", auto_adjust=True, progress=False, threads=True)
    for sym, qty, entry, sig, flat_t in TRADES:
        d = daily[sym].dropna()
        d = d[d.index < "2026-09-11"]  # hard guarantee: nothing past 9/10
        close = d["Close"]
        last_close = float(close.iloc[-1])          # 9/10 close
        sma200 = float(close.tail(200).mean())
        macd, sigl, hist = macd_state(close)

        # confluence: run the frozen v1 screeners on 9/10 data
        m = base_metrics(d)
        conf, setups = 0, []
        if m is not None:
            for name, fn in (("breakout", screen_breakout),
                             ("pullback", screen_pullback),
                             ("volume", screen_volume_movers)):
                hit = fn(sym, d, m)
                if hit:
                    conf += 1
                    setups.append(name)

        # exit: first 1-min bar at/after flatten time
        md = mins[sym].dropna()
        day = md[md.index >= "2026-09-11"]
        exit_px = float(day["Close"].iloc[0]) if len(day) else float(d["Close"].iloc[-1])
        # refine: bar closest to flatten timestamp
        ft = pd.Timestamp(flat_t, tz="UTC")
        cands = md[md.index >= ft - pd.Timedelta("2min")]
        if len(cands):
            exit_px = float(cands["Close"].iloc[0])

        pnl = (exit_px - entry) * qty
        out.append({
            "symbol": sym, "qty": qty, "entry": entry, "signal": sig,
            "exit": round(exit_px, 2), "pnl": round(pnl, 2),
            "close_9_10": round(last_close, 2),
            "sma200": round(sma200, 2),
            "above_sma200_close": last_close > sma200,
            "above_sma200_entry": entry > sma200,
            "macd": round(macd, 3), "macd_signal": round(sigl, 3),
            "macd_bullish": macd > sigl,
            "confluence": conf, "setups": setups,
            "passed_common_filters": m is not None,
        })
    return out

if __name__ == "__main__":
    res = main()
    json.dump(res, open("/home/hatch/workspace/live-trader/validation_layer1.json", "w"), indent=1)
    tot = sum(r["pnl"] for r in res)
    print(f"{'SYM':<6}{'entry':>8}{'exit':>8}{'P&L':>9}  SMA200gate  MACDbull  conf")
    for r in res:
        print(f"{r['symbol']:<6}{r['entry']:>8.2f}{r['exit']:>8.2f}{r['pnl']:>9.2f}  "
              f"{str(r['above_sma200_close']):>9}  {str(r['macd_bullish']):>8}  {r['confluence']} ({','.join(r['setups'])})")
    print(f"\nTotal P&L: {tot:.2f}")
    for name, key in (("SMA200 gate (9/10 close)", "above_sma200_close"),
                      ("SMA200 gate (entry px)", "above_sma200_entry"),
                      ("MACD bullish", "macd_bullish")):
        kept = [r for r in res if r[key]]; skip = [r for r in res if not r[key]]
        print(f"{name}: keep {len(kept)} P&L {sum(r['pnl'] for r in kept):+.2f} | "
              f"skip {len(skip)} P&L {sum(r['pnl'] for r in skip):+.2f}")
    c2 = [r for r in res if r["confluence"] >= 2]; c1 = [r for r in res if r["confluence"] < 2]
    print(f"Confluence>=2: {len(c2)} P&L {sum(r['pnl'] for r in c2):+.2f} | "
          f"confluence<2: {len(c1)} P&L {sum(r['pnl'] for r in c1):+.2f}")
