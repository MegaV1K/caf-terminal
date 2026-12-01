"""
Market Maker Onchain Token Transfer & Liquidity Tracker.

Monitors verified onchain hot wallets and operational clusters of major algorithmic
market makers (Wintermute, DWF Labs) for early token inflow/outflow signals,
DEX pool seedings, and treasury tranches prior to public market movements.
"""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests

from config import CACHE_DIR, ETHERSCAN_API_KEY


class MMTracker:
    """Monitors onchain token flows of Wintermute and DWF Labs."""

    # Public Blockscout API (reliable, zero API key requirement)
    BLOCKSCOUT_API_URL = "https://eth.blockscout.com/api"
    ETHERSCAN_API_URL = "https://api.etherscan.io/api"

    # Monitored institutional market maker entities and verified addresses
    TARGET_MMS = [
        {
            "name": "Wintermute",
            "role": "Algorithmic Market Maker & CeFi/DeFi Liquidity Provider",
            "addresses": [
                {"address": "0xdbf5e9c5206d0db70a90108bf936da60221dc080", "label": "Wintermute Hot Wallet 1"},
                {"address": "0x00000000ae347930bd1e7b0f35588b92280f9e75", "label": "Wintermute Trading 2"},
                {"address": "0xf8191d98188e6e580d4e9be9dbb718915e75da9a", "label": "Wintermute Operational 3"},
            ],
        },
        {
            "name": "DWF Labs",
            "role": "Multi-Stage Web3 Investor & Active Market Maker",
            "addresses": [
                {"address": "0xddacad3b1edee8e2f5b2e84f658202534fcb0374", "label": "DWF Labs Trading & Treasury 1"},
                {"address": "0x53c902a9ef069f3b85e5e71f918c4d582f3063fa", "label": "DWF Labs Hot Wallet 2"},
                {"address": "0x0aee75ebbc9d71026046eefaa6a56e30b666191c", "label": "DWF Labs Operational 3"},
            ],
        },
    ]

    # Common generic stablecoins and gas tokens to label appropriately
    COMMON_TOKENS = {"USDT", "USDC", "DAI", "WETH", "WBTC", "BUSD", "FDUSD", "USDE"}

    # Known CEX hot/deposit addresses for CEX Inflow dump risk detection
    KNOWN_CEX_WALLETS = {
        "0x28c6c06298d514db089934071355e5743bf21d60": "Binance Hot Wallet 14",
        "0x21a31ee1afc51d94c2efccaa2092ad1028285549": "Binance Hot Wallet 15",
        "0xdfd5293d8e347dfe59e90efd55b2956a1343963d": "Binance Hot Wallet 16",
        "0x5041ed759dd4afc3a72b8192c143f72f4724081a": "OKX Hot Wallet",
        "0xf89d7b9c864f589bbf53a82105107622b35eaa40": "Bybit Hot Wallet",
    }

    def __init__(self, cache_ttl: int = 3600, cache_dir: Optional[Path] = None):
        self.cache_ttl = cache_ttl
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.etherscan_key = ETHERSCAN_API_KEY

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

    def fetch_wallet_token_transfers(self, address: str, limit: int = 15) -> List[Dict[str, Any]]:
        """Fetches recent ERC-20 token transfers for a given wallet address."""
        # Try Blockscout first (no key required, generous rate limits)
        url = self.BLOCKSCOUT_API_URL
        params = {
            "module": "account",
            "action": "tokentx",
            "address": address,
            "offset": limit,
            "page": 1,
            "sort": "desc",
        }

        raw_txs: List[Dict[str, Any]] = []
        try:
            headers = {"User-Agent": "CAF-Terminal/2.4.0"}
            res = requests.get(url, params=params, headers=headers, timeout=10)
            if res.status_code == 200:
                data = res.json()
                if isinstance(data.get("result"), list):
                    raw_txs = data["result"]
        except Exception:
            pass

        # Fallback to Etherscan if Blockscout failed or returned empty and key exists
        if not raw_txs and self.etherscan_key:
            try:
                e_params = dict(params)
                e_params["apikey"] = self.etherscan_key
                res = requests.get(self.ETHERSCAN_API_URL, params=e_params, timeout=10)
                if res.status_code == 200:
                    data = res.json()
                    if isinstance(data.get("result"), list):
                        raw_txs = data["result"]
            except Exception:
                pass

        return raw_txs

    def parse_transfer(self, tx: Dict[str, Any], target_address: str, mm_name: str, label: str) -> Optional[Dict[str, Any]]:
        """Parses a raw token transfer into an institutional tracking signal."""
        symbol = (tx.get("tokenSymbol") or "").strip().upper()
        name = tx.get("tokenName") or ""
        contract = tx.get("contractAddress") or ""
        from_addr = (tx.get("from") or "").lower()
        to_addr = (tx.get("to") or "").lower()
        raw_val = tx.get("value") or "0"
        decimals_raw = tx.get("tokenDecimal") or "18"
        tx_hash = tx.get("hash") or ""
        ts_raw = tx.get("timeStamp") or "0"

        if not symbol or symbol == "UNKNOWN":
            return None

        # Filter out scam/dusting tokens with non-ASCII characters or homoglyphs
        if not re.match(r"^[A-Za-z0-9_\-]{2,12}$", symbol):
            return None

        try:
            decimals = int(decimals_raw)
            amount = float(raw_val) / (10 ** decimals)
        except (ValueError, TypeError, ZeroDivisionError):
            amount = 0.0

        if amount <= 0.0:
            return None

        # Determine flow direction and CEX dump warning
        is_incoming = to_addr == target_address.lower()
        is_stable = symbol in self.COMMON_TOKENS
        cex_dest = self.KNOWN_CEX_WALLETS.get(to_addr)

        if is_incoming:
            direction = "INCOMING (Receipt/Loan)"
            signal_type = "Treasury/Liquidity Flow" if not is_stable else "Stablecoin Inventory"
        elif cex_dest and not is_stable:
            direction = f"CEX_INFLOW_DUMP_RISK ({cex_dest})"
            signal_type = "CEX Deposit Dump Warning"
        else:
            direction = "OUTGOING (Deposit/DEX)"
            signal_type = "Treasury/Liquidity Flow" if not is_stable else "Stablecoin Inventory"

        # Format timestamp
        try:
            dt = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
            date_str = dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            date_str = "N/A"

        return {
            "mm_name": mm_name,
            "wallet_label": label,
            "wallet_address": target_address,
            "symbol": symbol,
            "token_name": name,
            "contract_address": contract,
            "amount": amount,
            "direction": direction,
            "date": date_str,
            "timestamp": int(ts_raw) if ts_raw.isdigit() else 0,
            "signal_type": signal_type,
            "tx_hash": tx_hash,
            "explorer_url": f"https://etherscan.io/tx/{tx_hash}" if tx_hash else "",
        }

    def scan_all_mms(self, force_refresh: bool = False, limit_per_wallet: int = 15) -> Dict[str, Any]:
        """
        Scans all monitored MM hot wallets for token inflows and outflows.
        Cross-references detected tokens with CAF portfolio registry.
        """
        cache_file = self.cache_dir / "mm_transfers_cache.json"
        if not force_refresh:
            cached = self._get_cached(cache_file)
            if cached:
                return cached

        all_transfers: List[Dict[str, Any]] = []

        for mm in self.TARGET_MMS:
            mm_name = mm["name"]
            for wallet in mm["addresses"]:
                addr = wallet["address"]
                label = wallet["label"]
                raw_txs = self.fetch_wallet_token_transfers(addr, limit=limit_per_wallet)

                for tx in raw_txs:
                    parsed = self.parse_transfer(tx, addr, mm_name, label)
                    if parsed:
                        all_transfers.append(parsed)

        # Cross-reference with CAF portfolio & watchlist
        from src.database.registry import CAFRegistry
        try:
            reg = CAFRegistry()
            known_symbols = {a["symbol"].upper(): a["tier"] for a in reg.get_all_assets()}
        except Exception:
            known_symbols = {}

        for tr in all_transfers:
            sym = tr["symbol"]
            if sym in known_symbols:
                tr["portfolio_context"] = f"In Registry ({known_symbols[sym]})"
            else:
                tr["portfolio_context"] = "Radar Candidate"

        # Sort by timestamp descending
        all_transfers.sort(key=lambda x: x["timestamp"], reverse=True)

        result = {
            "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "mms_monitored": len(self.TARGET_MMS),
            "transfers_detected_count": len(all_transfers),
            "transfers": all_transfers,
        }

        self._save_cache(cache_file, result)
        return result


def run_mm_scan(force_refresh: bool = False) -> None:
    """CLI runner for MMTracker onchain transaction analysis."""
    print("\n" + "=" * 70)
    print("🏦 [MM TRACKER] ОНЧЕЙН-МОНИТОРИНГ КОШЕЛЬКОВ WINTERMUTE И DWF LABS")
    print("=" * 70)
    print("1. Отслеживание горячих адресов и операционных кластеров маркетмейкеров")
    print("2. Детекция притока токенов от казначейств и посева ликвидности на DEX")
    print("=" * 70)

    tracker = MMTracker()
    data = tracker.scan_all_mms(force_refresh=force_refresh)
    transfers = data.get("transfers", [])

    print(f"\n[+] Отслеживаемых маркетмейкеров: {data.get('mms_monitored', 2)}")
    print(f"[+] Время сканирования: {data.get('scanned_at', 'N/A')}")
    print(f"[+] Найдено недавних перемещений токенов: {len(transfers)}")

    if not transfers:
        print("\n[i] Недавних перемещений токенов по отслеживаемым кошелькам не зафиксировано.")
        print("=" * 70)
        return

    print("\n" + "-" * 75)
    print(f"{'#':<3} {'ММ':<12} {'Тикер':<8} {'Количество':<16} {'Направление':<22} {'Контекст':<14}")
    print("-" * 75)

    for i, t in enumerate(transfers[:20], start=1):
        mm = t.get("mm_name", "N/A")[:11]
        sym = t.get("symbol", "N/A")[:7]
        amt = t.get("amount", 0.0)
        amt_str = f"{amt:,.2f}" if amt < 1_000_000 else f"{amt / 1_000_000:.2f}M"
        direction = t.get("direction", "N/A")[:21]
        ctx = t.get("portfolio_context", "Radar")[:13]
        print(f"{i:<3} {mm:<12} {sym:<8} {amt_str:<16} {direction:<22} {ctx:<14}")
        print(f"    Дата: {t.get('date', 'N/A')} | Кошелек: {t.get('wallet_label', '')}")
        if t.get("explorer_url"):
            print(f"    Tx: {t.get('explorer_url')}")
        print("-" * 75)

    print("=" * 70)
