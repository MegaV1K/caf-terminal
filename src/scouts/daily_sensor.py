"""
Daily Anomaly Sensor for CAF-Terminal.
Lightweight, rapid signal scanner: 0 LLM calls, zero Gemini API usage.
Monitors 24h market dynamics: flash TVL spikes, volume turnover explosions,
and daily fee surges. Alerts via Telegram only when true anomalies occur.
"""

from typing import Any, Dict, List
from src.scouts.defillama import DefiLlamaScout
from src.scouts.coingecko import CoinGeckoScout
from src.notifications.telegram import notify_daily_flash


class DailySensor:
    """Scans on-chain and market data for 24h flash anomalies."""

    FLASH_TVL_1D_THRESHOLD = 25.0       # 25% 1-day TVL surge
    MIN_TVL = 2_000_000                 # Proof of real capital ($2M+)
    FLASH_TURNOVER_RATIO = 0.50         # 24h volume > 50% of market cap
    MIN_SURGE_FEES = 20_000             # $20k+ daily fees for small caps

    def __init__(self):
        self.llama = DefiLlamaScout()
        self.coingecko = CoinGeckoScout()

    def scan(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Executes daily fast scan.
        Returns list of detected 24h flash anomalies.
        """
        anomalies: List[Dict[str, Any]] = []
        seen_symbols = set()

        # 1. DefiLlama: 24h TVL spikes & 24h fee surges
        protocols = self.llama.fetch_protocols(force_refresh=force_refresh)
        fees_data = self.llama.fetch_fees_and_revenue(force_refresh=force_refresh)

        fees_by_id = {}
        for p in fees_data.get("protocols", []):
            if p.get("defillamaId"):
                fees_by_id[str(p["defillamaId"])] = p

        for p in protocols:
            tvl = p.get("tvl") or 0
            c1d = p.get("change_1d") or 0
            mcap = p.get("mcap") or 0
            symbol = (p.get("symbol") or "").upper()
            name = p.get("name", "")

            if tvl < self.MIN_TVL:
                continue

            # Check 1: 24h TVL Flash Spike (> +25% in 24 hours)
            if c1d >= self.FLASH_TVL_1D_THRESHOLD:
                seen_symbols.add(symbol)
                anomalies.append({
                    "name": name,
                    "symbol": symbol,
                    "category": p.get("category", "DeFi"),
                    "tvl": tvl,
                    "reason": "Суточный взлёт TVL",
                    "metric_str": f"+{c1d:.1f}% за 24ч (TVL: ${tvl:,.0f})",
                    "severity": "HIGH" if c1d > 50 else "MEDIUM",
                })
                continue

            # Check 2: 24h Revenue/Fee Flash Surge
            proto_id = str(p.get("id") or "")
            fee_info = fees_by_id.get(proto_id, {})
            fees_24h = fee_info.get("total24h") or 0
            if fees_24h >= self.MIN_SURGE_FEES and tvl > 0:
                fee_tvl = fees_24h / tvl
                if fee_tvl >= 0.01:  # 1%+ of total TVL generated in fees in a single day
                    seen_symbols.add(symbol)
                    anomalies.append({
                        "name": name,
                        "symbol": symbol,
                        "category": p.get("category", "DeFi"),
                        "tvl": tvl,
                        "reason": "Всплеск комиссий",
                        "metric_str": f"${fees_24h:,.0f}/день ({fee_tvl*100:.1f}% от TVL)",
                        "severity": "HIGH",
                    })

        # 2. CoinGecko: 24h Volume Turnover Anomalies
        markets = self.coingecko.fetch_markets(pages=2, force_refresh=force_refresh)
        for m in markets:
            sym = (m.get("symbol") or "").upper()
            if sym in seen_symbols:
                continue

            vol = m.get("total_volume") or 0
            mcap = m.get("market_cap") or 0
            if mcap > 0 and vol > 1_000_000:
                turnover = vol / mcap
                if turnover >= self.FLASH_TURNOVER_RATIO:
                    c24h = m.get("price_change_percentage_24h") or 0
                    sign = "+" if c24h > 0 else ""
                    anomalies.append({
                        "name": m.get("name", sym),
                        "symbol": sym,
                        "category": "Рыночный оборот",
                        "tvl": None,
                        "reason": "Аномальный оборот объёма",
                        "metric_str": f"{turnover:.2f}x от MCap (Цена: {sign}{c24h:.1f}%)",
                        "severity": "MEDIUM",
                    })

        return anomalies

    def check_buy_zones(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Monitors active portfolio assets with Dry Powder to detect if current prices
        have pulled back into designated Buy Zones.
        Enforces HardInflationGate and PriceTrendGate before generating buy signals.
        """
        from src.database.registry import CAFRegistry
        from src.scoring.valuation import ValuationEngine
        from src.risk.inflation_gate import HardInflationGate
        from src.risk.trend_gate import PriceTrendGate

        reg = CAFRegistry()
        active = reg.get_active_portfolio()
        if not active:
            return []

        inflation_gate = HardInflationGate()
        trend_gate = PriceTrendGate()

        # Known inflationary bleed assets (emissions > real fees)
        known_financials = {
            "AKT": {"emissions": 33_500_000, "fees": 2_700_000, "circ": 77.0},
            "RENDER": {"emissions": 20_000_000, "fees": 4_500_000, "circ": 72.0},
        }

        markets = self.coingecko.fetch_markets(pages=4, force_refresh=force_refresh)
        price_by_sym = {m["symbol"].upper(): m.get("current_price") for m in markets if m.get("symbol")}

        triggers: List[Dict[str, Any]] = []
        for a in active:
            sym = a["symbol"].upper()
            live_price = price_by_sym.get(sym)
            if not live_price:
                continue

            # Gate 0: Watchlist or zero-allocation assets NEVER qualify for Buy Zones
            if a.get("tier") == "Watch" or a.get("target_weight", 0.0) <= 0.0 or a.get("status") == "Watch":
                continue

            # Gate 1: Hard Inflation Gate - ban assets suffering from structural dilution bleed
            if sym in known_financials:
                fin = known_financials[sym]
                audit = inflation_gate.audit_asset_inflation(
                    symbol=sym,
                    name=a["name"],
                    annual_emissions_usd=fin["emissions"],
                    annual_fees_burned_usd=fin["fees"],
                    circulating_pct=fin.get("circ", 100.0),
                )
                if not audit["is_qualified_for_long"]:
                    continue

            # Gate 2: Real Exchange 200 EMA / 200 SMA Price Trend Gate
            # Replaces fictitious bench_price * 0.95 with real daily exchange candlestick calculation
            sc = ValuationEngine.ASSET_PRICE_SCENARIOS.get(sym)
            if not sc:
                continue
            bench_price = sc["current"]
            pullback_pct = ((live_price - bench_price) / bench_price) * 100.0

            trend_tech = trend_gate.calculate_technical_trend(sym, live_price)
            if trend_tech["has_real_candles"]:
                real_ema_200 = trend_tech["ema_200"]
                trend_eval = trend_gate.evaluate_trend(
                    symbol=sym,
                    current_price=live_price,
                    ema_200=real_ema_200,
                )
                if not trend_eval["is_uptrend"]:
                    continue
            else:
                # Conservative fallback if insufficient candle history exists
                if sym == "GEOD" or pullback_pct <= -30.0:
                    continue

            vr = ValuationEngine.evaluate_entry(
                symbol=sym,
                name=a["name"],
                tier=a["tier"],
                cluster=a.get("cluster") or a.get("sector") or "",
                fundamental_score=a["score"] or 70.0,
                target_weight=a.get("target_weight") or 0.0,
            )

            # Check if asset has tactical dry powder and price reached pullback zone
            if vr.dry_powder_weight > 0 and sc:
                if pullback_pct <= -5.0:  # Pulled back >= 5% into accumulation zone
                    triggers.append({
                        "symbol": sym,
                        "name": a["name"],
                        "current_price": live_price,
                        "benchmark_price": bench_price,
                        "pullback_pct": round(pullback_pct, 1),
                        "dry_powder": vr.dry_powder_weight,
                        "target_weight": vr.target_weight,
                        "buy_zone": vr.buy_zones[0] if vr.buy_zones else "—",
                        "signal": vr.entry_signal,
                    })

        return triggers

    def check_options_pinning(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Monitors live Deribit options markets for ETH and BTC to detect if current spot price
        is approaching major institutional Open Interest pinning zones (within 3.5%).
        """
        from src.scouts.deribit import DeribitScout
        scout = DeribitScout()
        pinning_alerts: List[Dict[str, Any]] = []

        for curr in ["ETH", "BTC"]:
            try:
                clusters = scout.get_top_oi_clusters(currency=curr, min_oi=100.0, top_n=10, force_refresh=force_refresh)
                idx_price = scout.get_index_price(currency=curr)
                if not idx_price or not clusters:
                    continue

                for c in clusters:
                    pin = c.get("break_even_pinning_level") or 0.0
                    oi = c.get("open_interest") or 0.0
                    if pin <= 0:
                        continue

                    dist_pct = abs(idx_price - pin) / idx_price * 100.0
                    # Proximity trigger: spot is within 3.5% of major institutional pinning barrier
                    if dist_pct <= 3.5:
                        pinning_alerts.append({
                            "asset": curr,
                            "instrument": c["instrument"],
                            "spot_price": round(idx_price, 2),
                            "pinning_level": round(pin, 2),
                            "distance_pct": round(dist_pct, 1),
                            "open_interest": round(oi, 1),
                            "option_type": c["type"],
                            "reaction": c["expected_market_reaction"],
                            "hedge_flow": c["forced_market_maker_flow"],
                            "alert_text": (
                                f"{curr} (${idx_price:,.2f}) в {dist_pct:.1f}% от Pinning ${pin:,.2f} "
                                f"[{c['instrument']}, OI: {oi:,.0f}]. {c['expected_market_reaction']}"
                            ),
                        })
            except Exception as e:
                print(f"[Warning] Options pinning check failed for {curr}: {e}")

        return pinning_alerts


def run_daily_sensor(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """Runs daily sensor and outputs clean report with optional Telegram notification."""
    print("\n" + "=" * 70)
    print("⚡ ДНЕВНОЙ СЕНСОР: ЭКСПРЕСС-ПОИСК СУТОЧНЫХ АНОМАЛИЙ И ЗОН ДОБОРА")
    print("=" * 70)
    print("Критерии: 24h TVL > +25%, аномальный оборот объёма > 0.5x, всплеск сборов")
    print("Мониторинг портфеля: проверка входа цен в зоны добора (Buy Zones)")
    print("Деривативы: мониторинг приближения цен к институциональным Pinning уровням Deribit")
    print("Затраты LLM / API Gemini: 0 (бесплатный сбор ончейн-данных)")
    print("-" * 70)

    sensor = DailySensor()
    anomalies = sensor.scan(force_refresh=force_refresh)
    buy_triggers = sensor.check_buy_zones(force_refresh=force_refresh)
    pinning_alerts = sensor.check_options_pinning(force_refresh=force_refresh)

    # 4. News & Market Sentiment Audit (CryptoPanic + Alternative.me Fear & Greed)
    sentiment_data = None
    try:
        from src.scouts.news_sentiment import NewsSentimentScout
        ns = NewsSentimentScout()
        portfolio_symbols = [b["symbol"] for b in buy_triggers] if buy_triggers else ["BTC", "ETH", "SOL", "HYPE"]
        sentiment_data = ns.audit_portfolio_sentiment(portfolio_symbols=portfolio_symbols, force_refresh=force_refresh)
    except Exception as e:
        print(f"[Warning] Sentiment check notice: {e}")

    if sentiment_data:
        fng = sentiment_data.get("fear_and_greed", {})
        print("\n" + "-" * 70)
        print(f"🌡️ РЫНОЧНЫЙ СЕНТИМЕНТ & ПАНИК-ФОН:")
        print(f"  • Индекс страха и жадности: {fng.get('value', 50)}/100 ({fng.get('classification', 'Neutral')}) | Среднее 7д: {fng.get('historical_7d_avg', 50.0)}")
        if sentiment_data.get("alerts"):
            print("  • Срочные новости / паник-сигналы портфеля:")
            for al in sentiment_data["alerts"][:3]:
                toks = ", ".join(al.get("currencies", []))
                print(f"    - [{al['type']}] ({toks}): {al['title']}")
        else:
            print("  • Критических паник-сигналов по активам портфеля не зафиксировано.")

    if pinning_alerts:
        print("\n" + "-" * 70)
        print("🎯 СИГНАЛЫ ДЕРИВАТИВОВ: ПРИБЛИЖЕНИЕ К УРОВНЯМ PINNING (DERIBIT):")
        print("-" * 70)
        for pa in pinning_alerts:
            print(f"  • [{pa['asset']}] Спот ${pa['spot_price']:,.2f} в {pa['distance_pct']:.1f}% от {pa['instrument']} (Pinning: ${pa['pinning_level']:,.2f})")
            print(f"    ➔ {pa['reaction']} (OI: {pa['open_interest']:,.0f} {pa['asset']})")

    # 5. Custodian PR Watcher (BitGo, Coinbase SDK, Fireblocks pre-listing signals)
    custodian_signals = []
    try:
        from src.scouts.custodian_watcher import CustodianWatcher
        cw = CustodianWatcher()
        c_res = cw.scan_all_custodians(force_refresh=force_refresh)
        custodian_signals = c_res.get("signals", [])
    except Exception as e:
        print(f"[Warning] Custodian PR check notice: {e}")

    if custodian_signals:
        print("\n" + "-" * 70)
        print("🔍 СИГНАЛЫ ПРЕДЛИСТИНГА (CUSTODIAN GITHUB WATCHER):")
        print("-" * 70)
        for cs in custodian_signals[:3]:
            print(f"  • [{cs['custodian']}] Токен {cs['asset_detected']} ({cs['status']}, {cs['confidence_pct']:.0f}%): {cs['pr_title']}")

    # 6. Market Maker Onchain Tracker (Wintermute, DWF Labs token flows)
    mm_signals = []
    try:
        from src.scouts.mm_tracker import MMTracker
        mm = MMTracker()
        mm_res = mm.scan_all_mms(force_refresh=force_refresh, limit_per_wallet=5)
        mm_signals = mm_res.get("transfers", [])
    except Exception as e:
        print(f"[Warning] MM onchain tracker notice: {e}")

    if mm_signals:
        print("\n" + "-" * 70)
        print("🏦 СИГНАЛЫ МАРКЕТМЕЙКЕРОВ (WINTERMUTE / DWF LABS):")
        print("-" * 70)
        for ms in mm_signals[:3]:
            amt = ms.get("amount", 0.0)
            amt_str = f"{amt:,.1f}" if amt < 1_000_000 else f"{amt / 1_000_000:.2f}M"
            print(f"  • [{ms['mm_name']}] {ms['symbol']} ({amt_str} токенов): {ms['direction']} | {ms.get('portfolio_context', 'Radar')}")

    # 7. DexScreener Liquidity & Holder Concentration Audit
    dex_signals = []
    try:
        from src.scouts.dex_scout import DexBubbleScout
        ds = DexBubbleScout()
        candidates = [cs["asset_detected"] for cs in custodian_signals[:2] if cs.get("asset_detected")]
        targets = list(dict.fromkeys(candidates + ["HYPE", "AAVE", "PENDLE"]))
        dex_res = ds.scan_signals(targets=targets, force_refresh=force_refresh)
        dex_signals = dex_res.get("signals", [])
    except Exception as e:
        print(f"[Warning] DexScreener audit notice: {e}")

    if dex_signals:
        print("\n" + "-" * 70)
        print("💧 АУДИТ DEX-ЛИКВИДНОСТИ И ХОЛДЕРОВ (DEXSCREENER / BUBBLEMAPS):")
        print("-" * 70)
        for dx in dex_signals[:3]:
            ha = dx.get("holder_audit") or {}
            print(f"  • [{dx['symbol']} @ {dx['chain_id']}] Ликв: ${dx['liquidity_usd']:,.0f} | 24h Объем: ${dx['volume_24h']:,.0f} | Риск конц.: {ha.get('concentration_risk', 'UNKNOWN')}")

    # 8. Macro Stablecoin, Tether Treasury & Jupiter DCA Liquidity Flow
    liquidity_flow = None
    try:
        from src.scouts.liquidity_flow import LiquidityFlowScout
        liquidity_flow = LiquidityFlowScout().scan_liquidity_flows(force_refresh=force_refresh)
        m = liquidity_flow.get("stablecoin_macro") or {}
        print(f"\n💵 ЛИКВИДНОСТЬ (USDT/USDC): {m.get('regime', 'UNKNOWN')} | 24ч: {m.get('net_24h_usd', 0)/1e6:+.1f}M | 7д: {m.get('net_7d_usd', 0)/1e6:+.1f}M")
    except Exception as e:
        print(f"[Warning] Liquidity flow notice: {e}")

    print("\n" + "=" * 70)
    print("[Telegram] Отправка ежедневного отчёта...")
    try:
        from src.notifications.telegram import notify_daily_heartbeat
        notify_daily_heartbeat(
            anomalies, buy_triggers, options_alerts=pinning_alerts, sentiment=sentiment_data,
            custodian_signals=custodian_signals, mm_signals=mm_signals, dex_signals=dex_signals,
            liquidity_flow=liquidity_flow,
        )
        print("[OK] Ежедневный отчёт успешно доставлен в Telegram.")
    except Exception as e:
        print(f"[!] Ошибка отправки: {e}")
    print("=" * 70)

    return anomalies
