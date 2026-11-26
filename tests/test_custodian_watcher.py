"""
Unit tests for CustodianWatcher and institutional PR monitoring.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scouts.custodian_watcher import CustodianWatcher
from src.scouts.github import GitHubScout


def test_extract_asset_from_pr_title(tmp_path):
    watcher = CustodianWatcher(cache_dir=tmp_path)

    # Valid patterns
    assert watcher._extract_asset_from_text("feat(sdk-coin-hype): add Hyperliquid support") == "HYPE"
    assert watcher._extract_asset_from_text("feat(statics): add flare:flrp coin") == "FLARE:FLRP"
    assert watcher._extract_asset_from_text("fix(sdk-coin-kava): update gas params") == "KAVA"
    assert watcher._extract_asset_from_text("integrate SUI network into client") == "SUI"
    assert watcher._extract_asset_from_text("add HOODI token support") == "HOODI"

    # Ignored false positive patterns
    assert watcher._extract_asset_from_text("chore(deps): bump npm packages") is None
    assert watcher._extract_asset_from_text("fix: resolve docker container build issue") is None
    assert watcher._extract_asset_from_text("refactor: native amount balance calculation") is None
    assert watcher._extract_asset_from_text("support for paginated response") is None


def test_scan_repo_prs_with_mock(tmp_path):
    watcher = CustodianWatcher(cache_dir=tmp_path)

    mock_prs = [
        {
            "number": 101,
            "title": "feat(sdk-coin-hype): add Hyperliquid coin support",
            "state": "closed",
            "merged_at": "2026-11-20T12:00:00Z",
            "created_at": "2026-11-18T10:00:00Z",
            "html_url": "https://github.com/BitGo/BitGoJS/pull/101",
        },
        {
            "number": 102,
            "title": "chore(deps): update lodash to latest version",
            "state": "closed",
            "merged_at": "2026-11-19T10:00:00Z",
            "created_at": "2026-11-19T09:00:00Z",
            "html_url": "https://github.com/BitGo/BitGoJS/pull/102",
        },
        {
            "number": 103,
            "title": "add PENDLE token support",
            "state": "open",
            "merged_at": None,
            "created_at": "2026-11-25T14:00:00Z",
            "html_url": "https://github.com/coinbase/coinbase-sdk-nodejs/pull/103",
        },
    ]

    with patch("requests.get") as mock_get:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = mock_prs
        mock_get.return_value = resp

        signals = watcher.scan_repo_prs("BitGo/BitGoJS", "BitGo", limit=10)

        assert len(signals) == 2
        sig_hype = next(s for s in signals if s["asset_detected"] == "HYPE")
        assert sig_hype["status"] == "MERGED"
        assert sig_hype["confidence_pct"] == 100.0
        assert sig_hype["pr_number"] == 101

        sig_pendle = next(s for s in signals if s["asset_detected"] == "PENDLE")
        assert sig_pendle["status"] == "OPEN_PR"
        assert sig_pendle["confidence_pct"] == 70.0
        assert sig_pendle["pr_number"] == 103


def test_scan_all_custodians_portfolio_cross_reference(tmp_path):
    watcher = CustodianWatcher(cache_dir=tmp_path)

    mock_prs = [
        {
            "number": 201,
            "title": "feat(sdk-coin-sol): support for new cluster",
            "state": "open",
            "merged_at": None,
            "created_at": "2026-11-26T08:00:00Z",
            "html_url": "https://github.com/BitGo/BitGoJS/pull/201",
        }
    ]

    with patch("requests.get") as mock_get, \
         patch("src.database.registry.CAFRegistry.get_all_assets") as mock_assets:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = mock_prs
        mock_get.return_value = resp

        mock_assets.return_value = [
            {"symbol": "SOL", "tier": "Core", "name": "Solana"},
            {"symbol": "HYPE", "tier": "Core", "name": "Hyperliquid"},
        ]

        result = watcher.scan_all_custodians(force_refresh=True)

        assert result["repositories_monitored"] == 4
        assert "signals" in result


def test_github_scout_audit_custodians(tmp_path):
    gh_scout = GitHubScout(cache_ttl=3600)

    with patch.object(CustodianWatcher, "scan_all_custodians") as mock_scan:
        mock_scan.return_value = {
            "scanned_at": "2026-11-26 12:00:00 UTC",
            "repositories_monitored": 4,
            "signals_detected_count": 1,
            "signals": [{"asset_detected": "HYPE", "confidence_pct": 100.0}],
        }

        res = gh_scout.audit_custodians(force_refresh=True)
        assert res["signals_detected_count"] == 1
        assert res["signals"][0]["asset_detected"] == "HYPE"
