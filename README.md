# 🛡️ PoolSentinel — autonomous Solana new-pool risk agent

**Data by CoinGecko API.** Built for the Superteam × CoinGecko “Long Tail” hackathon (AI Agents track).

Every day thousands of new Solana pools appear; most are traps — a developer wallet holding 90%+ of
supply, wash-traded volume, or “liquidity” that vanishes on the first sell. PoolSentinel is an agent
that does the due diligence a careful human would, on its own, and shows its work:

1. **Scouts** young Solana pools (≤24h, real reserve + volume) via CoinGecko's Analyst **megafilter**,
   cross-checked against **new pools**.
2. **Enriches** each candidate with **token info** (mint/freeze authority, developer holding, GT score),
   **top holders**, and **recent trades** — skipping the heavy trades payload for pools already
   hard-rejected (two-phase enrichment, 6-way parallel).
3. **Scores 0–100 with a fully explainable rubric** (below). Every component cites the exact field
   and number behind it. Hard rejects (live mint/freeze authority, honeypot flag, single wallet ≥50%,
   developer ≥50%, top-10 ≥90%, fictional reserve) override the score.
4. **Acts on its own**: `--watch` loops forever, alerting (Telegram webhook) only on *new* PASS/WATCH
   pools, never repeating itself.
5. **Grades its own homework**: every call goes into a paper ledger; `--evaluate` re-prices past
   calls and reports survival rate + median move by verdict/score band, so the rubric can be
   calibrated against outcomes instead of vibes.
6. **Guards your wallet**: `--wallet <address>` cross-checks your Solana holdings (CoinGecko wallet
   balances) against the scan and flags risky overlap.

Extra traps it catches that simple screeners miss:

- **Wash loops** — unique-wallet ratio and top-wallet share over recent trades, plus anomalous-trade flags.
- **One-sided markets** — buys with almost no sells is scored as a trap, not strength.
- **Symbol impersonation** — different mints sharing one symbol in the same scan get flagged and penalised.
- **CLMM reserve inflation** — concentrated-liquidity pools reporting reserve ≈ FDV get depth-capped.
- **Volume/reserve absurdity** — 50× daily turnover of the reserve is penalised, not celebrated.

## Run it (2 minutes, zero dependencies)

Python 3.10+ standard library only — nothing to `pip install`.

```bash
cp .env.example .env        # put your CoinGecko API key in .env
python3 sentinel.py                 # one live scan, summary table
python3 sentinel.py --brief         # full markdown brief with reasons
python3 sentinel.py --watch 900     # autonomous loop, alert on new PASS/WATCH
python3 sentinel.py --evaluate      # re-price ledger calls, calibration report
python3 sentinel.py --wallet <SOLANA_WALLET>
python3 app.py                      # dashboard at http://127.0.0.1:8765 (key stays server-side)
python3 -m pytest tests -q          # or: python3 tests/run.py
```

A recorded real scan is in `docs/snapshot.json` (also what the GitHub Pages demo renders), and
`examples/` holds a sample brief + calibration output from live runs.

## Scoring rubric (PoolSentinel's own — not CoinGecko fields)

| Component | Max | Signals |
|---|---|---|
| Authority safety | 15 | mint/freeze authority revoked, honeypot flag |
| Holder concentration | 25 | top-10 %, top-1 %, developer %, holder count |
| Liquidity depth | 15 | reserve (log scale), FDV/reserve, CLMM reserve≈FDV cap |
| Organic activity | 25 | volume/reserve sanity, unique-wallet ratio, anomalous trades |
| Market balance | 10 | buy/sell balance, buyers vs sellers, 24h move sanity |
| Trust footprint | 10 | GT score, public social/website |
| Symbol collision | −5 | same symbol, different mint, same scan |

Verdicts: **PASS ≥ 65**, **WATCH 45–64**, **REJECT < 45** or any hard reject.
Not financial advice — a risk filter, not a buy signal.

## How CoinGecko API is used

CoinGecko data is the product's core; there is no other data source.

| Endpoint | Used for |
|---|---|
| `GET /onchain/pools/megafilter` (Analyst) | discover young Solana pools by age/reserve/volume |
| `GET /onchain/networks/solana/new_pools` | fresh-pool universe context |
| `GET /onchain/networks/solana/tokens/{addr}/info` | mint/freeze authority, developer holding %, GT score, holder distribution, socials |
| `GET /onchain/networks/solana/tokens/{addr}/top_holders` | top-1 concentration |
| `GET /onchain/networks/solana/tokens/{addr}/trades` | wash-trade / unique-wallet analysis |
| `GET /onchain/simple/networks/solana/token_price/{addr}` | ledger re-pricing for calibration |
| `GET /onchain/wallets/{addr}/balances?networks=solana` | wallet guard |

Auth: `x-cg-pro-api-key` header, key only in `.env` (git-ignored), `.env.example` committed.
Retries with backoff on 429/5xx; one bad token never kills a scan.
Attribution: “Data by CoinGecko API” on the dashboard, briefs, alerts and this README.

## How Solana is used

Everything is Solana onchain data: pools, mints, holder distribution, developer wallet, trade-level
wallet activity and wallet balances on the `solana` network, including Solana-specific traps
(pump.fun-style launches, mint/freeze authority, CLMM reserve accounting). The wallet guard works on
any Solana address. PoolSentinel never signs or moves funds — it is a research/monitoring agent.

## Screenshots

![Dashboard](docs/screenshot-dashboard.png)
![Brief](docs/screenshot-brief.png)

## Honest limits

- Holder distribution can lag for minutes-old tokens; missing data is scored cautiously, never assumed safe.
- `is_honeypot` is often `unknown` on Solana, so authority + concentration + sell-side checks carry the weight.
- A PASS means “no trap found in these fields”, not “safe”. The ledger exists to measure exactly how often that holds.
