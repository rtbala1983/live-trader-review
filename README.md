# live-trader

Automated stock trading bot — **paper trading only, Tradier sandbox. No real money.**
Goal: a fully automated system — screener finds candidates, loop buys on intraday
signal, exits are handled by ATR-adaptive risk rules.

## Pipeline

1. **Daily screen** (v2 all-stocks, `screen_all.py` in the swing-screen goal) —
   3 levels: L1 market cap ≥ $2B (mid-cap+, no price filter), L2 20-day avg
   volume > 1M + RSI(14) 35–79, L3 the three indicator screeners (breakout
   momentum, pullback to support, high volume movers). Runs 3:30pm Phoenix on
   finalized daily data.
2. **Watchlist** (`watchlist_builder.py`) — top 10 per L3 screener, deduplicated
   (~20–30 tickers) → `watchlist.json`, rebuilt daily for the next morning.
3. **Live loop** (`run_loop.py`, via `paper_loop.sh`, 60-second ticks Mon–Fri
   regular session 9:30am–4:00pm ET) — `minute_screener.py` scans 1-minute bars of the
   watchlist for three signals: `OR_BREAKOUT`, `VWAP_BREAKOUT`, `BULL_FLAG`.
4. **Executor** (`executor.py`) — market entry, then the adaptive exit bracket.
   `reconcile()` watchdog runs each tick: repairs missing stops, enforces
   software targets, flattens when protection can't be restored.
5. **Earnings guard** (`earnings.py`) — see Exit rules.

## Entry rules

- Position size: `qty = max(1, floor(5000 / price))` (~$5,000 notional per
  Rtb 2026-12-14; stocks over $5,000 get 1 share). Dollar risk per trade
  varies with ATR — risk-based sizing is a known follow-up, not yet adopted.
- Max 5 open positions. No duplicate open ticker. No same-day re-entry after
  an exit.
- Volume confirmation (2026-12-14): OR/VWAP breakout bar volume must be
  >= 1.5x the median volume of the prior 20 hourly bars; bull-flag breakout
  volume must exceed the pullback's average volume.
- Market filter (2026-12-14): no new long entries while SPY trades below
  its session VWAP.
- Trading window: regular session only, Mon-Fri 09:30-16:00 ET
  (evaluated in Eastern time; fixed 2026-12-14).
- Market entry; cancel if not filled within 60 seconds.
- No entries into earnings: if a ticker reports today or next session, the
  signal is skipped (`SKIP ... no entries into earnings`).
- Every trade alert names the signal that triggered it.
- StockTwits sentiment is annotation-only, never a gate.
- Short selling: explicitly deferred — long only.

## Exit rules (adaptive, adopted 2026-09-13)

- `R = max(1.5 × ATR(14) on 1-minute bars, 0.5% of entry price)`.
- Stop-loss = entry − R, placed **at the broker as a resting GTC order**
  (Tradier has no native bracket/OCO orders, so this is emulated).
- T1 = entry + 1.6R: sell half (qty ≥ 2) and move the remaining stop to
  breakeven; with 1 share, just move the stop to breakeven.
- T2 = entry + 3.0R: exit the rest at market.
- T1/T2 are **software-enforced** (the loop checks each minute); only the stop
  rests at the broker. (The sandbox rejects a resting limit-sell target while
  a stop is open — hence the split.)
- **No EOD flatten.** Positions are held overnight / multi-day until the stop
  or T1/T2 exits them.
- **Earnings exit:** never hold through an earnings announcement. Flatten during
  the last regular session before it (same day if the report is after-close,
  prior day if before-open). A stop-loss can't protect against an overnight
  earnings gap. Earnings dates via yfinance, cached per symbol per day,
  fail-open (unknown date = no action).
- Known watch item (not yet fixed): at T1 the half-sale fires and the stop is
  resized for the *assumed* remainder without fill confirmation — a fast
  whipsaw could theoretically leave an accidental short or a partially
  unprotected position. Parked per owner decision: monitor paper-trade logs,
  fix only if it actually occurs. See `fine_tune_ideas.md` ("Engineering watch
  list").

## Risk & safety rails

- Paper-only during validation. Live money not before the paper period +
  risk controls + an explicit validation gate.
- One bad tick never kills the loop: exceptions are logged, exit 0, next tick
  retries. A 7:00am supervisor cron restarts the loop if it's down
  (hard-gated by `.selftest_pass`).
- Missing/rejected stop → re-place; if protection can't be restored, flatten.
- Urgent fills, exits, and errors alert immediately; routine updates are bundled.
- A bad Yahoo quote must not kill a tick (log and continue).

## Schedules (America/Phoenix)

| What | When |
|---|---|
| V2 screen + watchlist build | Daily ~3:30pm |
| Paper loop (`paper_loop.sh`, 60s ticks) | Mon–Fri 9:30am–4:00pm ET |
| Loop supervisor (restart if down) | Daily 7:00am |
| Paper EOD summary (R/stop/T1/T2, scaling, exits, open) | Weekdays 1:15pm |
| Fresh-start verification (example one-off) | as scheduled |

## Validation status

- Paper-trading period started 2026-09-11 (2–4 week target).
- `fine_tune_ideas.md` is the testing list. Validated 2026-09-13 on a 6-month
  point-in-time replay (4,389 signals): **SMA200 gate, MACD filter, and
  screener-confluence bonus all rejected** — each kept subset underperformed
  its skipped subset. Gap screener (own, 4th): positive edge found, not yet
  wired in. Session-timing weighting: untested.
- Backtests must rebuild the full L1/L2/L3 funnel point-in-time per date —
  never reuse today's survivors against history (look-ahead bias).

## Requirements

- Python: `~/workspace/venv/bin/python` (yfinance, pandas). Never bare
  `python3` in crons — system site-packages are wiped on VM replacement.
- Tradier sandbox API key: stored via the secure vault / `tradier` skill, never
  in files or chat.
- yfinance for research + earnings dates; SIP feed (~$99/mo) required before
  any live trading.

## File map

- `run_loop.py` — one loop pass: watchdog → earnings guard → scan → entries.
- `executor.py` — entries, adaptive brackets, `reconcile()` watchdog, flatten.
- `earnings.py` — earnings-date guard (entry skip + pre-earnings flatten).
- `minute_screener.py` — 1-minute signal scan (`scan_live()`).
- `watchlist_builder.py` — daily watchlist from the v2 screen output.
- `positions.py` / `positions.json` — local position ledger (json is gitignored).
- `config.json` — venue, sizing, ATR/stop/target multiples, feature flags.
- `paper_loop.sh` — detached 60s loop launcher (survives turn end via setsid).
- `bracket_selftest.py` — sandbox bracket self-test (needs updating for T1/T2).
- `stocktwits.py` / `sentiment.json` — sentiment annotation (gitignored).
- `validate_layer1.py` / `validation_layer1.json` — Layer-1 filter check.
- `fine_tune_ideas.md` — brainstorming list, validation results, watch list.
- `ARCHITECTURE.md` — deeper design notes.
- `experiments/` — isolated research, never imported by the loop.

## Git workflow

Commit user-facing changes with a short imperative message; push to
`origin/main`. Runtime state (`positions.json`, `trades.log`, `watchlist.json`,
`sentiment.json`, `*_cache.json`) is gitignored and never committed.
