"""Tests for CGS LP pool screening, LST depeg checks, and leverage limits."""

from unittest.mock import MagicMock, patch

from src.risk.curator_risk import CuratorRiskGate
from src.scouts.live_yield_scout import LiveYieldScout


def test_fetch_dex_lp_pools_filters_and_ranks_by_vol_tvl(tmp_path):
    mock_pools = {
        "data": [
            {
                "pool": "p1",
                "chain": "Ethereum",
                "project": "uniswap-v3",
                "symbol": "ETH-USDT",
                "tvlUsd": 41_000_000.0,
                "volumeUsd1d": 48_000_000.0,
                "apyBase": 18.5,
                "apyReward": 0.0,
            },
            {
                "pool": "p2",
                "chain": "Arbitrum",
                "project": "uniswap-v3",
                "symbol": "ETH-USDC",
                "tvlUsd": 14_000_000.0,
                "volumeUsd1d": 42_000_000.0,
                "apyBase": 25.0,
                "apyReward": 0.0,
            },
            {
                "pool": "p_low_tvl",
                "chain": "Avalanche",
                "project": "uniswap-v3",
                "symbol": "XAU-USDT",
                "tvlUsd": 160_000.0,
                "volumeUsd1d": 500_000.0,
                "apyBase": 80.0,
                "apyReward": 50.0,
            },
            {
                "pool": "p_aero_btc",
                "chain": "Base",
                "project": "aerodrome-slipstream",
                "symbol": "WETH-bBTC",
                "tvlUsd": 5_000_000.0,
                "volumeUsd1d": 4_000_000.0,
                "apyBase": 30.0,
                "apyReward": 10.0,
            },
            {
                "pool": "p_unlisted",
                "chain": "Ethereum",
                "project": "random-new-dex",
                "symbol": "ETH-USDC",
                "tvlUsd": 10_000_000.0,
                "volumeUsd1d": 20_000_000.0,
                "apyBase": 90.0,
                "apyReward": 0.0,
            },
        ]
    }
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = mock_pools

    scout = LiveYieldScout(cache_ttl=0, cache_dir=tmp_path)
    with patch("src.scouts.live_yield_scout.requests.get", return_value=mock_resp):
        result = scout.fetch_dex_lp_pools(force_refresh=True)

    assert [r["pool_id"] for r in result] == ["p2", "p1"]
    assert result[0]["vol_tvl_ratio"] == 3.0
    assert result[1]["vol_tvl_ratio"] == round(48_000_000.0 / 41_000_000.0, 4)


def test_audit_lst_depeg_risk_flags_unbacked_and_depeg():
    gate = CuratorRiskGate()

    ok = gate.audit_lst_depeg_risk("stETH", dex_price_usd=2995.0, fair_peg_price_usd=3000.0)
    assert ok["is_safe"] is True
    assert ok["verdict"] == "APPROVED"

    depeg = gate.audit_lst_depeg_risk("sAVAX", dex_price_usd=24.0, fair_peg_price_usd=25.0)
    assert depeg["is_safe"] is False
    assert depeg["depeg_pct"] == 4.0
    assert any("LST_DEPEG_WARNING" in f for f in depeg["flags"])

    unbacked = gate.audit_lst_depeg_risk(
        "fakeLST", dex_price_usd=100.0, fair_peg_price_usd=100.0, has_verified_backing=False
    )
    assert unbacked["is_safe"] is False
    assert any("LST_UNBACKED" in f for f in unbacked["flags"])


def test_audit_cgs_leverage_enforces_30_pct_cap():
    gate = CuratorRiskGate()

    safe = gate.audit_cgs_leverage(collateral_usd=1000.0, borrowed_usd=300.0)
    assert safe["is_within_limit"] is True
    assert safe["borrow_ratio_pct"] == 30.0
    assert safe["max_allowed_borrow_usd"] == 300.0

    over = gate.audit_cgs_leverage(collateral_usd=1000.0, borrowed_usd=350.0)
    assert over["is_within_limit"] is False
    assert over["verdict"] == "REJECTED_OR_BLOCKED"
