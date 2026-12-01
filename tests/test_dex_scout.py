"""
Unit tests for DexBubbleScout (DexScreener + Bubblemaps Pro + Blockscout v2 fallback).
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scouts.dex_scout import DexBubbleScout


def test_search_pairs_normalization_and_dust_filter(tmp_path):
    scout = DexBubbleScout(cache_dir=tmp_path)

    mock_payload = {
        "pairs": [
            {
                "chainId": "ethereum",
                "dexId": "uniswap",
                "url": "https://dexscreener.com/ethereum/0xpair1",
                "pairAddress": "0xpair1",
                "baseToken": {"address": "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9", "name": "Aave", "symbol": "AAVE"},
                "quoteToken": {"symbol": "WETH"},
                "priceUsd": "100.5",
                "liquidity": {"usd": 2500000.0},
                "volume": {"h24": 1250000.0},
                "txns": {"h24": {"buys": 300, "sells": 150}},
                "priceChange": {"h24": 4.2},
                "fdv": 1600000000.0,
                "marketCap": 1500000000.0,
            },
            {
                "chainId": "ethereum",
                "dexId": "uniswap",
                "pairAddress": "0xdust",
                "baseToken": {"address": "0xdust", "name": "Dust Pool", "symbol": "AAVE"},
                "quoteToken": {"symbol": "USDC"},
                "priceUsd": "100.0",
                "liquidity": {"usd": 120.0},
                "volume": {"h24": 10.0},
            },
            {
                "chainId": "solana",
                "dexId": "raydium",
                "pairAddress": "0xspoof",
                "baseToken": {"address": "0xspoof", "name": "Spoofed Pool", "symbol": "AAVE"},
                "quoteToken": {"symbol": "SOL"},
                "priceUsd": "100.0",
                "liquidity": {"usd": 2000000000.0},
                "volume": {"h24": 43.0},
            },
            {
                "chainId": "solana",
                "dexId": "raydium",
                "pairAddress": "0xwash",
                "baseToken": {"address": "0xwash", "name": "Wash Ghost Pool", "symbol": "AAVE"},
                "quoteToken": {"symbol": "SOL"},
                "priceUsd": "100.0",
                "liquidity": {"usd": 1500000000.0},
                "volume": {"h24": 150000.0},
            },
        ]
    }

    with patch("requests.get") as mock_get:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = mock_payload
        mock_get.return_value = resp

        pairs = scout.search_pairs("AAVE")
        assert len(pairs) == 1
        p = pairs[0]
        assert p["symbol"] == "AAVE"
        assert p["liquidity_usd"] == 2500000.0
        assert p["vol_liq_ratio"] == 0.5
        assert p["buy_sell_ratio"] == 2.0


def test_holder_audit_bubblemaps_pro_enabled(tmp_path):
    scout = DexBubbleScout(cache_dir=tmp_path)
    scout.bm_key = "test_pro_key"

    bm_payload = {
        "supply_stats": {
            "bundles": 0.22,
            "top_10_adjusted": 0.55,
            "fresh_wallets": 0.12,
            "cexs": 0.15,
            "dexs": 0.05,
        },
        "scores": {"decentralization": 38},
    }

    with patch("requests.get") as mock_get:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = bm_payload
        mock_get.return_value = resp

        audit = scout.audit_holder_distribution("ethereum", "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9")
        assert audit["source"] == "Bubblemaps Pro API"
        assert audit["bundles_pct"] == 22.0
        assert audit["top_10_adjusted_pct"] == 55.0
        assert audit["concentration_risk"] == "HIGH"
        assert "app.bubblemaps.io/eth/token/" in audit["bubblemaps_url"]


def test_holder_audit_blockscout_free_fallback(tmp_path):
    scout = DexBubbleScout(cache_dir=tmp_path)
    scout.bm_key = ""

    info_resp = MagicMock()
    info_resp.status_code = 200
    info_resp.json.return_value = {"total_supply": "1000", "holders_count": 5000}

    holders_resp = MagicMock()
    holders_resp.status_code = 200
    holders_resp.json.return_value = {
        "items": [
            {"value": "300", "address": {"is_contract": True, "name": "StakingVault"}},
            {"value": "100", "address": {"is_contract": False, "name": None}},
        ]
    }

    with patch("requests.get", side_effect=[info_resp, holders_resp]):
        audit = scout.audit_holder_distribution("ethereum", "0xtoken")
        assert "Blockscout v2" in audit["source"]
        assert audit["top_10_total_pct"] == 40.0
        assert audit["top_10_contract_pct"] == 30.0
        assert audit["top_10_eoa_pct"] == 10.0
        assert audit["concentration_risk"] == "LOW"
        assert audit["holders_count"] == 5000


def test_scan_signals_caches_and_returns_structure(tmp_path):
    scout = DexBubbleScout(cache_dir=tmp_path)

    fake_audit = {
        "chain_id": "solana",
        "dex_id": "raydium",
        "symbol": "RAY",
        "token_address": "0xray",
        "liquidity_usd": 500000.0,
        "volume_24h": 250000.0,
        "is_liquid": True,
        "holder_audit": {"concentration_risk": "UNKNOWN"},
    }

    with patch.object(scout, "audit_token", return_value=fake_audit):
        res = scout.scan_signals(targets=["RAY"], force_refresh=True)
        assert res["tokens_audited"] == 1
        assert res["signals"][0]["symbol"] == "RAY"
        assert (tmp_path / "dex_bubble_cache.json").exists()
