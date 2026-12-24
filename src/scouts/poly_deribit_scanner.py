"""
Deribit Options Skew <-> Polymarket Crypto Barrier Scanner.

Compares live Polymarket BTC/ETH barrier market quotes (bid/ask/spread)
against strike- and expiry-matched Deribit implied volatility using the
risk-neutral one-touch barrier probability formula (zero drift).
Logs every run to JSONL so edge persistence can be measured over time.
"""

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import requests

from config import DATA_DIR
from src.scouts.deribit import DeribitScout

GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
SNAPSHOT_FILE = DATA_DIR / "poly_deribit_snapshots.jsonl"

MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def one_touch_probability(spot: float, barrier: float, t_years: float, iv_dec: float) -> float:
    """
    Risk-neutral (drift = 0) one-touch probability that spot touches `barrier`
    before maturity `t_years`, given annualized volatility `iv_dec`.
    """
    if spot <= 0 or barrier <= 0 or t_years <= 0 or iv_dec <= 0:
        return 0.0
    if spot == barrier:
        return 1.0
    # Ensure upper/lower symmetry under log-normal Brownian motion with drift = -0.5 * sigma^2
    sig_sqrt_t = iv_dec * math.sqrt(t_years)
    ln_sb = math.log(spot / barrier)
    mu = -0.5 * (iv_dec ** 2)
    if barrier > spot:
        # Up-and-in one-touch: P(max S_t >= B)
        ln_bs = math.log(barrier / spot)
        d1 = (-ln_bs + mu * t_years) / sig_sqrt_t
        d2 = (-ln_bs - mu * t_years) / sig_sqrt_t
        prob = _norm_cdf(d1) + (barrier / spot) ** (2.0 * mu / (iv_dec ** 2)) * _norm_cdf(d2)
    else:
        # Down-and-in one-touch: P(min S_t <= B)
        d1 = (-ln_sb - mu * t_years) / sig_sqrt_t
        d2 = (-ln_sb + mu * t_years) / sig_sqrt_t
        prob = _norm_cdf(d1) + (barrier / spot) ** (2.0 * mu / (iv_dec ** 2)) * _norm_cdf(d2)
    return max(0.0, min(1.0, prob))


def parse_barrier_question(question: str, end_date_iso: str) -> Optional[Dict[str, Any]]:
    """Extracts asset, direction, barrier strike, and expiry from a Polymarket question."""
    q = question.strip()
    low = q.lower()
    asset = "BTC" if ("bitcoin" in low or " btc" in low) else ("ETH" if ("ethereum" in low or " eth" in low) else None)
    if not asset:
        return None

    m_dir = re.search(r"\b(dip to|reach|hit|above|below)\s+\$([0-9,]+(?:\.[0-9]+)?)", low)
    if not m_dir:
        return None
    verb = m_dir.group(1)
    barrier = float(m_dir.group(2).replace(",", ""))
    is_touch = verb in ("dip to", "reach", "hit")

    # Parse expiry from ISO endDate
    expiry_dt = None
    if end_date_iso:
        try:
            expiry_dt = datetime.fromisoformat(end_date_iso.replace("Z", "+00:00"))
        except ValueError:
            expiry_dt = None
    if expiry_dt is None:
        return None

    return {
        "asset": asset,
        "verb": verb,
        "is_touch": is_touch,
        "barrier": barrier,
        "expiry_dt": expiry_dt,
    }


def parse_deribit_expiry(code: str) -> Optional[datetime]:
    """Parses Deribit expiry code like '25DEC26' -> UTC 08:00 datetime."""
    m = re.match(r"^(\d{1,2})([A-Z]{3})(\d{2})$", code)
    if not m:
        return None
    day = int(m.group(1))
    mon = MONTH_MAP.get(m.group(2).lower())
    yr = 2000 + int(m.group(3))
    if not mon:
        return None
    return datetime(yr, mon, day, 8, 0, 0, tzinfo=timezone.utc)


def find_matched_iv(
    summary: List[Dict[str, Any]],
    asset: str,
    target_strike: float,
    target_expiry: datetime,
) -> Tuple[Optional[float], Optional[str]]:
    """Finds the closest Deribit option mark_iv by expiry and strike (volatility skew)."""
    pattern = re.compile(rf"^{asset}-([A-Z0-9]+)-(\d+)-([CP])$")
    best_score = float("inf")
    best_iv: Optional[float] = None
    best_inst: Optional[str] = None
    for item in summary:
        iv = float(item.get("mark_iv") or 0.0)
        if iv <= 0:
            continue
        inst = item.get("instrument_name", "")
        m = pattern.match(inst)
        if not m:
            continue
        exp_dt = parse_deribit_expiry(m.group(1))
        if not exp_dt:
            continue
        strike = float(m.group(2))
        days_diff = abs((exp_dt - target_expiry).total_seconds()) / 86400.0
        strike_rel = abs(strike - target_strike) / max(1.0, target_strike)
        score = days_diff * 0.08 + strike_rel
        if score < best_score:
            best_score = score
            best_iv = iv / 100.0
            best_inst = inst
    return best_iv, best_inst


def scan_poly_vs_deribit(
    limit: int = 200,
    fee_rate: float = 0.02,
    save_snapshot: bool = True,
) -> List[Dict[str, Any]]:
    """Runs one live comparison pass between Polymarket Gamma API and Deribit option skew."""
    now = datetime.now(timezone.utc)
    resp = requests.get(
        GAMMA_MARKETS_URL,
        params={"active": "true", "closed": "false", "limit": limit, "order": "volume24hr", "ascending": "false"},
        headers={"User-Agent": "CAF-Terminal/2.6"},
        timeout=20,
    )
    resp.raise_for_status()
    markets = resp.json()

    scout = DeribitScout(cache_ttl=120)
    spots: Dict[str, float] = {}
    summaries: Dict[str, List[Dict[str, Any]]] = {}
    for asset in ("BTC", "ETH"):
        spots[asset] = scout.get_index_price(asset)
        summaries[asset] = scout.fetch_book_summary(asset, kind="option", force_refresh=False)

    results: List[Dict[str, Any]] = []
    for m in markets:
        q = m.get("question") or ""
        parsed = parse_barrier_question(q, m.get("endDate") or "")
        if not parsed or not parsed["is_touch"]:
            continue
        asset = parsed["asset"]
        spot = spots.get(asset, 0.0)
        summary = summaries.get(asset, [])
        if spot <= 0 or not summary:
            continue

        t_years = (parsed["expiry_dt"] - now).total_seconds() / (365.0 * 86400.0)
        if t_years <= 0.0005:
            continue

        iv_dec, matched_inst = find_matched_iv(summary, asset, parsed["barrier"], parsed["expiry_dt"])
        atm_iv_dec, atm_inst = find_matched_iv(summary, asset, spot, parsed["expiry_dt"])
        if not iv_dec or not atm_iv_dec:
            continue

        bid = float(m.get("bestBid") or 0.0)
        ask = float(m.get("bestAsk") or 0.0)
        # Filter out already-resolved or near-certain one-touch markets
        if ask <= 0.01 or ask >= 0.99 or bid >= 0.99:
            continue

        fair_p_skew = one_touch_probability(spot, parsed["barrier"], t_years, iv_dec)
        fair_p_atm = one_touch_probability(spot, parsed["barrier"], t_years, atm_iv_dec)

        yes_fee = fee_rate * ask * (1.0 - ask)
        no_ask = (1.0 - bid) if bid > 0 else 1.0
        no_fee = fee_rate * no_ask * (1.0 - no_ask)

        edge_yes = round((fair_p_skew - ask - yes_fee) * 100.0, 2)
        edge_no = round(((1.0 - fair_p_skew) - no_ask - no_fee) * 100.0, 2)
        edge_atm_yes = round((fair_p_atm - ask - yes_fee) * 100.0, 2)
        edge_atm_no = round(((1.0 - fair_p_atm) - no_ask - no_fee) * 100.0, 2)

        best_side = "BUY_YES" if edge_yes >= edge_no else "BUY_NO"
        best_edge = max(edge_yes, edge_no)
        atm_edge = edge_atm_yes if best_side == "BUY_YES" else edge_atm_no

        results.append({
            "ts": now.isoformat(),
            "asset": asset,
            "spot": round(spot, 2),
            "barrier": parsed["barrier"],
            "expiry": parsed["expiry_dt"].strftime("%Y-%m-%d"),
            "days_left": round(t_years * 365.0, 2),
            "matched_option": matched_inst,
            "matched_iv_pct": round(iv_dec * 100.0, 1),
            "atm_option": atm_inst,
            "atm_iv_pct": round(atm_iv_dec * 100.0, 1),
            "fair_yes_pct": round(fair_p_skew * 100.0, 2),
            "fair_atm_pct": round(fair_p_atm * 100.0, 2),
            "poly_bid": bid,
            "poly_ask": ask,
            "vol_24h": round(float(m.get("volume24hr") or 0.0), 0),
            "liq_usd": round(float(m.get("liquidityNum") or m.get("liquidity") or 0.0), 0),
            "best_side": best_side,
            "net_edge_pct": best_edge,
            "atm_edge_pct": atm_edge,
            "question": q,
        })

    results.sort(key=lambda x: x["net_edge_pct"], reverse=True)

    if save_snapshot and results:
        SNAPSHOT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with SNAPSHOT_FILE.open("a", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    return results


if __name__ == "__main__":
    rows = scan_poly_vs_deribit()
    print(f"Found {len(rows)} active unresolved BTC/ETH one-touch barrier markets on Polymarket.")
    print("-" * 116)
    print(f"{'Asset':<5} {'Barrier':<9} {'Days':<5} {'SkewIV':<7} {'AtmIV':<6} {'FairSk':<7} {'FairAT':<7} {'Ask':<6} {'Side':<8} {'SkEdge':<8} {'AtEdge':<8} Question")
    print("-" * 116)
    for r in rows[:20]:
        print(
            f"{r['asset']:<5} ${r['barrier']:<8,.0f} {r['days_left']:<5.1f} {r['matched_iv_pct']:<7.1f} "
            f"{r['atm_iv_pct']:<6.1f} {r['fair_yes_pct']:<7.1f} {r['fair_atm_pct']:<7.1f} {r['poly_ask']:<6.3f} "
            f"{r['best_side']:<8} {r['net_edge_pct']:+7.2f}% {r['atm_edge_pct']:+7.2f}% {r['question'][:36]}"
        )
