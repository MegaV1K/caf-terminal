"""
Macro Stablecoin Liquidity, Tether Treasury & Jupiter DCA Flow Scout.

Tracks three primary onchain price-impact drivers:
1. Macro Stablecoin Net Mint/Burn deltas (USDT, USDC, USDe, DAI, FDUSD) via DefiLlama.
2. Onchain Tether Treasury ($1M+ USDT mints & redemptions) via Ethereum Blockscout API.
3. Live Jupiter DCA program executions on Solana via public JSON-RPC.
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests

from config import CACHE_DIR


class LiquidityFlowScout:
    """Monitors stablecoin net liquidity inflows, Tether Treasury, and Jupiter DCA."""

    STABLECOINS_API_URL = "https://stablecoins.llama.fi/stablecoins?includePrices=true"
    BLOCKSCOUT_API_URL = "https://eth.blockscout.com/api"
    SOLANA_RPC_URL = "https://api.mainnet-beta.solana.com"

    TETHER_TREASURY_ETH = "0x5754284f345afc66a98fbb0a0afe71e0f007b949"
    USDT_CONTRACT_ETH = "0xdac17f958d2ee523a2206206994597c13d831ec7"
    JUPITER_DCA_PROGRAM = "DCA265Vj8a9CEuX1eb1LWRnDT7uK6q1xMipnNyatn23M"

    TRACKED_STABLES = {"USDT", "USDC", "USDE", "DAI", "FDUSD"}
    MIN_TREASURY_TX_USD = 1_000_000.0

    # Common Solana SPL mints for human-readable DCA logs
    SOLANA_MINTS = {
        "So11111111111111111111111111111111111111112": "SOL",
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
        "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": "JUP",
        "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R": "RAY",
        "jtojtomepa8bdn8h25M81zJ8n168s6mX43B5vC1H1v": "JTO",
    }

    def __init__(self, cache_ttl: int = 3600, cache_dir: Optional[Path] = None):
        self.cache_ttl = cache_ttl
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.headers = {"User-Agent": "CAF-Terminal/2.5.0"}

    def _get_cached(self, cache_file: Path) -> Optional[Any]:
        if cache_file.exists():
            if time.time() - cache_file.stat().st_mtime < self.cache_ttl:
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

    def fetch_stablecoin_flows(self) -> Dict[str, Any]:
        """Fetches circulating supply & 24h/7d net mint/burn deltas for top stablecoins."""
        assets: List[Dict[str, Any]] = []
        total_24h_delta = 0.0
        total_7d_delta = 0.0
        total_supply = 0.0

        try:
            res = requests.get(self.STABLECOINS_API_URL, headers=self.headers, timeout=12)
            if res.status_code != 200:
                return {"regime": "UNKNOWN", "assets": [], "net_24h_usd": 0.0, "net_7d_usd": 0.0}
            pegged = res.json().get("peggedAssets") or []
        except Exception:
            return {"regime": "UNKNOWN", "assets": [], "net_24h_usd": 0.0, "net_7d_usd": 0.0}

        seen_symbols = set()
        for item in pegged:
            sym = (item.get("symbol") or "").upper()
            if sym not in self.TRACKED_STABLES or sym in seen_symbols:
                continue
            cur = float((item.get("circulating") or {}).get("peggedUSD") or 0.0)
            if cur < 1_000_000.0:
                continue
            seen_symbols.add(sym)
            prev_d = float((item.get("circulatingPrevDay") or {}).get("peggedUSD") or cur)
            prev_w = float((item.get("circulatingPrevWeek") or {}).get("peggedUSD") or cur)
            delta_24h = cur - prev_d
            delta_7d = cur - prev_w

            total_supply += cur
            total_24h_delta += delta_24h
            total_7d_delta += delta_7d

            assets.append({
                "symbol": sym,
                "supply_usd": round(cur, 2),
                "delta_24h_usd": round(delta_24h, 2),
                "delta_7d_usd": round(delta_7d, 2),
            })

        if total_7d_delta >= 500_000_000.0:
            regime = "LIQUIDITY_EXPANSION"
        elif total_7d_delta <= -500_000_000.0:
            regime = "LIQUIDITY_CONTRACTION"
        else:
            regime = "NEUTRAL"

        return {
            "regime": regime,
            "total_supply_usd": round(total_supply, 2),
            "net_24h_usd": round(total_24h_delta, 2),
            "net_7d_usd": round(total_7d_delta, 2),
            "assets": assets,
        }

    def fetch_tether_treasury_txs(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Fetches recent $1M+ USDT movements on Tether Treasury Ethereum wallet."""
        params = {
            "module": "account",
            "action": "tokentx",
            "address": self.TETHER_TREASURY_ETH,
            "contractaddress": self.USDT_CONTRACT_ETH,
            "offset": limit,
            "page": 1,
            "sort": "desc",
        }
        try:
            res = requests.get(self.BLOCKSCOUT_API_URL, params=params, headers=self.headers, timeout=10)
            if res.status_code != 200:
                return []
            txs = res.json().get("result") or []
            if not isinstance(txs, list):
                return []
        except Exception:
            return []

        parsed: List[Dict[str, Any]] = []
        treasury_lower = self.TETHER_TREASURY_ETH.lower()

        for tx in txs:
            try:
                decimals = int(tx.get("tokenDecimal") or 6)
                amount = float(tx.get("value") or 0) / (10 ** decimals)
            except (ValueError, TypeError, ZeroDivisionError):
                continue

            if amount < self.MIN_TREASURY_TX_USD:
                continue

            from_addr = (tx.get("from") or "").lower()
            action = "MINT / TREASURY_ISSUE" if from_addr == treasury_lower else "REDEMPTION / BURN_QUEUE"
            ts_raw = str(tx.get("timeStamp") or "0")
            try:
                date_str = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            except Exception:
                date_str = "N/A"

            tx_hash = tx.get("hash") or ""
            parsed.append({
                "symbol": (tx.get("tokenSymbol") or "USDT").upper(),
                "amount_usd": round(amount, 2),
                "action": action,
                "date": date_str,
                "tx_hash": tx_hash,
                "explorer_url": f"https://etherscan.io/tx/{tx_hash}" if tx_hash else "",
            })

        return parsed

    def fetch_jupiter_dca_activity(self, sig_limit: int = 8, inspect_limit: int = 3) -> List[Dict[str, Any]]:
        """Fetches recent finalized Jupiter DCA executions via Solana public JSON-RPC."""
        try:
            r_sigs = requests.post(
                self.SOLANA_RPC_URL,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "getSignaturesForAddress",
                    "params": [self.JUPITER_DCA_PROGRAM, {"limit": sig_limit}],
                },
                headers=self.headers,
                timeout=8,
            )
            if r_sigs.status_code != 200:
                return []
            sigs = [s for s in (r_sigs.json().get("result") or []) if not s.get("err")]
        except Exception:
            return []

        events: List[Dict[str, Any]] = []
        for s in sigs[:inspect_limit]:
            sig = s.get("signature")
            if not sig:
                continue
            try:
                r_tx = requests.post(
                    self.SOLANA_RPC_URL,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "getTransaction",
                        "params": [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}],
                    },
                    headers=self.headers,
                    timeout=8,
                )
                if r_tx.status_code != 200:
                    continue
                res = r_tx.json().get("result") or {}
                meta = res.get("meta") or {}
                logs = meta.get("logMessages") or []
                instr = "DCA Fill"
                for line in logs:
                    if "Instruction: OpenDca" in line:
                        instr = "Open DCA Order"
                        break
                    if "Instruction: EndAndClose" in line:
                        instr = "Close DCA Order"
                        break
                    if "Instruction: InitiateFlashFill" in line:
                        instr = "DCA Execution Fill"
                        break

                mints_seen = []
                for b in meta.get("preTokenBalances") or []:
                    mint = b.get("mint") or ""
                    if mint and mint not in mints_seen:
                        mints_seen.append(mint)

                readable_mints = [self.SOLANA_MINTS.get(m, m[:6] + "..") for m in mints_seen[:3]]
                bt = res.get("blockTime") or s.get("blockTime") or 0
                date_str = datetime.fromtimestamp(int(bt), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if bt else "N/A"
                events.append({
                    "signature": sig,
                    "instruction": instr,
                    "tokens": readable_mints,
                    "date": date_str,
                    "explorer_url": f"https://solscan.io/tx/{sig}",
                })
            except Exception:
                continue

        return events

    def scan_liquidity_flows(self, force_refresh: bool = False) -> Dict[str, Any]:
        """Aggregates macro stablecoins, Tether Treasury, and Jupiter DCA signals."""
        cache_file = self.cache_dir / "liquidity_flows_cache.json"
        if not force_refresh:
            cached = self._get_cached(cache_file)
            if cached:
                return cached

        stables = self.fetch_stablecoin_flows()
        treasury = self.fetch_tether_treasury_txs()
        dca_events = self.fetch_jupiter_dca_activity()

        result = {
            "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "stablecoin_macro": stables,
            "tether_treasury_txs": treasury,
            "jupiter_dca_events": dca_events,
        }
        self._save_cache(cache_file, result)
        return result


def format_liquidity_telegram_lines(flow_data: Optional[Dict[str, Any]]) -> List[str]:
    """Formats concise HTML summary lines for Telegram daily heartbeat."""
    if not flow_data:
        return []
    macro = flow_data.get("stablecoin_macro") or {}
    if not macro:
        return []
    n24 = macro.get("net_24h_usd", 0.0) / 1e6
    n7d = macro.get("net_7d_usd", 0.0) / 1e6
    out = [
        "💵 <b>Ликвидность (Стейблкоины / Tether):</b>",
        f"  • Режим: <b>{macro.get('regime', 'UNKNOWN')}</b> (24ч: <code>{n24:+.1f}M</code> | 7д: <code>{n7d:+.1f}M</code>)",
    ]
    for tx in (flow_data.get("tether_treasury_txs") or [])[:2]:
        out.append(f"  • Tether Treasury: <code>${tx['amount_usd'] / 1e6:.1f}M</code> -> <i>{tx['action']}</i>")
    out.append("")
    return out


def run_liquidity_scan(force_refresh: bool = False) -> None:
    """CLI runner for macro stablecoin liquidity, Tether Treasury, and Jupiter DCA."""
    print("\n" + "=" * 70)
    print("💵 [LIQUIDITY FLOWS] ЭМИССИЯ СТЕЙБЛКОИНОВ, TETHER TREASURY И JUPITER DCA")
    print("=" * 70)

    scout = LiquidityFlowScout()
    data = scout.scan_liquidity_flows(force_refresh=force_refresh)
    macro = data.get("stablecoin_macro") or {}
    treasury = data.get("tether_treasury_txs") or []
    dca = data.get("jupiter_dca_events") or []

    n24 = macro.get("net_24h_usd", 0.0) / 1e6
    n7d = macro.get("net_7d_usd", 0.0) / 1e6
    print(f"[+] Макро-режим ликвидности: {macro.get('regime', 'UNKNOWN')} | 24ч: {n24:+.1f}M | 7д: {n7d:+.1f}M")
    for a in macro.get("assets", []):
        print(f"   • {a['symbol']:<6}: ${a['supply_usd'] / 1e9:.2f}B (24ч: {a['delta_24h_usd'] / 1e6:+.1f}M | 7д: {a['delta_7d_usd'] / 1e6:+.1f}M)")

    print("\n" + "-" * 70)
    print("🏦 КРУПНЫЕ ДВИЖЕНИЯ TETHER TREASURY (> $1M ETHEREUM):")
    if treasury:
        for tx in treasury[:5]:
            print(f"   • [{tx['date']}] ${tx['amount_usd'] / 1e6:.2f}M USDT -> {tx['action']}")
            print(f"     Tx: {tx['explorer_url']}")
    else:
        print("   • Крупных транзакций > $1M в последних блоках не зафиксировано.")

    print("\n" + "-" * 70)
    print("🔄 ПОСЛЕДНИЕ ИСПОЛНЕНИЯ JUPITER DCA (SOLANA RPC):")
    if dca:
        for ev in dca:
            toks = ", ".join(ev.get("tokens") or []) or "N/A"
            print(f"   • [{ev['date']}] {ev['instruction']} | Токены: {toks}")
            print(f"     Tx: {ev['explorer_url']}")
    else:
        print("   • Не удалось получить свежие DCA-транзакции с публичного RPC.")
    print("=" * 70)
