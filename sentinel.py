#!/usr/bin/env python3
"""PoolSentinel — autonomous Solana new-pool risk agent.

Scans young Solana pools with the CoinGecko API (megafilter + new pools),
enriches each candidate with token info / top holders / recent trades,
scores it with a fully explainable rubric, keeps a paper ledger of its own
calls, and later re-checks those calls so its score bands can be calibrated
against what actually happened. Every number in every brief is traceable to
a CoinGecko API field; scores and verdicts are PoolSentinel's own.

Python 3.10+ standard library only. Data by CoinGecko API.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"
SOL_MINT = "So11111111111111111111111111111111111111112"
STABLES = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / ".sentinel"
LEDGER = STATE_DIR / "ledger.json"
LATEST = STATE_DIR / "latest_scan.json"


# --------------------------------------------------------------------------- #
# CoinGecko client (stdlib, proxy-aware, retry with backoff)
# --------------------------------------------------------------------------- #
class CoinGecko:
    def __init__(self, api_key: str, timeout: float = 30.0):
        self.key = api_key
        self.timeout = timeout
        self.calls = 0
        self.latencies: list[float] = []
        proxies = urllib.request.getproxies()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies) if proxies else urllib.request.ProxyHandler({})
        )

    def get(self, path: str, params: dict | None = None) -> dict:
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        last_err: Exception | None = None
        for attempt in range(4):
            req = urllib.request.Request(
                url,
                headers={"x-cg-pro-api-key": self.key, "accept": "application/json",
                         "user-agent": "PoolSentinel/1.0 (Long Tail hackathon)"},
            )
            t0 = time.time()
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    body = resp.read()
                self.calls += 1
                self.latencies.append(time.time() - t0)
                return json.loads(body)
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (401, 403):
                    raise SystemExit(
                        f"CoinGecko API rejected the key (HTTP {e.code}). "
                        "Check COINGECKO_API_KEY in .env — see README."
                    ) from e
                if e.code == 429 or e.code >= 500:
                    time.sleep(min(2 ** attempt * 1.5, 12))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = e
                time.sleep(min(2 ** attempt * 1.5, 12))
        raise RuntimeError(f"CoinGecko request failed after retries: {path} ({last_err})")

    # -- endpoints used (all CoinGecko API) -------------------------------- #
    def young_pools(self, max_age_h: int = 24, min_reserve: int = 5000,
                    min_volume: int = 5000, page: int = 1) -> list[dict]:
        """Analyst megafilter: young Solana pools with real liquidity+volume."""
        d = self.get("/onchain/pools/megafilter", {
            "networks": NETWORK, "pool_created_hour_max": max_age_h,
            "reserve_in_usd_min": min_reserve, "h24_volume_usd_min": min_volume,
            "sort": "h24_volume_usd_desc", "page": page,
            "include": "base_token,quote_token,dex",
        })
        return d.get("data", [])

    def new_pools(self, page: int = 1) -> list[dict]:
        d = self.get(f"/onchain/networks/{NETWORK}/new_pools", {"page": page})
        return d.get("data", [])

    def token_info(self, address: str) -> dict:
        d = self.get(f"/onchain/networks/{NETWORK}/tokens/{address}/info")
        return d.get("data", {}).get("attributes", {})

    def top_holders(self, address: str) -> list[dict]:
        d = self.get(f"/onchain/networks/{NETWORK}/tokens/{address}/top_holders")
        return d.get("data", {}).get("attributes", {}).get("holders", [])

    def token_trades(self, address: str) -> list[dict]:
        d = self.get(f"/onchain/networks/{NETWORK}/tokens/{address}/trades")
        return [t.get("attributes", {}) for t in d.get("data", [])]

    def token_price(self, address: str) -> dict:
        d = self.get(f"/onchain/simple/networks/{NETWORK}/token_price/{address}")
        return d.get("data", {}).get("attributes", {}).get("token_prices", {})

    def wallet_balances(self, wallet: str) -> list[dict]:
        d = self.get(f"/onchain/wallets/{wallet}/balances", {"networks": NETWORK})
        data = d.get("data", {})
        if isinstance(data, dict):
            return data.get("attributes", {}).get("balances", [])
        return data


def load_key() -> str:
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if not key:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith("COINGECKO_API_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise SystemExit("No COINGECKO_API_KEY found. Copy .env.example to .env and add your key.")
    return key


# --------------------------------------------------------------------------- #
# Scoring — explainable, every component cites the field behind it
# --------------------------------------------------------------------------- #
def fnum(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


@dataclass
class Assessment:
    pool: dict
    token: str
    symbol: str
    score: float = 0.0
    verdict: str = "REJECT"
    hard_rejects: list[str] = field(default_factory=list)
    components: dict[str, dict] = field(default_factory=dict)
    facts: dict = field(default_factory=dict)

    def add(self, name: str, points: float, maximum: float, reason: str):
        self.components[name] = {"points": round(points, 1), "max": maximum, "reason": reason}
        self.score += points

    def to_dict(self) -> dict:
        a = self.pool.get("attributes", {})
        return {
            "symbol": self.symbol, "token": self.token,
            "pool": a.get("address"), "pool_name": a.get("name"),
            "dex": (self.pool.get("relationships", {}).get("dex", {})
                    .get("data", {}) or {}).get("id"),
            "created_at": a.get("pool_created_at"),
            "score": round(self.score, 1), "verdict": self.verdict,
            "hard_rejects": self.hard_rejects, "components": self.components,
            "facts": self.facts,
        }


def wash_stats(trades: list[dict]) -> dict:
    """Unique-actor and repeat-wallet analysis over recent trades."""
    if not trades:
        return {"trades": 0, "unique_wallets": 0, "unique_ratio": 0.0,
                "top_wallet_share": 0.0, "anomalous": 0, "median_usd": 0.0}
    wallets = [t.get("tx_from_address") for t in trades if t.get("tx_from_address")]
    counts: dict[str, int] = {}
    for w in wallets:
        counts[w] = counts.get(w, 0) + 1
    vols = [fnum(t.get("volume_in_usd")) for t in trades]
    return {
        "trades": len(trades),
        "unique_wallets": len(counts),
        "unique_ratio": round(len(counts) / max(len(wallets), 1), 3),
        "top_wallet_share": round(max(counts.values()) / max(len(wallets), 1), 3) if counts else 0.0,
        "anomalous": sum(1 for t in trades if t.get("is_anomalous")),
        "median_usd": round(statistics.median(vols), 2) if vols else 0.0,
    }


def assess(pool: dict, info: dict, holders: list[dict], trades: list[dict],
           now: datetime | None = None) -> Assessment:
    now = now or datetime.now(timezone.utc)
    a = pool.get("attributes", {})
    rel = pool.get("relationships", {})
    token = (rel.get("base_token", {}).get("data", {}) or {}).get("id", "")
    token = token.split("_", 1)[1] if "_" in token else token
    symbol = info.get("symbol") or (a.get("name", "?").split("/")[0].strip())
    out = Assessment(pool=pool, token=token, symbol=symbol)

    reserve = fnum(a.get("reserve_in_usd"))
    vol24 = fnum((a.get("volume_usd") or {}).get("h24"))
    fdv = fnum(a.get("fdv_usd"))
    price = fnum(a.get("base_token_price_usd"))
    created = a.get("pool_created_at")
    age_h = None
    if created:
        try:
            age_h = (now - datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() / 3600
        except ValueError:
            pass
    tx = (a.get("transactions") or {}).get("h24") or {}
    buys, sells = int(tx.get("buys") or 0), int(tx.get("sells") or 0)
    buyers, sellers = int(tx.get("buyers") or 0), int(tx.get("sellers") or 0)
    chg = a.get("price_change_percentage") or {}
    wash = wash_stats(trades)

    dist = (info.get("holders") or {}).get("distribution_percentage") or {}
    top10 = fnum(dist.get("top_10"), -1)
    top1 = fnum(holders[0].get("percentage"), -1) if holders else -1
    dev_pct = fnum(info.get("developer_holding_percentage"), -1)
    holder_count = int((info.get("holders") or {}).get("count") or 0)
    gt = fnum(info.get("gt_score"), -1)
    mint_auth = str(info.get("mint_authority") or "").lower()
    freeze_auth = str(info.get("freeze_authority") or "").lower()
    honeypot = str(info.get("is_honeypot") or "").lower()

    out.facts = {
        "reserve_usd": round(reserve, 2), "volume_h24_usd": round(vol24, 2),
        "fdv_usd": round(fdv, 2), "price_usd": price,
        "age_hours": round(age_h, 2) if age_h is not None else None,
        "buys_h24": buys, "sells_h24": sells, "buyers_h24": buyers, "sellers_h24": sellers,
        "price_change_h1_pct": fnum(chg.get("h1")), "price_change_h24_pct": fnum(chg.get("h24")),
        "top1_holder_pct": top1, "top10_holder_pct": top10,
        "developer_holding_pct": dev_pct, "holder_count": holder_count,
        "gt_score": round(gt, 1) if gt >= 0 else None,
        "mint_authority": mint_auth or None, "freeze_authority": freeze_auth or None,
        "is_honeypot": honeypot or None, "wash": wash,
        "twitter_handle": info.get("twitter_handle"),
        "websites": info.get("websites") or [],
        "coingecko_coin_id": info.get("coingecko_coin_id"),
    }

    # ---- hard rejects (score capped, verdict REJECT regardless) ---------- #
    if mint_auth == "yes":
        out.hard_rejects.append("mint authority still live — supply can be inflated")
    if freeze_auth == "yes":
        out.hard_rejects.append("freeze authority still live — holders can be frozen out")
    if honeypot == "yes":
        out.hard_rejects.append("flagged as honeypot in token info")
    if top1 >= 50:
        out.hard_rejects.append(f"single wallet holds {top1:.1f}% of supply")
    if dev_pct >= 50:
        out.hard_rejects.append(f"developer wallet holds {dev_pct:.1f}% of supply")
    if top10 >= 90:
        out.hard_rejects.append(f"top 10 wallets hold {top10:.1f}% of supply")
    if 0 < reserve < 2000:
        out.hard_rejects.append(f"reserve only ${reserve:,.0f} — exit liquidity is fictional")

    # ---- 1. authority & honeypot safety (15) ------------------------------ #
    pts = 15.0
    notes = []
    if mint_auth == "yes":
        pts -= 8; notes.append("mint authority live (-8)")
    elif mint_auth == "no":
        notes.append("mint authority revoked")
    else:
        pts -= 3; notes.append("mint authority unknown (-3)")
    if freeze_auth == "yes":
        pts -= 5; notes.append("freeze authority live (-5)")
    elif freeze_auth == "no":
        notes.append("freeze authority revoked")
    else:
        pts -= 2; notes.append("freeze authority unknown (-2)")
    if honeypot == "yes":
        pts -= 2; notes.append("honeypot flag (-2)")
    out.add("authority_safety", max(pts, 0), 15, "; ".join(notes))

    # ---- 2. holder concentration (25) ------------------------------------- #
    if top10 < 0:
        out.add("holder_concentration", 5, 25, "holder distribution unavailable — scored cautiously")
    else:
        # top10 30% -> full marks, 90% -> zero (linear)
        pts = 25 * max(0.0, min(1.0, (90 - top10) / 60))
        if dev_pct >= 20:
            pts = max(0.0, pts - 5)
        out.add("holder_concentration", pts, 25,
                f"top10 {top10:.1f}%, top1 {top1:.1f}%, developer {dev_pct:.1f}%, {holder_count} holders")

    # ---- 3. liquidity depth vs FDV (15) ----------------------------------- #
    liq_pts = 15 * max(0.0, min(1.0, (math.log10(max(reserve, 1)) - 3) / 3))  # $1k->0, $1M->15
    fdv_note = ""
    if fdv > 0 and reserve >= 0.9 * fdv and reserve > 1_000_000:
        # concentrated-liquidity pools can report reserve ~= FDV; depth is overstated
        liq_pts = min(liq_pts, 6.0)
        fdv_note = "; reserve ~= FDV (CLMM accounting) — depth capped"
        out.facts.setdefault("warnings", []).append(
            "reserve is ~equal to FDV; concentrated-liquidity accounting overstates exit depth")
    if 0 < fdv < reserve:
        out.facts.setdefault("warnings", []).append(
            "FDV is below pool reserve — supply/price data for this mint is inconsistent")
    if fdv > 0 and reserve > 0 and fdv / reserve > 50:
        liq_pts = max(0.0, liq_pts - 5)
        fdv_note = f"; FDV/reserve {fdv / reserve:.0f}x (-5)"
    out.add("liquidity_depth", liq_pts, 15, f"reserve ${reserve:,.0f}, FDV ${fdv:,.0f}{fdv_note}")

    # ---- 4. organic activity / wash resistance (25) ----------------------- #
    ratio = vol24 / reserve if reserve > 0 else 0
    if ratio <= 0:
        act = 0.0
    elif ratio < 0.2:
        act = 8.0
    elif ratio <= 5:
        act = 15.0
    elif ratio <= 20:
        act = 10.0
    elif ratio <= 50:
        act = 5.0
    else:
        act = 2.0
    notes = [f"24h volume/reserve {ratio:.1f}x"]
    if wash["trades"]:
        # unique-wallet ratio: 0.5+ healthy, <0.1 bot loop
        act += 10 * max(0.0, min(1.0, wash["unique_ratio"] / 0.5))
        notes.append(f"{wash['unique_wallets']} unique wallets / {wash['trades']} recent trades "
                     f"(ratio {wash['unique_ratio']:.2f}), top wallet {wash['top_wallet_share'] * 100:.0f}% of trades")
        if wash["anomalous"]:
            act = max(0.0, act - min(5, wash["anomalous"]))
            notes.append(f"{wash['anomalous']} anomalous trades flagged")
    else:
        notes.append("no recent-trade sample returned")
    out.add("organic_activity", min(act, 25), 25, "; ".join(notes))

    # ---- 5. two-sided market & price sanity (10) -------------------------- #
    total_tx = buys + sells
    if total_tx == 0:
        out.add("market_balance", 0, 10, "no 24h transactions")
    else:
        sell_share = sells / total_tx
        # a market nobody can sell into (sell_share ~0) is a trap, not strength
        bal = 10 * (1 - abs(sell_share - 0.45) / 0.55)
        chg24 = abs(fnum(chg.get("h24")))
        if chg24 > 500:
            bal = max(0.0, bal - 3)
        out.add("market_balance", max(bal, 0), 10,
                f"buys {buys} / sells {sells} (sell share {sell_share:.0%}), "
                f"buyers {buyers} / sellers {sellers}, 24h price change {fnum(chg.get('h24')):.0f}%")

    # ---- 6. GT score & public footprint (10) ------------------------------ #
    pts = 0.0
    notes = []
    if gt >= 0:
        pts += 7 * min(gt, 100) / 100
        notes.append(f"GT score {gt:.0f}/100")
    if info.get("twitter_handle") or info.get("websites") or info.get("telegram_handle"):
        pts += 3
        notes.append("public social/website present")
    else:
        notes.append("no social/website in token info")
    out.add("trust_footprint", min(pts, 10), 10, "; ".join(notes))

    out.score = round(min(out.score, 100.0), 1)
    if out.hard_rejects:
        out.verdict = "REJECT"
    elif out.score >= 65:
        out.verdict = "PASS"
    elif out.score >= 45:
        out.verdict = "WATCH"
    else:
        out.verdict = "REJECT"
    return out


# --------------------------------------------------------------------------- #
# Paper ledger — the agent grades its own homework
# --------------------------------------------------------------------------- #
def load_ledger() -> list[dict]:
    if LEDGER.exists():
        try:
            return json.loads(LEDGER.read_text())
        except json.JSONDecodeError:
            return []
    return []


def save_ledger(rows: list[dict]):
    STATE_DIR.mkdir(exist_ok=True)
    LEDGER.write_text(json.dumps(rows, indent=2))


def record_calls(assessments: list[Assessment], scan_id: str) -> int:
    rows = load_ledger()
    seen = {(r["token"], r["scan_id"]) for r in rows}
    added = 0
    for a in assessments:
        if (a.token, scan_id) in seen or not a.token:
            continue
        rows.append({
            "scan_id": scan_id, "token": a.token, "symbol": a.symbol,
            "pool": a.pool.get("attributes", {}).get("address"),
            "verdict": a.verdict, "score": a.score,
            "price_usd": a.facts["price_usd"], "reserve_usd": a.facts["reserve_usd"],
            "hard_rejects": a.hard_rejects, "outcome": None,
        })
        added += 1
    save_ledger(rows)
    return added


def evaluate_ledger(client: CoinGecko) -> dict:
    """Re-price every open call; report survival by verdict/score band."""
    rows = load_ledger()
    now = datetime.now(timezone.utc).isoformat()
    for r in rows:
        if r.get("outcome") or not r.get("price_usd"):
            continue
        try:
            prices = client.token_price(r["token"])
            cur = fnum(prices.get(r["token"]))
        except Exception:
            cur = 0.0
        if cur > 0:
            change = (cur / r["price_usd"] - 1) * 100
            r["outcome"] = {"checked_at": now, "price_usd": cur,
                            "change_pct": round(change, 1),
                            "survived": change > -90}
    save_ledger(rows)
    bands: dict[str, dict] = {}
    for r in rows:
        if not r.get("outcome"):
            continue
        band = f"{r['verdict']} {int(r['score'] // 20) * 20}-{int(r['score'] // 20) * 20 + 19}"
        b = bands.setdefault(band, {"n": 0, "survived": 0, "median_change_pct": []})
        b["n"] += 1
        b["survived"] += int(r["outcome"]["survived"])
        b["median_change_pct"].append(r["outcome"]["change_pct"])
    for b in bands.values():
        b["median_change_pct"] = round(statistics.median(b["median_change_pct"]), 1)
        b["survival_rate"] = round(b["survived"] / b["n"], 2)
    return {"calls_total": len(rows),
            "calls_evaluated": sum(1 for r in rows if r.get("outcome")),
            "by_band": bands}


# --------------------------------------------------------------------------- #
# Scan pipeline
# --------------------------------------------------------------------------- #
def base_token(pool: dict) -> str:
    tid = (pool.get("relationships", {}).get("base_token", {}).get("data", {}) or {}).get("id", "")
    return tid.split("_", 1)[1] if "_" in tid else tid


def scan(client: CoinGecko, limit: int = 12, max_age_h: int = 24,
         min_reserve: int = 5000, min_volume: int = 5000) -> dict:
    t0 = time.time()
    pools = client.young_pools(max_age_h, min_reserve, min_volume)
    fresh = client.new_pools()
    # keep the genuinely-new count as context; enrich the liquid young set
    candidates, seen_tokens = [], set()
    for p in pools:
        tok = base_token(p)
        if not tok or tok in seen_tokens or tok in STABLES or tok == SOL_MINT:
            continue
        seen_tokens.add(tok)
        candidates.append(p)
        if len(candidates) >= limit:
            break

    def enrich(p):
        tok = base_token(p)
        info = client.token_info(tok)
        holders = client.top_holders(tok)
        # two-phase: skip the heavy trades payload when already hard-rejected
        dist = (info.get("holders") or {}).get("distribution_percentage") or {}
        doomed = (fnum(dist.get("top_10")) >= 90
                  or fnum(info.get("developer_holding_percentage")) >= 50
                  or str(info.get("mint_authority")).lower() == "yes")
        trades = [] if doomed else client.token_trades(tok)
        return assess(p, info, holders, trades)

    from concurrent.futures import ThreadPoolExecutor
    assessments, errors = [], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futures = {ex.submit(enrich, p): p for p in candidates}
        for fut, p in futures.items():
            try:
                assessments.append(fut.result())
            except Exception as e:  # one bad token must not kill the run
                errors.append({"token": base_token(p), "error": str(e)[:160]})
    # look-alike / impersonation signal: same symbol, different mints, same scan
    by_symbol: dict[str, list[Assessment]] = {}
    for a in assessments:
        by_symbol.setdefault(a.symbol.upper(), []).append(a)
    for symbol, group in by_symbol.items():
        if len({a.token for a in group}) > 1:
            for a in group:
                a.facts.setdefault("warnings", []).append(
                    f"{len(group)} different mints share symbol {symbol} in this scan — check the mint, not the name")
                a.add("symbol_collision", -5, 0, "same symbol as another mint in this scan (-5)")
                a.score = round(max(a.score, 0.0), 1)
                if not a.hard_rejects:
                    a.verdict = "PASS" if a.score >= 65 else "WATCH" if a.score >= 45 else "REJECT"
    assessments.sort(key=lambda a: a.score, reverse=True)

    scan_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    result = {
        "scan_id": scan_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "attribution": "Data by CoinGecko API",
        "note": "Scores and verdicts are PoolSentinel's own, computed from the fields shown. Not financial advice.",
        "universe": {"young_pools_megafilter": len(pools), "new_pools_page1": len(fresh),
                     "enriched": len(assessments), "errors": errors},
        "filters": {"max_age_hours": max_age_h, "min_reserve_usd": min_reserve,
                    "min_volume_h24_usd": min_volume, "network": NETWORK},
        "api": {"calls": client.calls,
                "median_latency_s": round(statistics.median(client.latencies), 2) if client.latencies else None,
                "wall_time_s": round(time.time() - t0, 1)},
        "verdicts": {v: sum(1 for a in assessments if a.verdict == v)
                     for v in ("PASS", "WATCH", "REJECT")},
        "assessments": [a.to_dict() for a in assessments],
    }
    STATE_DIR.mkdir(exist_ok=True)
    LATEST.write_text(json.dumps(result, indent=2))
    result["_recorded"] = record_calls(assessments, scan_id)
    return result


def brief_markdown(result: dict) -> str:
    lines = [f"# PoolSentinel brief — {result['generated_at'][:16]} UTC",
             f"Data by CoinGecko API · {result['universe']['enriched']} young Solana pools scored · "
             f"PASS {result['verdicts']['PASS']} / WATCH {result['verdicts']['WATCH']} / "
             f"REJECT {result['verdicts']['REJECT']}",
             "_Scores are PoolSentinel's own. Not financial advice._", ""]
    for a in result["assessments"]:
        f = a["facts"]
        lines.append(f"## {a['symbol']} — {a['verdict']} {a['score']}/100")
        lines.append(f"Pool `{a['pool']}` · reserve ${f['reserve_usd']:,.0f} · "
                     f"24h vol ${f['volume_h24_usd']:,.0f} · age {f['age_hours']}h · "
                     f"top10 {f['top10_holder_pct']}% · developer {f['developer_holding_pct']}%")
        for r in a["hard_rejects"]:
            lines.append(f"- ⛔ {r}")
        for name, c in a["components"].items():
            lines.append(f"- {name}: {c['points']}/{c['max']} — {c['reason']}")
        lines.append("")
    return "\n".join(lines)


def wallet_guard(client: CoinGecko, wallet: str, result: dict) -> list[dict]:
    """Flag wallet holdings that the latest scan judged risky (or enrich live)."""
    flagged = {a["token"]: a for a in result["assessments"]}
    out = []
    for row in client.wallet_balances(wallet):
        attrs = row.get("attributes", row) if isinstance(row, dict) else {}
        addr = attrs.get("address")
        if addr in flagged:
            a = flagged[addr]
            out.append({"token": addr, "symbol": a["symbol"], "verdict": a["verdict"],
                        "score": a["score"], "hard_rejects": a["hard_rejects"],
                        "value_usd": attrs.get("value_usd")})
    return out


def notify_telegram(text: str):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:3900]}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status == 200


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PoolSentinel — Solana new-pool risk agent (Data by CoinGecko API)")
    ap.add_argument("--limit", type=int, default=12, help="pools to enrich per scan")
    ap.add_argument("--max-age-hours", type=int, default=24)
    ap.add_argument("--min-reserve", type=int, default=5000)
    ap.add_argument("--min-volume", type=int, default=5000)
    ap.add_argument("--watch", type=int, metavar="SECONDS", help="loop forever, alerting only on new PASS/WATCH")
    ap.add_argument("--evaluate", action="store_true", help="re-price ledger calls and print calibration")
    ap.add_argument("--wallet", help="Solana wallet to guard against risky holdings")
    ap.add_argument("--brief", action="store_true", help="print markdown brief instead of summary")
    ap.add_argument("--json", action="store_true", help="print full scan JSON")
    args = ap.parse_args(argv)

    client = CoinGecko(load_key())

    if args.evaluate:
        print(json.dumps(evaluate_ledger(client), indent=2))
        return 0

    alerted: set[str] = set()
    while True:
        result = scan(client, args.limit, args.max_age_hours, args.min_reserve, args.min_volume)
        if args.json:
            print(json.dumps({k: v for k, v in result.items() if not k.startswith("_")}, indent=2))
        elif args.brief:
            print(brief_markdown(result))
        else:
            print(f"[{result['scan_id']}] scored {result['universe']['enriched']} pools "
                  f"({result['api']['calls']} API calls, {result['api']['wall_time_s']}s) — "
                  f"PASS {result['verdicts']['PASS']} WATCH {result['verdicts']['WATCH']} "
                  f"REJECT {result['verdicts']['REJECT']}")
            for a in result["assessments"]:
                flag = " ⛔ " + "; ".join(a["hard_rejects"]) if a["hard_rejects"] else ""
                print(f"  {a['verdict']:6} {a['score']:5.1f}  {a['symbol']:12} "
                      f"reserve ${a['facts']['reserve_usd']:>10,.0f}  top10 {a['facts']['top10_holder_pct']}%{flag}")
        if args.wallet:
            hits = wallet_guard(client, args.wallet, result)
            print(f"Wallet guard: {len(hits)} holding(s) overlap this scan")
            for h in hits:
                print(f"  {h['symbol']} {h['verdict']} {h['score']} value ${h['value_usd']}")
        # autonomous alerting: only new PASS/WATCH, never repeat within a run
        for a in result["assessments"]:
            if a["verdict"] in ("PASS", "WATCH") and a["token"] not in alerted:
                alerted.add(a["token"])
                msg = (f"PoolSentinel {a['verdict']} {a['score']}/100 {a['symbol']} "
                       f"reserve ${a['facts']['reserve_usd']:,.0f} top10 {a['facts']['top10_holder_pct']}% "
                       f"pool {a['pool']} (Data by CoinGecko API)")
                if notify_telegram(msg):
                    print(f"  alert sent: {a['symbol']}")
        if not args.watch:
            return 0
        time.sleep(args.watch)


if __name__ == "__main__":
    sys.exit(main())
