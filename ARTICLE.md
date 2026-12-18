# Most New Solana Pools Are Traps. I Built an Agent That Shows Its Work.

*Data by CoinGecko API. PoolSentinel was built for the Superteam × CoinGecko "Long Tail" hackathon, AI Agents track.*

Every day, thousands of new Solana pools appear. Most of them are not opportunities. They are traps with a ticker: a developer wallet holding 90% or more of the supply, wash-traded volume designed to look like demand, or "liquidity" that vanishes the moment someone tries to sell.

A careful human could spot many of these — given an hour per pool. Nobody has that hour, and the pools do not wait. So I built **PoolSentinel**, an autonomous agent that does that due diligence on its own and, crucially, shows its work for every verdict.

- Code: https://github.com/hupo3661/poolsentinel
- Demo: https://hupo3661.github.io/poolsentinel/

## What the agent actually does

PoolSentinel runs a deliberately boring, auditable pipeline:

1. **Scout.** It discovers young Solana pools (24 hours old or less, with real reserve and volume) through CoinGecko's Analyst **megafilter**, cross-checked against the **new pools** endpoint.
2. **Enrich.** Each candidate gets **token info** (mint/freeze authority, developer holding, GT score), **top holders**, and **recent trades**. Enrichment is two-phase: pools that are already hard-rejected never trigger the heavy trades payload. That one decision saves API calls on exactly the pools you care about least.
3. **Score.** Every pool gets 0–100 from a published rubric — authority safety (15), holder concentration (25), liquidity depth (15), organic activity (25), market balance (10), trust footprint (10), minus 5 for symbol collision. Every component cites the exact field and number behind it.
4. **Hard-reject.** Some findings override any score: live mint or freeze authority, a honeypot flag, a single wallet at 50% or more of supply, developer at 50% or more, top-10 holders at 90% or more, or a fictional reserve. PASS is 65+, WATCH is 45–64, everything else is REJECT.
5. **Act.** In `--watch` mode it loops on its own and sends a Telegram webhook alert only for *new* PASS/WATCH pools — never repeating itself.
6. **Grade itself.** Every call goes into a paper ledger. `--evaluate` re-prices past calls and reports survival rate and median move by verdict and score band, so the rubric gets calibrated against outcomes instead of vibes.
7. **Guard.** `--wallet <address>` cross-checks a Solana wallet's holdings against the scan and flags risky overlap.

## Why this stack

Three choices mattered more than everything else.

**CoinGecko API as the only data source.** Megafilter for discovery, token info and top holders for concentration, trades for wash analysis, token price for ledger re-pricing, wallet balances for the guard. One API, one key in a git-ignored `.env`, retries with backoff on 429/5xx, and a rule that one bad token never kills a scan. When your product is a risk filter, a single consistent data source beats five clever ones that disagree with each other.

**Python standard library only.** No dependencies to install, nothing between the reader and the logic. For an agent that makes judgement calls about other people's money, auditability is a feature: anyone can read `sentinel.py` top to bottom and check exactly why a pool scored what it scored.

**Explainability over a black box.** A score of 38 means nothing. "REJECT: developer wallet 94.5% of supply, top-10 holders 97.6%, volume/reserve ≈ 50×" means everything. That example is real — it came out of a live scan, and it is the whole design philosophy in one line.

## The traps that surprised me

The obvious traps (dev holds everything) are common, but the interesting ones are structural:

- **Wash loops.** Volume is easy to fake; a crowd is not. PoolSentinel looks at the unique-wallet ratio behind recent trades and the top wallet's share of them. One live example: 53 unique wallets behind 300 trades, with a single wallet responsible for 23% of all trades. That is not a market, that is a performance.
- **One-sided markets.** Buys with almost no sells reads like strength on a chart. In a minutes-old pool it usually means nobody *can* sell, or nobody who matters has tried. The rubric scores it as a trap, not momentum.
- **Symbol impersonation.** Multiple different mints sharing one symbol in the same scan get flagged and penalised. If three tokens in one scan all claim to be the same ticker, at most one of them is telling the truth.
- **CLMM reserve inflation.** Concentrated-liquidity pools can report a reserve roughly equal to their FDV — live scans turned up reported reserves of $1.68B, $1.87B and $236M on brand-new pools with top-10 holders at 100%. PoolSentinel depth-caps those instead of celebrating them.
- **Volume/reserve absurdity.** Daily volume at 50× the reserve is not popularity. It is churn, and it is penalised.

## What the live numbers looked like

On 2026-12-14, against the live CoinGecko API: 16 young pools scored, 39 API calls, about 25 seconds wall time, verdicts **PASS 2 / WATCH 3 / REJECT 11**. The serial version had taken 52.8 seconds for 12 pools; parallel two-phase enrichment more than halved that while scoring more pools.

The uncomfortable headline: **11–12 of 16 young, liquid, high-volume pools were hard-rejected**, mostly because a single wallet held 80% or more of supply. The "high-volume new pool" feed is, by default, a trap feed. Any tool that surfaces it without a concentration check is doing distribution for scammers.

The ledger's first calibration check — minutes after the calls, so a small sample, not a track record — re-priced 76 calls. In the REJECT 20–39 band, 5 of 35 were already down 90% or more. In the PASS/WATCH bands, none were dead yet. I am not claiming predictive power from minutes of data. I am claiming the ledger exists so the number keeps being measured honestly, which is more than most screeners can say. Thirteen unit tests cover the rubric, hard rejects, wash monotonicity and missing-data safety.

## Honest limits

- Holder distribution lags for minutes-old tokens. Missing data is scored cautiously, never assumed safe.
- `is_honeypot` is often `unknown` on Solana, so authority, concentration and sell-side checks carry the weight.
- A PASS means "no trap found in these fields," not "safe." PoolSentinel never signs transactions or moves funds, and none of this is financial advice.

## What I would tell the next builder

1. **Hard-reject before you score.** The cheapest, most decisive checks (authority, concentration) should run first and short-circuit everything expensive. It saves API budget and it saves users.
2. **Design for `unknown`.** Onchain data for new tokens is full of missing and lagging fields. Decide explicitly what each absence means, and never let it default to "safe."
3. **Publish your rubric.** If users cannot see why your agent said no, they will not trust it when it says yes.
4. **Keep a ledger from day one.** Your first calibration numbers will be small and embarrassing. That is the point — an agent that grades its own homework improves; one that only alerts, doesn't.
5. **Attribute your data.** "Data by CoinGecko API" is on the dashboard, the briefs, the alerts and the README. It is honest, and it tells the next builder exactly where to start.

PoolSentinel's job is not to find the next 100×. It is to make sure the pool you are looking at is not the next zero — and to show you the receipts either way.

*Code: https://github.com/hupo3661/poolsentinel · Demo: https://hupo3661.github.io/poolsentinel/ · Data by CoinGecko API.*
