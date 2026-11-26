"""
Custodian & Institutional Infrastructure PR Watcher.

Scans open-source repositories of Tier-1 custodians, exchanges, and liquidity networks
(BitGo, Coinbase SDKs, Fireblocks) for early Pull Requests adding new token/coin support
before public exchange listings are announced.
"""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests

from config import CACHE_DIR, GITHUB_TOKEN


class CustodianWatcher:
    """Monitors institutional infrastructure repositories for pre-listing asset integrations."""

    BASE_URL = "https://api.github.com"

    # Monitored institutional custody & exchange client repositories
    TARGET_REPOSITORIES = [
        {"repo": "BitGo/BitGoJS", "name": "BitGo", "role": "Institutional Custody & Robinhood Backend"},
        {"repo": "coinbase/coinbase-sdk-nodejs", "name": "Coinbase SDK", "role": "Coinbase Developer Platform"},
        {"repo": "coinbase/coinbase-advanced-py", "name": "Coinbase Advanced", "role": "Coinbase Advanced Trade API"},
        {"repo": "fireblocks/fireblocks-sdk-js", "name": "Fireblocks", "role": "Institutional MPC Custody"},
    ]

    # Regex patterns indicating token or coin integration
    ASSET_PATTERNS = [
        r"feat\(sdk-coin-([a-zA-Z0-9_\-]+)\)",
        r"fix\(sdk-coin-([a-zA-Z0-9_\-]+)\)",
        r"feat\(statics\):\s*(?:add|allowance|support)\s+([A-Za-z0-9_\-:]+)",
        r"(?:add|support|integrate)\s+([A-Za-z0-9_\-]+)\s+(?:support|token|coin|asset|chain|network)\b",
        r"(?:support\s+for|integration\s+of)\s+([A-Za-z0-9_\-]+)\s+(?:token|coin|asset|chain|network)?\b",
        r"(?:listing|list)\s+([A-Z0-9]{2,10})\b",
    ]

    # Ignored false-positive words in PR titles
    IGNORED_WORDS = {
        "deps", "dependency", "npm", "node", "docker", "bump", "release", "version",
        "ci", "test", "lint", "docs", "fix", "refactor", "build", "format", "typo",
        "cleanup", "security", "workflow", "github", "core", "client", "common", "utils",
        "error", "helper", "request", "response", "session", "ws", "rest", "api", "auth",
        "asset", "assets", "features", "support", "verified", "for", "execution", "layer",
        "both", "ids", "filter", "endpoints", "sponsored", "fee", "payers", "allowance",
        "provider", "wallet", "intent", "types", "intents", "consensus", "withdrawals",
        "delegations", "outputs", "validator", "consolidations", "holesky", "sepolia",
        "unverified", "multisig", "signing", "fillnonce", "transfertoken", "bridgefunds",
        "to", "an", "the", "by", "in", "on", "from", "with", "and", "or", "as", "at", "of",
        "paginated", "additional", "amount", "coinbase", "bitgo", "fireblocks", "address",
        "optional", "rule", "travel", "endpoint", "balance", "internal", "wallets", "key",
        "private", "public", "staking", "unstake", "cache", "method", "handling", "native",
        "withdrawal", "deposit", "transfer", "sign", "verify", "tx", "transaction",
    }

    def __init__(self, cache_ttl: int = 3600, cache_dir: Optional[Path] = None):
        self.cache_ttl = cache_ttl
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.token = GITHUB_TOKEN
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "CAF-Terminal/2.4.0 (Institutional Custody Scanner)",
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def _get_cached(self, cache_file: Path) -> Optional[Any]:
        if cache_file.exists():
            mtime = cache_file.stat().st_mtime
            if time.time() - mtime < self.cache_ttl:
                try:
                    with open(cache_file, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass
        return None

    def _save_cache(self, cache_file: Path, data: Any) -> None:
        try:
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def scan_repo_prs(self, repo: str, custodian_name: str, limit: int = 25) -> List[Dict[str, Any]]:
        """Fetches recent PRs from a repository and identifies asset integration signals."""
        url = f"{self.BASE_URL}/repos/{repo}/pulls"
        params = {"state": "all", "per_page": limit, "sort": "created", "direction": "desc"}

        signals = []
        try:
            res = requests.get(url, headers=self.headers, params=params, timeout=10)
            if res.status_code == 200:
                prs = res.json()
                for pr in prs:
                    title = pr.get("title", "")
                    body = pr.get("body") or ""
                    state = pr.get("state", "open")
                    merged_at = pr.get("merged_at")
                    created_at = pr.get("created_at", "")[:10]
                    pr_url = pr.get("html_url", "")
                    number = pr.get("number")

                    # Extract detected asset from PR title
                    detected_asset = self._extract_asset_from_text(title)

                    if detected_asset:
                        # Confidence scoring
                        confidence = 70.0
                        if merged_at:
                            confidence = 95.0
                            status_label = "MERGED"
                        elif state == "closed":
                            confidence = 85.0
                            status_label = "CLOSED"
                        else:
                            status_label = "OPEN_PR"

                        if "sdk-coin-" in title.lower() or "statics" in title.lower():
                            confidence = min(100.0, confidence + 10.0)

                        signals.append({
                            "custodian": custodian_name,
                            "repo": repo,
                            "pr_number": number,
                            "asset_detected": detected_asset.upper(),
                            "pr_title": title,
                            "status": status_label,
                            "confidence_pct": confidence,
                            "date": created_at,
                            "url": pr_url,
                        })
        except Exception as e:
            print(f"[CustodianWatcher] Scan failed for {repo}: {e}")

        return signals

    def _extract_asset_from_text(self, text: str) -> Optional[str]:
        """Extracts candidate ticker from PR title using institutional patterns."""
        for pattern in self.ASSET_PATTERNS:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                candidate = match.group(1).strip()
                # Clean candidate
                candidate_clean = re.sub(r"[^a-zA-Z0-9]", "", candidate).lower()
                if candidate_clean not in self.IGNORED_WORDS and len(candidate_clean) >= 2 and len(candidate_clean) <= 12:
                    # Ignore common generic tech words
                    if candidate_clean not in {"evm", "tss", "sol", "eth", "btc"}:
                        return candidate.upper()
        return None

    def scan_all_custodians(self, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Scans all monitored institutional repositories for early listing signals.
        Returns aggregated signals cross-referenced with portfolio assets.
        """
        cache_file = self.cache_dir / "custodian_prs_cache.json"
        if not force_refresh:
            cached = self._get_cached(cache_file)
            if cached:
                return cached

        all_signals: List[Dict[str, Any]] = []
        for target in self.TARGET_REPOSITORIES:
            sigs = self.scan_repo_prs(
                repo=target["repo"],
                custodian_name=target["name"],
                limit=30,
            )
            all_signals.extend(sigs)

        # Cross-reference with CAF portfolio & watchlist
        from src.database.registry import CAFRegistry
        try:
            reg = CAFRegistry()
            known_symbols = {a["symbol"].upper(): a["tier"] for a in reg.get_all_assets()}
        except Exception:
            known_symbols = {}

        for s in all_signals:
            sym = s["asset_detected"]
            if sym in known_symbols:
                s["portfolio_context"] = f"In Registry ({known_symbols[sym]})"
            else:
                s["portfolio_context"] = "New Candidate / Radar"

        # Sort by confidence descending, then by date
        all_signals.sort(key=lambda x: (x["confidence_pct"], x["date"]), reverse=True)

        result = {
            "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "repositories_monitored": len(self.TARGET_REPOSITORIES),
            "signals_detected_count": len(all_signals),
            "signals": all_signals,
        }

        self._save_cache(cache_file, result)
        return result


def run_custodian_scan(force_refresh: bool = False) -> None:
    """CLI runner for CustodianWatcher institutional PR analysis."""
    print("\n" + "=" * 70)
    print("🏛️ [CUSTODIAN WATCHER] СКАНЕР PR КАСТОДИАНОВ (BitGo, Coinbase, Fireblocks)")
    print("=" * 70)
    print("1. Мониторинг репозиториев BitGo, Coinbase SDK и Fireblocks SDK")
    print("2. Детекция ранних интеграций за 3–7 дней до официального листинга на CEX")
    print("=" * 70)

    watcher = CustodianWatcher()
    data = watcher.scan_all_custodians(force_refresh=force_refresh)
    signals = data.get("signals", [])

    print(f"\n[+] Просканировано репозиториев: {data.get('repositories_monitored', 4)}")
    print(f"[+] Время сканирования: {data.get('scanned_at', 'N/A')}")
    print(f"[+] Найдено опережающих сигналов: {len(signals)}")

    if not signals:
        print("\n[i] Новых интеграционных PR по отслеживаемым репозиториям не обнаружено.")
        print("=" * 70)
        return

    print("\n" + "-" * 75)
    print(f"{'#':<3} {'Кастодиан':<15} {'Тикер':<8} {'Статус':<10} {'Уверенность':<12} {'Контекст':<20}")
    print("-" * 75)

    for i, s in enumerate(signals, start=1):
        cust = s.get("custodian", "N/A")[:14]
        asset = s.get("asset_detected", "N/A")[:7]
        st = s.get("status", "N/A")[:9]
        conf = f"{s.get('confidence_pct', 0.0):.0f}%"
        ctx = s.get("portfolio_context", "Radar")[:19]
        print(f"{i:<3} {cust:<15} {asset:<8} {st:<10} {conf:<12} {ctx:<20}")
        print(f"    PR: {s.get('pr_title', '')[:65]}...")
        if s.get("url"):
            print(f"    URL: {s.get('url')}")
        print("-" * 75)

    print("=" * 70)

