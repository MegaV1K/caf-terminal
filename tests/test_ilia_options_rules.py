"""Tests for Max Pain, Call/Put Walls, and Macro/Expiry MM Re-Hedge Window."""

from unittest.mock import patch

from src.risk.derivatives_risk import DerivativesRiskEngine
from src.scouts.deribit import DeribitScout


def test_calculate_max_pain_and_walls():
    summary = [
        {"instrument_name": "BTC-27DEC26-100000-P", "open_interest": 300.0},
        {"instrument_name": "BTC-27DEC26-106000-P", "open_interest": 500.0},
        {"instrument_name": "BTC-27DEC26-110000-P", "open_interest": 200.0},
        {"instrument_name": "BTC-27DEC26-110000-C", "open_interest": 250.0},
        {"instrument_name": "BTC-27DEC26-114000-C", "open_interest": 600.0},
    ]
    res = DerivativesRiskEngine.calculate_max_pain_and_walls(summary, currency="BTC")
    assert res["call_wall_strike"] == 114000.0
    assert res["put_wall_strike"] == 106000.0
    assert res["inflection_midpoint"] == 110000.0
    assert res["max_pain_strike"] == 110000.0


def test_calculate_max_pain_empty():
    res = DerivativesRiskEngine.calculate_max_pain_and_walls([], currency="ETH")
    assert res["max_pain_strike"] is None
    assert res["call_wall_strike"] is None
    assert res["put_wall_strike"] is None
    assert res["inflection_midpoint"] is None


def test_evaluate_macro_rehedge_window():
    pre = DerivativesRiskEngine.evaluate_macro_rehedge_window(minutes_to_macro_event=15.0)
    assert pre["regime"] == "BLOCK_NEW_ENTRIES_PRE_EVENT"
    assert pre["allow_gex_entries"] is False

    post = DerivativesRiskEngine.evaluate_macro_rehedge_window(minutes_since_macro_event=10.0)
    assert post["regime"] == "COOLDOWN_REHEDGE_WINDOW"
    assert post["allow_gex_entries"] is False

    expiry = DerivativesRiskEngine.evaluate_macro_rehedge_window(hours_to_expiry=1.5)
    assert expiry["regime"] == "EXPIRY_SHAKEOUT_WINDOW"
    assert expiry["allow_gex_entries"] is False

    normal = DerivativesRiskEngine.evaluate_macro_rehedge_window(
        minutes_to_macro_event=120.0, minutes_since_macro_event=45.0, hours_to_expiry=12.0
    )
    assert normal["regime"] == "NORMAL_GEX_REGIME"
    assert normal["allow_gex_entries"] is True


def test_deribit_analyze_options_market_includes_max_pain_and_walls(tmp_path):
    mock_summary = [
        {
            "instrument_name": "ETH-27DEC26-3000-P",
            "open_interest": 1000.0,
            "mark_price": 0.05,
            "mark_iv": 55.0,
            "volume_usd": 100000.0,
        },
        {
            "instrument_name": "ETH-27DEC26-3500-C",
            "open_interest": 1500.0,
            "mark_price": 0.04,
            "mark_iv": 60.0,
            "volume_usd": 150000.0,
        },
    ]
    scout = DeribitScout(cache_ttl=0)
    with (
        patch.object(scout, "fetch_book_summary", return_value=mock_summary),
        patch.object(scout, "get_index_price", return_value=3250.0),
        patch.object(scout, "get_historical_volatility", return_value=50.0),
    ):
        report = scout.analyze_options_market(currency="ETH", force_refresh=True)

    assert report["empty"] is False
    assert report["call_wall_strike"] == 3500.0
    assert report["put_wall_strike"] == 3000.0
    assert report["inflection_midpoint"] == 3250.0
    assert report["max_pain_strike"] in (3000.0, 3500.0)
