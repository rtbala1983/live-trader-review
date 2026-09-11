# live-trader

Automated intraday stock trader — paper trading on Tradier sandbox.

## How it works

1. **Screener** (`minute_screener.py`) — scans 1-minute bars for three signals:
   `OR_BREAKOUT` (opening-range breakout), `VWAP_BREAKOUT`, `BULL_FLAG`.
2. **Watchlist** (`watchlist_builder.py`) — builds the daily watchlist from the
   frozen v1 daily swing screen (top 10 per screener, deduplicated).
3. **Executor** (`executor.py`) — emulated bracket orders: market entry, then on
   fill a stop-loss + take-profit are placed immediately. A `reconcile()`
   watchdog runs every minute: when one exit fills the other is canceled;
   orphaned positions get exits re-placed or are flattened.
4. **Loop** (`run_loop.py`) — one pass: scan → bracket entries → watchdog.
   Dry-run by default; `--paper` places real orders on the Tradier sandbox.

## Status

- Iteration 1 (screener): done, validated on historical replay.
- Iteration 2 (paper loop): built; paper-trading period in progress.
- Live money: not before the paper period + risk controls + validation gate.

## Config

`config.json` — `env` (`sandbox` only for now), `max_positions` (5),
`position_notional` ($500), `stop_pct` (2%), `target_pct` (4%).

## Safety

- Sandbox-only by default; no live-trading code path is wired up.
- Secrets are never committed — broker tokens live in the Secure Vault.
- `positions.json`, `trades.log`, `watchlist.json` are runtime state (git-ignored).
