"""
Unit tests for MMTracker onchain market maker transfer tracker.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scouts.mm_tracker import MMTracker


def test_parse_transfer_incoming_and_outgoing(tmp_path):
    tracker = MMTracker(cache_dir=tmp_path)
    target_addr = "0xdbf5e9c5206d0db70a90108bf936da60221dc080"

    # Incoming transfer: project treasury to MM
    incoming_tx = {
        "tokenSymbol": "HYPE",
        "tokenName": "Hyperliquid",
        "contractAddress": "0x0000000000000000000000000000000000000001",
        "from": "0x1111111111111111111111111111111111111111",
        "to": target_addr,
        "value": "50000000000000000000000",  # 50,000 HYPE (18 decimals)
        "tokenDecimal": "18",
        "hash": "0xaaa111",
        "timeStamp": "1795000000",
    }
    parsed_in = tracker.parse_transfer(incoming_tx, target_addr, "Wintermute", "Hot Wallet 1")
    assert parsed_in is not None
    assert parsed_in["symbol"] == "HYPE"
    assert round(parsed_in["amount"], 2) == 50000.0
    assert "INCOMING" in parsed_in["direction"]
    assert parsed_in["signal_type"] == "Treasury/Liquidity Flow"

    # Outgoing transfer: MM to DEX/CEX (stablecoin stays Stablecoin Inventory)
    outgoing_tx = {
        "tokenSymbol": "USDT",
        "tokenName": "Tether USD",
        "contractAddress": "0xdac17f958d2ee523a2206206994597c13d831ec7",
        "from": target_addr,
        "to": "0x2222222222222222222222222222222222222222",
        "value": "100000000000",  # 100,000 USDT (6 decimals)
        "tokenDecimal": "6",
        "hash": "0xbbb222",
        "timeStamp": "1795000000",
    }
    parsed_out = tracker.parse_transfer(outgoing_tx, target_addr, "Wintermute", "Hot Wallet 1")
    assert parsed_out is not None
    assert parsed_out["symbol"] == "USDT"
    assert parsed_out["amount"] == 100000.0
    assert "OUTGOING" in parsed_out["direction"]
    assert parsed_out["signal_type"] == "Stablecoin Inventory"

    # Outgoing non-stable token to Binance Hot Wallet triggers CEX Inflow Dump Risk
    cex_dump_tx = {
        "tokenSymbol": "AUCTION",
        "tokenName": "Bounce Token",
        "contractAddress": "0xa9b1eb5908cfc3cdf91f9b8b3a74108598009096",
        "from": target_addr,
        "to": "0x28c6c06298d514db089934071355e5743bf21d60",
        "value": "50000000000000000000000",
        "tokenDecimal": "18",
        "hash": "0xddd444",
        "timeStamp": "1795000100",
    }
    parsed_dump = tracker.parse_transfer(cex_dump_tx, target_addr, "DWF Labs", "Trading 1")
    assert parsed_dump is not None
    assert "CEX_INFLOW_DUMP_RISK" in parsed_dump["direction"]
    assert parsed_dump["signal_type"] == "CEX Deposit Dump Warning"


def test_parse_transfer_zero_or_invalid(tmp_path):
    tracker = MMTracker(cache_dir=tmp_path)
    target_addr = "0xdbf5e9c5206d0db70a90108bf936da60221dc080"

    zero_tx = {
        "tokenSymbol": "SPAM",
        "value": "0",
        "tokenDecimal": "18",
        "from": "0x111",
        "to": target_addr,
    }
    assert tracker.parse_transfer(zero_tx, target_addr, "Wintermute", "Hot Wallet 1") is None

    empty_sym_tx = {
        "tokenSymbol": "",
        "value": "1000",
        "tokenDecimal": "18",
        "from": "0x111",
        "to": target_addr,
    }
    assert tracker.parse_transfer(empty_sym_tx, target_addr, "Wintermute", "Hot Wallet 1") is None

    # Phishing/homoglyph spoofed symbol with zero-width characters or non-ASCII
    spoofed_sym_tx = {
        "tokenSymbol": "ꓴ឵ՏᎠ឵Ⲧ",
        "value": "1000000",
        "tokenDecimal": "6",
        "from": "0x111",
        "to": target_addr,
    }
    assert tracker.parse_transfer(spoofed_sym_tx, target_addr, "Wintermute", "Hot Wallet 1") is None


def test_scan_all_mms_portfolio_cross_referencing(tmp_path):
    tracker = MMTracker(cache_dir=tmp_path)

    mock_raw_txs = [
        {
            "tokenSymbol": "AAVE",
            "tokenName": "Aave",
            "contractAddress": "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9",
            "from": "0x3333333333333333333333333333333333333333",
            "to": "0xdbf5e9c5206d0db70a90108bf936da60221dc080",
            "value": "1000000000000000000000",  # 1,000 AAVE
            "tokenDecimal": "18",
            "hash": "0xccc333",
            "timeStamp": "1795000000",
        }
    ]

    with patch.object(tracker, "fetch_wallet_token_transfers", return_value=mock_raw_txs), \
         patch("src.database.registry.CAFRegistry.get_all_assets") as mock_assets:

        mock_assets.return_value = [
            {"symbol": "AAVE", "tier": "Core", "name": "Aave"},
        ]

        res = tracker.scan_all_mms(force_refresh=True)

        assert res["mms_monitored"] == 2
        assert res["transfers_detected_count"] > 0
        tx = res["transfers"][0]
        assert tx["symbol"] == "AAVE"
        assert "In Registry (Core)" in tx["portfolio_context"]
