# Live-trader fine-tuning ideas (testing comes after brainstorming)

Status: brainstorming. Nothing is implemented yet.

## Testing plan (agreed 2026-09-13)

Counterfactual validation: for each past paper trade, reconstruct entry-day indicators point-in-time (no lookahead) and check:
- Would the SMA200 gate have allowed it? (price above SMA200?)
- Would the MACD filter have allowed it? (MACD state at entry?)
- How many screeners did it qualify in? (confluence count)
Then compare: P&L of trades the filters would have kept vs. skipped.
- Layer 1 (quick, illustrative): our ~9 paper trades from Fri 9/11 — tiny sample, anecdote not evidence.
- Layer 2 (real): same harness over the 6-month backtest signal set (thousands of signals) — that's where statistical answers come from.

## Layer-1 results (2026-09-13)

Script: `validate_layer1.py` → `validation_layer1.json`. Point-in-time: indicators on daily bars through 9/10 close only; exits from 1-min bars at the EOD-flatten timestamps. Total realized P&L of the 9 trades: **+$6.79** (~$4,500 deployed; old ±2% exits, flattened EOD).

- **SMA200 gate**: kept 9/9 (+$6.79), skipped 0. No-op on this sample — all were S&P 500 names above their 200-day. Nothing learned; needs Layer 2.
- **MACD filter** (MACD line > signal on 9/10): kept 2 (DVN +$1.40, HPQ +$7.21 → +$8.61), skipped 7 (−$1.82). Suggestive — it kept the only two winners — but n=9, could be luck. Worth Layer-2 testing.
- **Confluence** (frozen v1 screeners on 9/10 data): only VZ qualified in 2 screeners (breakout+pullback) and it lost −$1.53. No conclusion possible from n=1.

## Layer-2 results (2026-09-13)

Script: `hidden_files/layer2_filters.py` → `layer2_signals.jsonl` (4,389 signals) + `layer2_summary.json`. Re-ran the 6-month point-in-time replay (26 weekly Fridays, same L1/L2/L3 funnel + 20-bar dedup as `backtest_all.py`, 2y of daily data), computed all three filter features strictly on bars ≤ signal date, forward returns from signal-date close. Baseline: **+1.25% avg at 10d, 55.2% positive** — consistent with the earlier backtest blend.

- **SMA200 gate — REJECTED**: keep (n=3,466) +1.15% vs skip (n=923) +1.62% at 10d; gap widens at 20d (+1.48% vs +3.02%). Retained 78.5% of winners but rejected only 20.4% of losers — cuts winners more than losers.
- **MACD filter — REJECTED**: keep (n=2,593) +0.76% vs skip (n=1,796) +1.96% at 10d, harm consistent across all three screeners. Overturns the Layer-1 anecdote (kept the 2 winners out of 9) — exactly why Layer 2 was run.
- **Confluence bonus — REJECTED**: dual-qualifiers (289 ticker-dates) −0.20% at 10d, 48.8% positive, vs single-screener +1.39%, 55.8%. Do not add.
- Working hypothesis: the screens already select for momentum; stacking trend-confirmation filters on top selects later, more extended, more "obvious" entries — buying higher, worse forward returns.
- Verdict: the three proposed entry filters are dead. The fine-tuning list now stands at: own gap screener + session timing as the remaining proposed ideas; adaptive exits already implemented (still needs sandbox validation).

## Decided — implemented

- **Adaptive exits** (implemented 2026-09-13, per Rtb): fixed ±2% replaced. R = max(1.5×ATR14 on 1-min bars, 0.5% of entry); stop = entry − R (GTC at broker); T1 = entry + 1.6R (sell half if qty≥2 else just move stop, stop → breakeven); T2 = entry + 3.0R (exit rest). Sizing unchanged ($500/1-share). Note: dollar-risk per trade now varies with ATR since sizing is still notional — risk-based sizing is the natural follow-up.

## Decided — risk rules (implemented 2026-09-13)

- **Exit before earnings** (per Rtb): never hold a position through an earnings announcement — flatten during the last regular session before it (same day if AMC, prior day if BMO). Rationale: a stop-loss can't protect against an overnight earnings gap; the stock opens straight through it. Implemented in `earnings.py`, hooked into `run_loop.py`: open positions reporting today/next session are flattened each tick, and signals into earnings are skipped at entry. Earnings dates via yfinance `get_earnings_dates`, cached per symbol per day, fail-open. Flag: `earnings_exit` in `config.json`.

## Decided — test/implement after brainstorming

- **Own gap screener (4th)** — build it ourselves on our mid-cap+ universe instead of depending on a pasted list. Two integration points: (a) daily — stocks that gapped up and closed strong → watchlist; (b) intraday — only take OR breakouts when today's gap ≥ threshold. (Rtb's take 2026-09-13: our own screener beats a manual daily paste.)
- **Session timing** — gap system tags OPEN vs OPEN-MID; our loop trades 6:30am–1pm uniformly. Weight signals by time of day if paper logs show time-dependence.

## Proposed — awaiting decision

4. **Adaptive exits** (from InvexGlobal report 2026-09-13) — structure/ATR-based stop with T1 ~1.6R / T2 ~3R targets, instead of fixed ±2%. Their risk math: stop below structure, scale at 1.6R, trail runner to 3R.
   - Test: does adaptive exit beat fixed ±2% on the 6-month backtest signals? Note their per-trade risk is ~1% of portfolio; ours is $500 fixed.
5. **Confluence bonus** — extra score when a stock qualifies in more than one of our own screeners (breakout / pullback / volume).
   - Test: do dual-screener qualifiers outperform single-screener ones in the 6-month backtest?
   - Caution: screeners overlap (breakout score already includes volume), so bonus must stay small; breakout was the weakest screener in backtest.
2. **SMA200 long-term trend gate** — require daily close above SMA200 in the screeners (bull-market-only filter, same as the pullback research recipe).
   - Test: does it cut losers more than winners in the 6-month backtest? Watch for universe shrinkage (fewer qualifiers → thinner watchlist).
3. **MACD filter** — add MACD cross / MACD-above-signal as an entry or scoring factor (also from the pullback research recipe).
   - Test: does MACD confirmation improve signal quality vs. price/RSI/volume alone?

## Engineering watch list (parked, not implemented)

- **T1 half-sale / stop-resize race** (parked 2026-09-13, per Rtb): at T1 the code fires the half-sale market order and immediately moves the stop for the *assumed* remainder without fill confirmation. Failure modes: stale full-size stop fills after the sale → accidental short; slow/rejected sale → partial position under-protected; local qty marked "scaled" before fill confirmed. Rtb's call: don't fix now — monitor in future paper trades via reconcile/EOD logs, decide based on how often it actually bites. Simplification option on the table if it does: drop the half-sale, T1 just moves stop to breakeven (already the 1-share behavior).

## Rejected

- Short signals / shorting engine — explicitly deferred by Rtb (2026-09-13).
- External LONG-list confluence — superseded by own gap screener; manual daily paste is a dependency we don't want (2026-09-13).
