import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sentinel import assess, wash_stats  # noqa: E402

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def pool(reserve=200_000, vol=300_000, fdv=2_000_000, buys=400, sells=320):
    return {
        "attributes": {
            "address": "PoolAddr111", "name": "TOK / SOL",
            "pool_created_at": "2026-12-14T06:00:00Z",
            "reserve_in_usd": str(reserve), "fdv_usd": str(fdv),
            "base_token_price_usd": "0.01",
            "volume_usd": {"h24": str(vol)},
            "transactions": {"h24": {"buys": buys, "sells": sells, "buyers": 300, "sellers": 240}},
            "price_change_percentage": {"h1": "2", "h24": "40"},
        },
        "relationships": {"base_token": {"data": {"id": "solana_TokenAddr111"}},
                          "dex": {"data": {"id": "raydium"}}},
    }


def info(top10="35", dev="2", gt=70, mint="no", freeze="no", honeypot="no"):
    return {"symbol": "TOK", "gt_score": gt, "mint_authority": mint,
            "freeze_authority": freeze, "is_honeypot": honeypot,
            "developer_holding_percentage": dev, "twitter_handle": "tok",
            "websites": ["https://example.com"],
            "holders": {"count": 900, "distribution_percentage": {"top_10": top10}}}


def trades(n=100, unique=60):
    return [{"tx_from_address": f"w{i % unique}", "volume_in_usd": "50",
             "is_anomalous": False} for i in range(n)]


def test_clean_pool_passes():
    a = assess(pool(), info(), [{"percentage": "6"}], trades(), now=NOW)
    assert a.verdict == "PASS" and a.score >= 65 and not a.hard_rejects


def test_developer_majority_hard_reject():
    a = assess(pool(), info(top10="97.6", dev="94.5"), [{"percentage": "94.5"}], trades(), now=NOW)
    assert a.verdict == "REJECT"
    assert any("developer" in r for r in a.hard_rejects)
    assert any("single wallet" in r for r in a.hard_rejects)


def test_live_mint_authority_hard_reject():
    a = assess(pool(), info(mint="yes"), [{"percentage": "6"}], trades(), now=NOW)
    assert a.verdict == "REJECT" and any("mint" in r for r in a.hard_rejects)


def test_freeze_and_honeypot_hard_reject():
    a = assess(pool(), info(freeze="yes", honeypot="yes"), [{"percentage": "6"}], trades(), now=NOW)
    assert a.verdict == "REJECT" and len(a.hard_rejects) == 2


def test_thin_reserve_hard_reject():
    a = assess(pool(reserve=900, vol=900), info(), [{"percentage": "6"}], trades(), now=NOW)
    assert any("reserve" in r for r in a.hard_rejects)


def test_wash_loop_scores_below_organic():
    organic = assess(pool(), info(), [{"percentage": "6"}], trades(100, 60), now=NOW)
    wash = assess(pool(), info(), [{"percentage": "6"}], trades(100, 3), now=NOW)
    assert wash.score < organic.score - 5


def test_volume_reserve_extreme_penalised():
    sane = assess(pool(vol=300_000), info(), [{"percentage": "6"}], trades(), now=NOW)
    absurd = assess(pool(vol=40_000_000), info(), [{"percentage": "6"}], trades(), now=NOW)
    assert absurd.components["organic_activity"]["points"] < sane.components["organic_activity"]["points"]


def test_no_sells_is_a_trap_not_strength():
    two_sided = assess(pool(buys=400, sells=320), info(), [{"percentage": "6"}], trades(), now=NOW)
    one_sided = assess(pool(buys=720, sells=0), info(), [{"percentage": "6"}], trades(), now=NOW)
    assert one_sided.components["market_balance"]["points"] < two_sided.components["market_balance"]["points"]


def test_concentration_monotonic():
    scores = [assess(pool(), info(top10=str(t)), [{"percentage": "6"}], trades(), now=NOW).score
              for t in (25, 45, 65, 85)]
    assert scores == sorted(scores, reverse=True)


def test_missing_holder_data_scored_cautiously_not_crash():
    a = assess(pool(), {"symbol": "X"}, [], [], now=NOW)
    assert 0 <= a.score <= 100 and a.verdict in ("PASS", "WATCH", "REJECT")


def test_components_sum_to_score_and_cap_100():
    a = assess(pool(), info(), [{"percentage": "6"}], trades(), now=NOW)
    assert abs(sum(c["points"] for c in a.components.values()) - a.score) < 0.6
    assert a.score <= 100


def test_wash_stats():
    s = wash_stats(trades(100, 4))
    assert s["unique_wallets"] == 4 and s["unique_ratio"] == 0.04
    assert wash_stats([])["trades"] == 0


def test_facts_carry_source_numbers():
    a = assess(pool(), info(), [{"percentage": "6"}], trades(), now=NOW)
    d = a.to_dict()
    assert d["facts"]["reserve_usd"] == 200_000
    assert d["facts"]["top10_holder_pct"] == 35
    assert d["token"] == "TokenAddr111" and d["dex"] == "raydium"
