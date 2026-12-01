"""
DexScreener & Bubblemaps Onchain Liquidity and Holder Concentration Scout.

1. Uses DexScreener public REST API (free, no key) to measure live DEX liquidity,
   24h volume/liquidity ratio, buy/sell balance, FDV, and boosted token profiles.
2. Uses Bubblemaps Data API v0 (when BUBBLEMAPS_API_KEY is configured) to inspect
   wallet clusters/bundles, fresh wallets, and adjusted top-10 supply.
3. Falls back to free Blockscout v2 Token Holders API (Ethereum, Optimism) when
   Bubblemaps Pro API key is absent or returns 401/402, plus Bubblemaps UI links.
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests

from config import (
    BUBBLEMAPS_API_KEY,
    BUBBLEMAPS_API_URL,
    CACHE_DIR,
    DEXSCREENER_BASE_URL,
)


class DexBubbleScout:
    """Monitors DEX liquidity depth and token holder cluster concentration."""

    # Verified Blockscout v2 instances without Cloudflare blocking
    BLOCKSCOUT_V2_CHAINS = {
        "ethereum": "https://eth.blockscout.com/api/v2",
        "eth": "https://eth.blockscout.com/api/v2",
        "optimism": "https://optimism.blockscout.com/api/v2",
    }

    # DexScreener chainId -> Bubblemaps chain slug mapping
    BM_CHAIN_MAP = {
        "ethereum": "eth",
        "bsc": "bsc",
        "polygon": "poly",
        "arbitrum": "arbi",
        "optimism": "opti",
        "avalanche": "avax",
        "base": "base",
        "solana": "sol",
        "sonic": "sonic",
        "ton": "ton",
    }

    MIN_LIQUIDITY_USD = 1_000.0
    SAFE_LIQUIDITY_USD = 50_000.0

    def __init__(self, cache_ttl: int = 3600, cache_dir: Optional[Path] = None):
        self.cache_ttl = cache_ttl
        self.cache_dir = cache_dir or CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.bm_key = BUBBLEMAPS_API_KEY
        self.headers = {"User-Agent": "CAF-Terminal/2.5.0"}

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

    @staticmethod
    def _normalize_pair(raw: Dict[str, Any]) -> Dict[str, Any]:
        """Normalizes a DexScreener Pair object into flat metrics."""
        base = raw.get("baseToken") or {}
        quote = raw.get("quoteToken") or {}
        liq = float((raw.get("liquidity") or {}).get("usd") or 0.0)
        vol_24h = float((raw.get("volume") or {}).get("h24") or 0.0)
        txns_24h = (raw.get("txns") or {}).get("h24") or {}
        buys = int(txns_24h.get("buys") or 0)
        sells = int(txns_24h.get("sells") or 0)
        price_change_24h = float((raw.get("priceChange") or {}).get("h24") or 0.0)

        try:
            price_usd = float(raw.get("priceUsd") or 0.0)
        except (TypeError, ValueError):
            price_usd = 0.0

        vol_liq_ratio = round(vol_24h / liq, 2) if liq > 0 else 0.0
        buy_sell_ratio = round(buys / max(1, sells), 2) if (buys + sells) > 0 else 1.0

        return {
            "chain_id": (raw.get("chainId") or "").lower(),
            "dex_id": raw.get("dexId") or "",
            "symbol": (base.get("symbol") or "").upper(),
            "name": base.get("name") or "",
            "token_address": base.get("address") or "",
            "quote_symbol": (quote.get("symbol") or "").upper(),
            "pair_address": raw.get("pairAddress") or "",
            "price_usd": price_usd,
            "liquidity_usd": liq,
            "volume_24h": vol_24h,
            "vol_liq_ratio": vol_liq_ratio,
            "buys_24h": buys,
            "sells_24h": sells,
            "buy_sell_ratio": buy_sell_ratio,
            "price_change_24h": price_change_24h,
            "fdv": float(raw.get("fdv") or 0.0),
            "market_cap": float(raw.get("marketCap") or 0.0),
            "boosts_active": int((raw.get("boosts") or {}).get("active") or 0),
            "url": raw.get("url") or "",
        }

    @classmethod
    def _filter_and_sort_pairs(cls, raw_pairs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normalizes pairs, removes dust and spoofed pools, and sorts by 24h volume."""
        normalized = [cls._normalize_pair(p) for p in raw_pairs]
        cleaned = []
        for p in normalized:
            if p["liquidity_usd"] < cls.MIN_LIQUIDITY_USD:
                continue
            # Reject spoofed ghost pools inflating TVL with near-zero trading volume
            if p["liquidity_usd"] > 1_000_000.0 and p["volume_24h"] < 1_000.0:
                continue
            if p["liquidity_usd"] > 10_000_000.0 and p["vol_liq_ratio"] < 0.001:
                continue
            cleaned.append(p)
        cleaned.sort(key=lambda x: (x["volume_24h"], x["liquidity_usd"]), reverse=True)
        return cleaned

    def search_pairs(self, query: str) -> List[Dict[str, Any]]:
        """Searches DexScreener pairs by ticker or contract address."""
        url = f"{DEXSCREENER_BASE_URL}/latest/dex/search"
        try:
            res = requests.get(url, params={"q": query}, headers=self.headers, timeout=10)
            if res.status_code != 200:
                return []
            raw_pairs = res.json().get("pairs") or []
        except Exception:
            return []

        return self._filter_and_sort_pairs(raw_pairs)

    def get_token_pairs(self, chain_id: str, token_address: str) -> List[Dict[str, Any]]:
        """Fetches pools for an exact chainId and tokenAddress from DexScreener."""
        url = f"{DEXSCREENER_BASE_URL}/tokens/v1/{chain_id}/{token_address}"
        try:
            res = requests.get(url, headers=self.headers, timeout=10)
            if res.status_code != 200:
                return []
            data = res.json()
            raw_pairs = data if isinstance(data, list) else data.get("pairs") or []
        except Exception:
            return []

        return self._filter_and_sort_pairs(raw_pairs)

    def fetch_boosted_tokens(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Fetches latest boosted tokens on DexScreener (paid visibility alerts)."""
        url = f"{DEXSCREENER_BASE_URL}/token-boosts/latest/v1"
        try:
            res = requests.get(url, headers=self.headers, timeout=10)
            if res.status_code != 200:
                return []
            items = res.json() or []
            return [
                {
                    "chain_id": (i.get("chainId") or "").lower(),
                    "token_address": i.get("tokenAddress") or "",
                    "total_amount": i.get("totalAmount") or 0,
                    "url": i.get("url") or "",
                }
                for i in items[:limit]
            ]
        except Exception:
            return []

    def _fetch_bubblemaps_pro(self, bm_chain: str, token_address: str) -> Optional[Dict[str, Any]]:
        """Calls Bubblemaps Data API v0 when BUBBLEMAPS_API_KEY is configured."""
        if not self.bm_key or not bm_chain or not token_address:
            return None
        url = f"{BUBBLEMAPS_API_URL}/tokens/metrics/{bm_chain}/{token_address}"
        headers = {**self.headers, "X-ApiKey": self.bm_key}
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code != 200:
                return None
            data = res.json()
            stats = data.get("supply_stats") or {}
            scores = data.get("scores") or {}
            bundles_pct = round(float(stats.get("bundles") or 0.0) * 100.0, 2)
            top10_pct = round(float(stats.get("top_10_adjusted") or 0.0) * 100.0, 2)
            fresh_pct = round(float(stats.get("fresh_wallets") or 0.0) * 100.0, 2)
            risk = "HIGH" if (bundles_pct >= 15.0 or top10_pct >= 50.0) else ("MEDIUM" if top10_pct >= 25.0 else "LOW")
            return {
                "source": "Bubblemaps Pro API",
                "bundles_pct": bundles_pct,
                "top_10_adjusted_pct": top10_pct,
                "fresh_wallets_pct": fresh_pct,
                "cexs_pct": round(float(stats.get("cexs") or 0.0) * 100.0, 2),
                "dexs_pct": round(float(stats.get("dexs") or 0.0) * 100.0, 2),
                "decentralization_score": scores.get("decentralization"),
                "concentration_risk": risk,
            }
        except Exception:
            return None

    def _fetch_blockscout_holders(self, chain_id: str, token_address: str) -> Optional[Dict[str, Any]]:
        """Free fallback using Blockscout v2 Token Holders API (Ethereum & Optimism)."""
        base_url = self.BLOCKSCOUT_V2_CHAINS.get(chain_id.lower())
        if not base_url or not token_address:
            return None

        try:
            info_res = requests.get(f"{base_url}/tokens/{token_address}", headers=self.headers, timeout=8)
            hold_res = requests.get(f"{base_url}/tokens/{token_address}/holders", headers=self.headers, timeout=8)
            if info_res.status_code != 200 or hold_res.status_code != 200:
                return None

            info = info_res.json()
            total_supply_raw = float(info.get("total_supply") or 0.0)
            holders_count = int(info.get("holders_count") or 0)
            items = (hold_res.json().get("items") or [])[:10]
            if total_supply_raw <= 0 or not items:
                return None

            top10_total = 0.0
            top10_eoa = 0.0
            top10_contract = 0.0
            for item in items:
                val = float(item.get("value") or 0.0)
                pct = (val / total_supply_raw) * 100.0
                top10_total += pct
                addr_meta = item.get("address") or {}
                if addr_meta.get("is_contract"):
                    top10_contract += pct
                else:
                    top10_eoa += pct

            top10_total = round(top10_total, 2)
            top10_eoa = round(top10_eoa, 2)
            top10_contract = round(top10_contract, 2)
            risk = "HIGH" if top10_eoa >= 50.0 else ("MEDIUM" if top10_eoa >= 25.0 else "LOW")

            return {
                "source": "Blockscout v2 Holders (Free Fallback)",
                "holders_count": holders_count,
                "top_10_total_pct": top10_total,
                "top_10_eoa_pct": top10_eoa,
                "top_10_contract_pct": top10_contract,
                "concentration_risk": risk,
            }
        except Exception:
            return None

    def audit_holder_distribution(self, chain_id: str, token_address: str) -> Dict[str, Any]:
        """Audits holder concentration via Bubblemaps Pro API or free Blockscout fallback."""
        bm_chain = self.BM_CHAIN_MAP.get(chain_id.lower(), chain_id.lower())
        bm_url = f"https://app.bubblemaps.io/{bm_chain}/token/{token_address}" if token_address else ""

        pro_res = self._fetch_bubblemaps_pro(bm_chain, token_address)
        if pro_res:
            pro_res["bubblemaps_url"] = bm_url
            return pro_res

        bs_res = self._fetch_blockscout_holders(chain_id, token_address)
        if bs_res:
            bs_res["bubblemaps_url"] = bm_url
            return bs_res

        return {
            "source": "Unverified (Requires BUBBLEMAPS_API_KEY for non-ETH/OP chains)",
            "concentration_risk": "UNKNOWN",
            "bubblemaps_url": bm_url,
        }

    def audit_token(self, symbol_or_address: str, chain_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Finds top DEX pair on DexScreener and runs holder concentration audit."""
        query = symbol_or_address.strip()
        if not query:
            return None

        if chain_id and query.startswith("0x"):
            pairs = self.get_token_pairs(chain_id, query)
        else:
            pairs = self.search_pairs(query)

        if not pairs:
            return None

        # When searching by ticker, require exact symbol match to avoid false token matches
        if not query.startswith("0x"):
            pairs = [p for p in pairs if p["symbol"] == query.upper()]
            if not pairs:
                return None

        top_pair = pairs[0]
        holder_audit = self.audit_holder_distribution(top_pair["chain_id"], top_pair["token_address"])

        is_liquid = top_pair["liquidity_usd"] >= self.SAFE_LIQUIDITY_USD
        return {
            **top_pair,
            "is_liquid": is_liquid,
            "slippage_warning": not is_liquid,
            "holder_audit": holder_audit,
        }

    def scan_signals(self, targets: Optional[List[str]] = None, force_refresh: bool = False) -> Dict[str, Any]:
        """Audits priority DEX tokens (core + active custodian/MM signals)."""
        cache_file = self.cache_dir / "dex_bubble_cache.json"
        if not force_refresh:
            cached = self._get_cached(cache_file)
            if cached:
                return cached

        if targets is None:
            targets = ["HYPE", "AAVE", "PENDLE", "RAY"]

        audited: List[Dict[str, Any]] = []
        for sym in targets[:6]:
            res = self.audit_token(sym)
            if res:
                audited.append(res)

        result = {
            "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "tokens_audited": len(audited),
            "bubblemaps_pro_enabled": bool(self.bm_key),
            "signals": audited,
        }
        self._save_cache(cache_file, result)
        return result


def run_dex_scan(symbol: str = "", force_refresh: bool = False) -> None:
    """CLI runner for DexScreener & Bubblemaps DEX liquidity + holder audit."""
    print("\n" + "=" * 70)
    print("💧 [DEX & BUBBLEMAPS] АУДИТ ЛИКВИДНОСТИ DEX И КОНЦЕНТРАЦИИ ХОЛДЕРОВ")
    print("=" * 70)

    scout = DexBubbleScout()
    if symbol:
        res = scout.audit_token(symbol)
        signals = [res] if res else []
    else:
        data = scout.scan_signals(force_refresh=force_refresh)
        signals = data.get("signals", [])

    if not signals:
        print("\n[!] Подходящие DEX-пулы с ликвидностью >= $1,000 не найдены.")
        print("=" * 70)
        return

    print(f"[+] Режим Bubblemaps Pro API: {'ВКЛ' if scout.bm_key else 'ВЫКЛ (бесплатный fallback Blockscout v2)'}")
    print("-" * 75)
    print(f"{'Тикер':<8} {'Сеть':<10} {'DEX':<12} {'Ликв. ($)':<13} {'Объем 24ч':<13} {'Риск конц.':<12}")
    print("-" * 75)

    for s in signals:
        ha = s.get("holder_audit") or {}
        liq_s = f"${s['liquidity_usd']:,.0f}"
        vol_s = f"${s['volume_24h']:,.0f}"
        risk = ha.get("concentration_risk", "UNKNOWN")
        print(f"{s['symbol']:<8} {s['chain_id']:<10} {s['dex_id'][:11]:<12} {liq_s:<13} {vol_s:<13} {risk:<12}")
        eoa_pct = ha.get("top_10_eoa_pct")
        if eoa_pct is not None:
            print(f"   • Холдеры ({ha.get('source')}): Топ-10 EOA = {eoa_pct:.1f}% | Контракты = {ha.get('top_10_contract_pct', 0):.1f}%")
        elif ha.get("bundles_pct") is not None:
            print(f"   • Bubblemaps Pro: Бандлы = {ha['bundles_pct']:.1f}% | Топ-10 = {ha['top_10_adjusted_pct']:.1f}%")
        else:
            print(f"   • Холдеры: {ha.get('source')}")
        print(f"   • DexScreener: {s.get('url', '')}")
        if ha.get("bubblemaps_url"):
            print(f"   • Bubblemaps:  {ha.get('bubblemaps_url')}")
        print("-" * 75)

    print("=" * 70)
