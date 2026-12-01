"""
Unit tests for LiquidityFlowScout (Stablecoin macro deltas, Tether Treasury, Jupiter DCA).
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scouts.liquidity_flow import LiquidityFlowScout, format_liquidity_telegram_lines


def test_stablecoin_macro_expansion_and_contraction(tmp_path):
    scout = LiquidityFlowScout(cache_dir=tmp_path)

    payload = {
        "peggedAssets": [
            {
                "symbol": "USDT",
                "circulating": {"peggedUSD": 175_000_000_000.0},
                "circulatingPrevDay": {"peggedUSD": 174_500_000_000.0},
                "circulatingPrevWeek": {"peggedUSD": 173_800_000_000.0},
            },
            {
                "symbol": "USDC",
                "circulating": {"peggedUSD": 70_000_000_000.0},
                "circulatingPrevDay": {"peggedUSD": 69_900_000_000.0},
                "circulatingPrevWeek": {"peggedUSD": 69_500_000_000.0},
            },
        ]
    }
    with patch("requests.get") as mock_get:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = payload
        mock_get.return_value = resp

        res = scout.fetch_stablecoin_flows()
        assert res["regime"] == "LIQUIDITY_EXPANSION"
        assert res["net_24h_usd"] == 600_000_000.0
        assert res["net_7d_usd"] == 1_700_000_000.0
        assert len(res["assets"]) == 2


def test_tether_treasury_mint_vs_redemption_parsing(tmp_path):
    scout = LiquidityFlowScout(cache_dir=tmp_path)
    treasury = scout.TETHER_TREASURY_ETH

    mock_txs = {
        "result": [
            {
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": str(50_000_000 * 10**6),
                "from": treasury,
                "to": "0x1111111111111111111111111111111111111111",
                "timeStamp": "1796000000",
                "hash": "0xmint1",
            },
            {
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": str(25_000_000 * 10**6),
                "from": "0x2222222222222222222222222222222222222222",
                "to": treasury,
                "timeStamp": "1796000100",
                "hash": "0xburn1",
            },
            {
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": str(100_000 * 10**6),  # Below $1M threshold
                "from": treasury,
                "to": "0x3333333333333333333333333333333333333333",
                "timeStamp": "1796000200",
                "hash": "0xsmall",
            },
        ]
    }
    with patch("requests.get") as mock_get:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = mock_txs
        mock_get.return_value = resp

        txs = scout.fetch_tether_treasury_txs()
        assert len(txs) == 2
        assert txs[0]["action"] == "MINT / TREASURY_ISSUE"
        assert txs[0]["amount_usd"] == 50_000_000.0
        assert txs[1]["action"] == "REDEMPTION / BURN_QUEUE"


def test_jupiter_dca_rpc_parsing_and_telegram_formatting(tmp_path):
    scout = LiquidityFlowScout(cache_dir=tmp_path)

    sigs_resp = MagicMock()
    sigs_resp.status_code = 200
    sigs_resp.json.return_value = {
        "result": [{"signature": "5zvfKHx5VSiG58W5", "err": None, "blockTime": 1796091714}]
    }
    tx_resp = MagicMock()
    tx_resp.status_code = 200
    tx_resp.json.return_value = {
        "result": {
            "blockTime": 1796091714,
            "meta": {
                "logMessages": ["Program log: Instruction: InitiateFlashFill"],
                "preTokenBalances": [
                    {"mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"},
                    {"mint": "So11111111111111111111111111111111111111112"},
                ],
            },
        }
    }

    with patch("requests.post", side_effect=[sigs_resp, tx_resp]):
        events = scout.fetch_jupiter_dca_activity(sig_limit=2, inspect_limit=1)
        assert len(events) == 1
        assert events[0]["instruction"] == "DCA Execution Fill"
        assert events[0]["tokens"] == ["USDC", "SOL"]

    tg_lines = format_liquidity_telegram_lines({
        "stablecoin_macro": {"regime": "LIQUIDITY_CONTRACTION", "net_24h_usd": -350e6, "net_7d_usd": -1500e6},
        "tether_treasury_txs": [{"amount_usd": 352_800_000, "action": "REDEMPTION / BURN_QUEUE"}],
    })
    assert any("LIQUIDITY_CONTRACTION" in l for l in tg_lines)
    assert any("352.8M" in l for l in tg_lines)
