# Live benchmark (2026-12-14, CoinGecko Analyst key)

All numbers from real runs against `pro-api.coingecko.com` on 2026-12-14 ~01:17–01:24 UTC.
Data by CoinGecko API.

## Scan performance (limit 16 young pools)

| Run | Pools scored | API calls | Wall time | PASS | WATCH | REJECT |
|---|---|---|---|---|---|---|
| 01:17 UTC (limit 12, serial) | 12 | 38 | 52.8s | 0 | 3 | 9 |
| 01:18 UTC (parallel + two-phase) | 16 | 38 | 25.4s | 1 | 3 | 12 |
| 01:20 UTC | 16 | 38 | 26.9s | 0 | 4 | 12 |
| 01:21 UTC (liquidity formula fix) | 16 | 39 | 26.9s | 2 | 3 | 11 |
| 01:24 UTC (+ wallet guard) | 16 | 39 | 23.8s | 2 | 3 | 11 |

Repeatability: same top WATCH/PASS set (XPAY, TENEO, NBR) across consecutive scans;
scores move only as live reserve/volume/holder fields move. 11–12 of 16 young,
liquid, high-volume pools are hard-rejected — mostly single-wallet ≥80% supply.

## Traps caught in the wild (same scans)

- VYN: developer wallet 94.5% of supply, top-10 97.6%, volume/reserve ≈50×.
- MONERO / Stellar / NBR (CLMM): reserve ≈ FDV ($1.68B / $1.87B / $236M reported),
  top-10 100% — depth-capped and hard-rejected.
- XPAY, TENEO, NBR, UOF: multiple different mints sharing one symbol in a single
  scan — impersonation warning + −5 each.
- TENEO: 53 unique wallets behind 300 recent trades, top wallet 23% of trades.

## Ledger calibration (first check, minutes after calls — small sample)

76 calls re-priced. REJECT 20–39 band: 5/35 already down ≥90% (survival 0.86);
PASS/WATCH bands: 0 dead so far. This is minutes-scale, not a track record —
`--evaluate` exists so the number keeps being measured honestly.

## Tests

13 unit tests (scoring rubric, hard rejects, wash monotonicity, missing-data
safety): `python3 tests/run.py` → 13 passed. No network needed.
