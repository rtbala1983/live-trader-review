# Live Auto-Trader — architecture & ordered task list

**End goal:** screener runs every minute on live market data → auto-buys on signal → bracket
orders attach stop-loss + profit target at entry (sell prices submitted the moment shares are
bought). Built iteratively; every iteration is validated before the next begins.

## Task list (in order)

### Task 0 — Security hygiene (prereq, before any broker key exists)
- [ ] Rotate leaked secrets found in `trading_code.zip` (Discord/Tradier tokens, Alpaca keys, Sol `.env`)
- [ ] All future keys go through the Secure Vault / env vars, never in code

### Iteration 1 — Solid screener (DONE 2026-09-10)
- [x] 1.1 Lock v1 signal set: OR_BREAKOUT, VWAP_BREAKOUT, BULL_FLAG (from kiro/app_google/gap-and-go)
- [x] 1.2 Data spike: 1-min bars via yfinance proven for a watchlist
- [x] 1.3 Build `minute_screener.py` — watchlist in, signals out, no look-ahead
- [x] 1.4 Validate on historical 1-min replay — 30 signals over 5 sessions × 5 tickers, no crashes
- [x] 1.5 Feed decision (recorded below)
- [x] 1.6 Daily pre-screen → watchlist handoff: `watchlist_builder.py` reads the v2
      all-stocks `latest_screen_all.json` (top-10 per screener, deduped) and writes
      `watchlist.json`; `scan_live()` scans the current session. Daily 3:30pm cron runs
      `screen_all.py` then the builder automatically. Universe: all US common stocks,
      mid-cap and above ($2B+), no price filter, no S&P 500 restriction (changed 2026-09-13
      per Rtb; was frozen v1 S&P 500 $10-200). End-to-end test 2026-09-10: 20 tickers scanned,
      23 alerts.

#### Feed decision
- Prototype/research: **yfinance** — free, ~1-min delayed 1m bars, throttled on bulk; fine at
  watchlist scale (~20-30 names). Proven working.
- Paper trading: **Alpaca Basic (free)** — real-time IEX data, 30 WebSocket symbols (covers a
  ~30-name watchlist), 200 API calls/min, and bracket orders + paper trading in one account.
  One home for data + execution, zero cost.
- Live real money: **SIP feed required** (Alpaca Algo Trader Plus ~$99/mo). IEX-only quotes are
  unreliable for live fills; do not go live without it.

### Iteration 2 — Paper trading loop (no real money)
- [x] 2.0 Broker decision (2026-09-10): **Tradier**. Alpaca's key pair can't be stored in the
      Secure Vault (one secret per connector); Tradier's single bearer token can, which the
      unattended loop requires. Bracket orders emulated in code (entry fill -> stop + target
      placed immediately, plus a per-minute watchdog reconciling positions missing exits).
- [x] 2.1 Broker: Tradier **sandbox** connected 2026-09-10 (account VA33445750, margin). Skill: `~/workspace/skills/tradier/` (CLI `bin/tradier_api.py`).
- [x] 2.2 Executor: `executor.py` — emulated bracket (market entry, wait-fill, stop-loss + take-profit placed on fill) + `reconcile()` watchdog (exit filled -> cancel other; orphan -> re-place exits or flatten). Entry place/poll/cancel proven after-hours; stop+limit placement + cancel proven on sandbox. Full fill-path self-test (`bracket_selftest.py`, 1 share F) scheduled Fri 2026-09-11 06:40 MST.
- [x] 2.3 Position manager: `positions.py` — JSON state, no duplicate entries, no same-day re-entry after a close, max 5 open positions.
- [x] 2.4 Wire screener -> executor: `run_loop.py` built (dry-run default, `--paper` trades the sandbox). Continuous loop: `paper_loop.sh` ticks every 60s as a background process (zero AI usage; `run_loop.py` enforces Mon-Fri 06:30-13:00 MST itself); `scan_live()` uses one batched yfinance download per tick. Ops crons (weekdays): 7:00am supervisor, 10:00am + 12:30pm check-ins (silent unless fills/errors), Bracket: stop-loss rests at the broker as a GTC order, take-profit enforced in software by the watchdog. Positions are held until the stop or T1/T2 targets exit them — no EOD flatten (removed 2026-09-13 per Rtb; the 12:50pm flatten cron is deleted). Adaptive exits adopted 2026-09-13 per Rtb: risk R = max(1.5×ATR14, 0.5% of entry); stop = entry − R (GTC at broker); T1 = entry + 1.6R (sell half, stop to breakeven); T2 = entry + 3.0R (exit rest). 1:15pm EOD summary (now includes open positions). Paper-trading period (2-4 weeks) starts when the Fri 06:40 self-test passes.

### Iteration 3 — Risk & operations
- [ ] 3.1 Risk engine: position sizing (fixed fractional), daily loss halt, kill switch
- [ ] 3.2 Monitoring: WhatsApp alerts on fills/errors; daily P&L summary
- [ ] 3.3 Validation gate: Sol's walk-forward + overfitting detection on the live signal set
      before any sizing increase

### Iteration 4 — Live, small
- [ ] 4.1 Small real-money test (single share / minimum size), then scale deliberately

## Module map (as built)
- `minute_screener.py` — signal engine. Pure functions on 1-min bars; `replay_day()` for
  validation, `scan_live()` for the 1-min production loop.
- `watchlist_builder.py` — daily v1 screen -> watchlist.json handoff (built by 6am cron).
- `config.json` — env=sandbox, max_positions=5, position_notional=$5,000 (raised from $500 per Rtb 2026-12-14), adaptive exits: atr_stop_mult=1.5, t1_r_mult=1.6, t2_r_mult=3.0, min_r_pct=0.005.
- `positions.py` — JSON position state; no-dupes, no same-day re-entry.
- `executor.py` — Tradier paper executor: emulated brackets + `reconcile()` watchdog.
- `run_loop.py` — one loop pass: scan -> bracket entries -> watchdog. Dry-run default,
  `--paper` trades the sandbox.
- `bracket_selftest.py` — 1-share end-to-end bracket test (market-hours only).
- `stocktwits.py` — StockTwits social-sentiment pull (public API, unauthenticated).
  `get_sentiment(sym)` -> score -1..+1 from user-tagged Bullish/Bearish counts.
  Designed for once-daily use (morning watchlist); NOT polled per-minute.
  Annotation-only: scores are logged, never gate entries.
- `sentiment.json` — daily per-ticker sentiment, written by `watchlist_builder.py`
  after the watchlist; read by `run_loop.py` to annotate BUY log lines.
