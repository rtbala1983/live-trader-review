# Paper-trader P&L rebuild — full closed-trade history
Rebuilt 2026-10-15 ~7:45 PM MST from ~/workspace/live-trader/positions.json + trades.log
Method: per tracker records; scaled trades = T1 half (actual log fill price, T1 event matched by symbol+signal) + riding half at broker-recorded close price. Unscaled = qty x (close-entry). SLDE: T1 half only (9sh @ 26.52 vs 26.28 = +$2.16); its 10sh flatten had no recorded price.

| # | Symbol | Signal | Entry date | Close reason | Entry | Exit | Qty basis | P&L |
|---:|---|---|---|---|---:|---:|---|---:|
| 1 | INGM | VWAP_BREAKOUT | 2026-09-14 | stop-loss | 27.06 | 18.0@close 26.92 | -2.52 |
| 2 | CXW | VWAP_BREAKOUT | 2026-09-14 | take-profit-T2 | 34.29 | 14.0@close 35.14 | +11.90 |
| 3 | DBRG | VWAP_BREAKOUT | 2026-09-14 | stop-loss | 15.93 | 31.0@close 15.85 | -2.48 |
| 4 | AEHR | OR_BREAKOUT | 2026-09-14 | stop-loss | 86.93 | sold 2@87.68, 3.0g@86.93 | +1.50 |
| 5 | BWIN | OR_BREAKOUT | 2026-09-15 | stop-loss | 32.46 | 15.0@close 32.3 | -2.40 |
| 6 | RUM | OR_BREAKOUT | 2026-09-15 | stop-loss | 8.32 | 60.0@close 8.28 | -2.40 |
| 7 | TENB | OR_BREAKOUT | 2026-09-15 | stop-loss | 38.33 | 13.0@close 38.14 | -2.47 |
| 8 | SAIL | VWAP_BREAKOUT | 2026-09-15 | stop-loss | 20.31 | 24.0@close 20.21 | -2.40 |
| 9 | CRWD | VWAP_BREAKOUT | 2026-09-15 | stop-loss | 240.44 | sold 1@242.45, 1.0g@240.44 | +2.01 |
| 10 | NET | OR_BREAKOUT | 2026-09-15 | stop-loss | 328.49 | 1.0@close 326.85 | -1.64 |
| 11 | S | OR_BREAKOUT | 2026-09-15 | take-profit-T2 | 23.31 | sold 10@23.515, 11.0g@23.6801 | +6.12 |
| 12 | SLDE | OR_BREAKOUT | 2026-09-15 | stop-repair (T1 half only) | 26.28 | sold 9@26.52; 10sh flatten unpriced | +2.16 |
| 13 | ABNB | OR_BREAKOUT | 2026-09-16 | stop-loss | 170.26 | 2.0@close 168.27 | -3.98 |
| 14 | OXY | OR_BREAKOUT | 2026-09-17 | stop-loss | 59.29 | 8.0@close 58.49 | -6.40 |
| 15 | NEOG | OR_BREAKOUT | 2026-09-21 | stop-loss | 13.56 | sold 18@13.954, 18.0g@13.56 | +7.09 |
| 16 | ZS | OR_BREAKOUT | 2026-09-21 | stop-loss | 205.38 | sold 1@214.7, 1.0g@205.38 | +9.32 |
| 17 | RMBS | OR_BREAKOUT | 2026-09-21 | take-profit-T2 | 98.30 | sold 2@104.2, 3.0g@105.25 | +32.65 |
| 18 | XXI | OR_BREAKOUT | 2026-09-22 | stop-loss | 6.75 | 74.0@close 6.56 | -14.06 |
| 19 | NTRA | OR_BREAKOUT | 2026-09-23 | take-profit-T2 | 393.14 | ~half@403.77, 1.0g@413.62 (est) | +31.11 |
| 20 | OCTV | OR_BREAKOUT | 2026-09-23 | stop-loss | 19.90 | 25.0@close 19.21 | -17.25 |
| 21 | ASAN | OR_BREAKOUT | 2026-09-23 | stop-loss | 9.47 | 52.0@close 9.18 | -15.08 |
| 22 | TWST | OR_BREAKOUT | 2026-09-24 | stop-loss | 176.69 | 2.0@close 170.06 | -13.26 |
| 23 | RXRX | OR_BREAKOUT | 2026-09-24 | take-profit-T2 | 3.71 | sold 67@3.96, 67.0g@4.1566 | +46.67 |
| 24 | ASX | OR_BREAKOUT | 2026-09-24 | stop-loss | 43.77 | 11.0@close 42.94 | -9.13 |
| 25 | TXN | OR_BREAKOUT | 2026-09-25 | stop-loss | 278.29 | 1.0@close 274.12 | -4.17 |
| 26 | VOYA | OR_BREAKOUT | 2026-09-25 | stop-loss | 96.80 | 5.0@close 95.67 | -5.65 |
| 27 | VRTX | OR_BREAKOUT | 2026-09-28 | stop-loss | 528.28 | 1.0@close 522.31 | -5.97 |
| 28 | MSFT | OR_BREAKOUT | 2026-09-28 | take-profit-T2 | 506.92 | ~half@518.38, 1.0g@530.04 (est) | +34.58 |
| 29 | SONO | OR_BREAKOUT | 2026-09-28 | stop-loss | 17.78 | 28.0@close 17.42 | -10.08 |
| 30 | PBF | OR_BREAKOUT | 2026-09-29 | take-profit-T2 | 74.06 | sold 3@78.715, 3.0g@80.555 | +33.45 |
| 31 | XOM | OR_BREAKOUT | 2026-09-29 | take-profit-T2 | 161.08 | sold 1@164.215, 2.0g@168.2351 | +17.45 |
| 32 | GMAB | OR_BREAKOUT | 2026-09-30 | stop-loss | 35.54 | 14.0@close 35.14 | -5.60 |
| 33 | CDNA | OR_BREAKOUT | 2026-10-01 | stop-loss | 66.93 | sold 3@69.68, 4.0g@66.93 | +8.25 |
| 34 | P | OR_BREAKOUT | 2026-10-01 | take-profit-T2 | 134.12 | sold 1@138.9399, 2.0g@143.19 | +22.96 |
| 35 | STM | OR_BREAKOUT | 2026-10-05 | stop-loss | 56.84 | sold 4@58.3, 4.0g@56.84 | +5.84 |
| 36 | COHU | OR_BREAKOUT | 2026-10-05 | stop-loss | 73.04 | 6.0@close 71.35 | -10.14 |
| 37 | DK | OR_BREAKOUT | 2026-10-05 | stop-loss | 74.10 | sold 3@77.005, 3.0g@74.1 | +8.72 |
| 38 | MTSI | OR_BREAKOUT | 2026-10-06 | stop-loss | 343.48 | 1.0@close 335.64 | -7.84 |
| 39 | TXG | OR_BREAKOUT | 2026-10-07 | stop-loss | 74.90 | sold 3@82.66, 3.0g@74.9 | +23.28 |
| 40 | GDS | OR_BREAKOUT | 2026-10-07 | stop-loss | 30.07 | sold 8@31.57, 8.0g@30.07 | +12.00 |
| 41 | CEG | OR_BREAKOUT | 2026-10-07 | stop-loss | 295.69 | 1.0@close 286.18 | -9.51 |
| 42 | INTR | OR_BREAKOUT | 2026-10-08 | stop-loss | 7.28 | sold 34@7.62, 34.0g@7.28 | +11.56 |
| 43 | SBS | OR_BREAKOUT | 2026-10-08 | stop-loss | 6.61 | 75.0@close 6.49 | -9.00 |
| 44 | IFF | OR_BREAKOUT | 2026-10-12 | take-profit-T2 | 84.85 | 5.0@close 87.2 | +11.75 |
| 45 | AMT | OR_BREAKOUT | 2026-10-12 | stop-loss | 182.81 | 2.0@close 179.73 | -6.16 |
| 46 | MTCH | OR_BREAKOUT | 2026-10-13 | take-profit-T2 | 41.63 | sold 6@42.615, 6.0g@43.45 | +16.83 |
| 47 | DHT | OR_BREAKOUT | 2026-10-13 | stop-loss | 26.53 | 18.0@close 25.97 | -10.08 |
| 48 | ATRC | OR_BREAKOUT | 2026-10-14 | stop-loss | 56.91 | sold 4@58.42, 4.0g@56.91 | +6.04 |
| 49 | EQH | OR_BREAKOUT | 2026-10-14 | stop-loss | 52.75 | 9.0@close 52.07 | -6.12 |
| 50 | BSP | OR_BREAKOUT | 2026-10-15 | stop-loss | 58.30 | 8.0@close 54.04 | -34.08 |

**Total realized: $+143.37 across 50 priced closes** (13 closes had no recorded price and are excluded — 8 Sep-11 eod-flatten, 4 gone-stop-canceled, SLDE 10sh flatten).
