import argparse
import sys
from pathlib import Path

# Ensure UTF-8 output on Windows terminal
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from src.scouts.defillama import DefiLlamaScout
from src.scouts.coingecko import CoinGeckoScout
from src.scoring.caf_scorer import CAFScorer
from src.reports.report_generator import ReportGenerator
from src.ai.llm_agent import LLMAgent


def run_emerging_radar(top_n: int = 15, force_refresh: bool = False):
    """Executes the Emerging / Incubator Radar search."""
    print("\n" + "=" * 60)
    print("[RADAR] ЗАПУСК РАДАРА: ПОИСК EMERGING / INCUBATOR ПРОЕКТОВ")
    print("=" * 60)

    scout = DefiLlamaScout()
    candidates = scout.get_emerging_candidates(
        min_tvl=1_000_000,
        max_mcap=800_000_000,
        min_change_7d=5.0,
    )

    if not candidates:
        print("[!] Не удалось найти кандидатов по заданным критериям.")
        return

    print(f"[+] Найдено {len(candidates)} потенциальных проектов. Расчет скоринга...")
    for c in candidates:
        c["radar_score"] = CAFScorer.score_emerging_candidate(c)

    # Sort by radar score descending
    candidates.sort(key=lambda x: x["radar_score"], reverse=True)

    print("\n" + "-" * 75)
    print(f"{'#':<3} {'Тикер':<8} {'Проект':<22} {'Сектор':<15} {'TVL':<12} {'7d TVL':<8} {'Score':<6}")
    print("-" * 75)

    for i, c in enumerate(candidates[:top_n], start=1):
        tvl_str = f"${c['tvl']:,.0f}" if c.get('tvl') else "—"
        c7d = c.get('change_7d', 0)
        c7d_str = f"+{c7d:.1f}%" if c7d > 0 else f"{c7d:.1f}%"
        name_short = (c['name'][:20] + "..") if len(c['name']) > 20 else c['name']
        print(f"{i:<3} {c['symbol']:<8} {name_short:<22} {c['category'][:14]:<15} {tvl_str:<12} {c7d_str:<8} {c['radar_score']:<6}")

    # Generate AI Summary
    llm = LLMAgent()
    ai_summary = llm.summarize_candidates(candidates[:top_n])
    
    print("\n" + "*" * 60)
    print("🤖 АНАЛИТИКА ОТ AI (GEMINI):")
    print("*" * 60)
    print(ai_summary)

    # Generate Reports
    reporter = ReportGenerator()
    report_file = reporter.generate_emerging_radar_report(candidates, top_n=top_n, ai_summary=ai_summary)
    print("\n" + "=" * 60)
    print(f"[OK] Отчет сохранен в файл: {report_file}")
    print("=" * 60)

    # Optional Telegram Alert
    try:
        from src.notifications.telegram import notify_radar_results
        notify_radar_results(candidates, top_n=top_n)
    except Exception:
        pass


def run_asymmetric_screening(top_n: int = 15, force_refresh: bool = False):
    """
    Executes the 50x–100x Asymmetric Alpha screening protocol.
    Filters:
    - Strict FDV ceiling <= $300M (plenty of headroom for 50x)
    - Clean float / low unlock overhang
    - Friction index (<= 1 Tier-1 CEX listing)
    - High capital efficiency (Fees / TVL >= 1.5% or daily fees > $1k)
    - Risk-managed 10% Incubator basket sizing
    """
    print("\n" + "=" * 70)
    print("🚀 [ASYMMETRIC ALPHA] ПОИСК И СКРИНИНГ 50x–100x АКТИВОВ ДЛЯ ИНКУБАТОРА")
    print("=" * 70)

    from src.scoring.asymmetric_screener import AsymmetricAlphaScorer

    scout = DefiLlamaScout()
    raw_candidates = scout.get_asymmetric_50x_candidates(
        min_tvl=500_000,
        max_fdv=300_000_000,
        min_daily_fees=1_000,
    )

    if not raw_candidates:
        print("[!] Не удалось найти кандидатов по строгим фильтрам асимметрии.")
        return

    print(f"[+] Найдено {len(raw_candidates)} протоколов с FDV <= $300M и подтвержденными сборами. Расчет скоринга...")

    scored = []
    for c in raw_candidates:
        res = AsymmetricAlphaScorer.score_candidate(c)
        c.update(res)
        scored.append(c)

    # Sort by Asymmetric Alpha Score descending
    scored.sort(key=lambda x: x["asymmetric_score"], reverse=True)

    print("\n" + "-" * 88)
    print(f"{'#':<3} {'Тикер':<8} {'Проект':<22} {'Score':<7} {'FDV ($)':<12} {'24h Fees':<10} {'TVL':<12} {'Вердикт':<12}")
    print("-" * 88)

    for i, c in enumerate(scored[:top_n], start=1):
        fdv_val = c.get("metrics", {}).get("fdv", 0)
        fdv_str = f"${fdv_val:,.0f}" if fdv_val else "—"
        fees_val = c.get("metrics", {}).get("daily_fees", 0)
        fees_str = f"${fees_val:,.0f}" if fees_val else "—"
        tvl_val = c.get("metrics", {}).get("tvl", 0)
        tvl_str = f"${tvl_val:,.0f}" if tvl_val else "—"
        name_short = (c['name'][:20] + "..") if len(c['name']) > 20 else c['name']
        print(f"{i:<3} {c['symbol']:<8} {name_short:<22} {c['asymmetric_score']:<7} {fdv_str:<12} {fees_str:<10} {tvl_str:<12} {c['verdict']:<12}")

    # Build 10% Incubator Basket
    basket = AsymmetricAlphaScorer.build_incubator_basket(scored, total_budget_pct=10.0, per_asset_target=2.0)

    print("\n" + "=" * 70)
    print("💼 РЕКОМЕНДУЕМАЯ КОРЗИНА ИНКУБАТОРА (РИСК-БЮДЖЕТ: 10.0% ПОРТФЕЛЯ):")
    print(f"• Аллокация в активы: {basket['total_allocation_pct']}% | Резерв кэша инкубатора: {basket['risk_cushion_unallocated_pct']}%")
    print("-" * 70)
    for b in basket.get("basket", []):
        print(f"  • {b['symbol']:<6} ({b['name']}): Вес {b['target_weight_pct']}% | Риск -{b['max_downside_pct']}% | Выплата при 50x: +{b['upside_50x_pct']}% к портфелю")

    model = basket.get("mathematical_model", {})
    if model:
        print(f"\n📊 Математическая асимметрия (1 попадание при 4 банкротствах): {model.get('payout_scenario_1_hit_50x')}")

    # Generate Report
    reporter = ReportGenerator()
    report_file = reporter.generate_asymmetric_report(scored, basket, top_n=top_n)
    print("\n" + "=" * 70)
    print(f"[OK] Отчет сохранен: {report_file}")
    print("=" * 70)


def run_cve_scoring(tokens_list: list = None, force_refresh: bool = False):
    """Scores key tokens from the CVE portfolio / conversation."""
    print("\n" + "=" * 60)
    print("[CVE] СКОРИНГ ПРОЕКТОВ ПО МЕТОДОЛОГИИ CVE (5 СТОЛПОВ)")
    print("=" * 60)

    # Key tokens from the conversation
    default_tokens = [
        "SUI", "RAY", "STRK", "EIGEN", "GRT", "RUNE", "AKT", "CVX",
        "AR", "1INCH", "CFG", "SNX", "KMNO", "METIS", "GRASS", "BEAM"
    ]
    tokens = tokens_list or default_tokens

    cg_scout = CoinGeckoScout()
    llama_scout = DefiLlamaScout()

    print("[1/3] Загрузка рыночных метрик с CoinGecko...")
    markets = cg_scout.fetch_markets(pages=3, force_refresh=force_refresh)
    token_metrics = cg_scout.get_token_metrics(markets)

    print("[2/3] Загрузка ончейн-данных с DefiLlama...")
    protocols = llama_scout.fetch_protocols(force_refresh=force_refresh)
    fees = llama_scout.fetch_fees_and_revenue(force_refresh=force_refresh)

    # Map protocols by symbol
    proto_by_symbol = {}
    for p in protocols:
        sym = (p.get("symbol") or "").upper()
        if sym and sym not in proto_by_symbol:
            proto_by_symbol[sym] = p

    print("[3/3] Расчет 5-столпового CVE скоринга...")
    scores = []
    for sym in tokens:
        sym_upper = sym.upper()
        cg_data = token_metrics.get(sym_upper, {})
        llama_data = proto_by_symbol.get(sym_upper, {})

        combined = {
            "symbol": sym_upper,
            "name": cg_data.get("name") or llama_data.get("name") or sym_upper,
            "category": llama_data.get("category") or "Layer 1 / Infrastructure",
            "rank": cg_data.get("rank") or 999,
            "mcap": cg_data.get("mcap") or llama_data.get("mcap"),
            "fdv": cg_data.get("fdv"),
            "fdv_mcap_ratio": cg_data.get("fdv_mcap_ratio"),
            "tvl": llama_data.get("tvl"),
            "chains": llama_data.get("chains", []),
        }

        score_res = CAFScorer.calculate_cve_score(combined)
        scores.append(score_res)

    scores.sort(key=lambda x: x["composite_score"], reverse=True)

    print("\n" + "-" * 85)
    print(f"{'#':<3} {'Тикер':<8} {'Проект':<18} {'Уровень':<18} {'Score':<7} {'BQ':<6} {'EVC':<6} {'T':<6} {'R':<6} {'Safety':<6}")
    print("-" * 85)

    for i, s in enumerate(scores, start=1):
        p = s["pillars"]
        print(f"{i:<3} {s['symbol']:<8} {s['name'][:16]:<18} {s['tier']:<18} {s['composite_score']:<7} {p['business_quality']:<6} {p['value_capture']:<6} {p['tokenomics']:<6} {p['resilience']:<6} {p['safety_anti_fragility']:<6}")

    reporter = ReportGenerator()
    report_file = reporter.generate_cve_scoring_report(scores)
    print("\n" + "=" * 60)
    print(f"[OK] Итоговый CVE отчет сохранен в: {report_file}")
    print("=" * 60)


def run_committee(max_candidates: int = 5, force_refresh: bool = False):
    """Runs the 4-agent Investment Committee monthly scan (Orchestrator → Analyst → Skeptic → CFO)."""
    from src.ai.committee import InvestmentCommittee
    from src.reports.committee_report import CommitteeReportGenerator
    from src.database.registry import CAFRegistry

    print("\n" + "=" * 60)
    print("[COMMITTEE] ИНВЕСТИЦИОННЫЙ КОМИТЕТ: ЕЖЕМЕСЯЧНЫЙ СКАН (4-AGENT)")
    print("=" * 60)
    print("Агенты: Orchestrator (бриф/риск) | Analyst (тезис) | Skeptic (критика) | CFO (решение)")
    print(f"Кандидатов на рассмотрение: топ-{max_candidates} по силе сигнала")
    print("=" * 60)

    # 1. Fetch on-chain protocols & fees (DefiLlama)
    print("\n[1/3] Загрузка ончейн-протоколов и сборов с DefiLlama...")
    llama = DefiLlamaScout()
    protocols = llama.fetch_protocols(force_refresh=force_refresh)
    fees_data = llama.fetch_fees_and_revenue(force_refresh=force_refresh)

    # Robust fees join: use defillamaId as primary key, lowercase name as fallback
    fees_by_id: dict = {}
    fees_by_name: dict = {}
    for p in fees_data.get("protocols", []):
        did = p.get("defillamaId")
        if did:
            fees_by_id[str(did)] = p
        name_lc = (p.get("name") or "").lower()
        if name_lc:
            fees_by_name[name_lc] = p
        if p.get("module"):
            fees_by_name[p["module"].lower()] = p

    for p in protocols:
        proto_id = str(p.get("id") or "")
        name_key = (p.get("name") or "").lower()
        fee_info = fees_by_id.get(proto_id) or fees_by_name.get(name_key) or {}
        if fee_info:
            p["daily_fees"] = fee_info.get("total24h")
            p["daily_revenue"] = fee_info.get("totalRevenue24h")

    # 2. Fetch market volume anomalies & trending (CoinGecko)
    print("[2/3] Загрузка объемов и трендовых нарративов с CoinGecko...")
    cg = CoinGeckoScout()
    cg_markets = cg.fetch_markets(pages=2, force_refresh=force_refresh)
    volume_anomalies = cg.get_volume_anomalies(markets=cg_markets)
    trending_coins = cg.fetch_trending(force_refresh=force_refresh)

    # 3. Setup GitHub developer activity scout & Portfolio Cluster Exposure
    print("[3/3] Подключение анализа активности разработчиков (GitHub) и кластеров...")
    from src.scouts.github import GitHubScout
    github_scout = GitHubScout()
    reg = CAFRegistry()
    clusters = reg.get_cluster_exposure()

    # Run committee
    committee = InvestmentCommittee()
    reports = committee.run_monthly_scan(
        protocols=protocols,
        volume_anomalies=volume_anomalies,
        trending_coins=trending_coins,
        github_scout=github_scout,
        max_candidates=max_candidates,
        cluster_exposure=clusters,
    )

    if not reports:
        print("[!] Комитет не нашел достаточно сильных сигналов в этом месяце.")
        return

    # Save report
    generator = CommitteeReportGenerator()
    report_path = generator.generate(reports)

    # Record to Registry Database
    from src.database.registry import CAFRegistry
    reg = CAFRegistry()
    for r in reports:
        reg.record_committee_decision(r)
    reg_file = reg.generate_registry_markdown()

    # Optional Telegram Alert
    try:
        from src.notifications.telegram import notify_committee_results
        notify_committee_results(reports)
    except Exception:
        pass

    # Print summary
    print("\n" + "=" * 60)
    print("[ИТОГ КОМИТЕТА]")
    print("=" * 60)
    verdicts = {"FULL_CAF": [], "INCUBATOR": [], "PASS": []}
    for r in reports:
        verdicts[r.verdict.value].append(f"{r.signal.name} ({r.signal.symbol})")

    if verdicts["FULL_CAF"]:
        print(f"[!] СРОЧНЫЙ АНАЛИЗ: {', '.join(verdicts['FULL_CAF'])}")
    if verdicts["INCUBATOR"]:
        print(f"[~] ИНКУБАТОР:      {', '.join(verdicts['INCUBATOR'])}")
    if verdicts["PASS"]:
        print(f"[-] ПРОПУСТИТЬ:     {', '.join(verdicts['PASS'])}")

    print(f"\n[OK] Полный протокол сохранен в: {report_path}")
    print(f"[OK] База данных портфеля обновлена: {reg_file}")
    print("=" * 60)


def run_registry_view():
    """Displays and exports the CAF/CVE Portfolio (strictly max 20 assets) & Watchlist with Valuation Layer."""
    from src.database.registry import CAFRegistry
    from src.scoring.valuation import ValuationEngine

    reg = CAFRegistry()
    reg.update_live_prices()
    active_portfolio = reg.get_active_portfolio()
    if not active_portfolio:
        print("[Info] База данных пуста. Запуск наполнения из базового анализа...")
        reg.seed_from_conversation()
        active_portfolio = reg.get_active_portfolio()

    all_assets = reg.get_all_assets()
    watchlist_count = len(all_assets) - len(active_portfolio)
    report_file = reg.generate_registry_markdown()

    # Calculate valuation ratings
    val_ratings = []
    for a in active_portfolio:
        vr = ValuationEngine.evaluate_entry(
            symbol=a["symbol"],
            name=a["name"],
            tier=a["tier"],
            cluster=a.get("cluster") or a.get("sector") or "",
            fundamental_score=a["score"] or 70.0,
            target_weight=a.get("target_weight") or 0.0,
        )
        val_ratings.append(vr)

    total_target = sum(r.target_weight for r in val_ratings)
    total_deployed = sum(r.deployed_weight for r in val_ratings)
    total_dry_powder = sum(r.dry_powder_weight for r in val_ratings)
    cash_reserve = max(0.0, round(100.0 - total_target, 1))
    total_liquid = round(cash_reserve + total_dry_powder, 1)

    print("\n" + "=" * 115)
    print("💼 ИНВЕСТИЦИОННЫЙ ПОРТФЕЛЬ CAF / CVE — 5-LAYER VALUATION & TACTICAL DEPLOYMENT")
    print("=" * 115)
    print("Разделение слоев: Фундаментальное качество (CVE) vs Оценка точки входа (Entry Score) & Сетки добора.")
    print("-" * 115)
    print(f"{'Тикер':<7} {'Проект':<15} {'Цена':<8} {'ATH DD':<8} {'CVE':<5} {'Entry':<6} {'Сигнал':<15} {'Цель %':<7} {'Развёрн.':<9} {'Резерв':<7} {'Зона добора'}")
    print("-" * 115)

    for vr in val_ratings:
        p_str = f"${vr.current_price:,.2f}" if vr.current_price >= 1.0 else f"${vr.current_price:.3f}"
        dd_str = f"{vr.ath_drawdown_pct:+.1f}%"
        cve_str = f"{vr.fundamental_score:.1f}"
        entry_str = f"{vr.entry_score:.1f}"
        tgt_str = f"{vr.target_weight:.1f}%"
        dep_str = f"{vr.deployed_weight:.1f}%"
        dry_str = f"{vr.dry_powder_weight:.1f}%"
        name_short = (vr.name[:13] + "..") if len(vr.name) > 13 else vr.name
        zone_short = vr.buy_zones[0] if vr.buy_zones else "—"
        print(f"{vr.symbol:<7} {name_short:<15} {p_str:<8} {dd_str:<8} {cve_str:<5} {entry_str:<6} {vr.entry_signal:<15} {tgt_str:<7} {dep_str:<9} {dry_str:<7} {zone_short}")

    print("-" * 115)
    print(f"{'USDC':<7} {'Cash Reserve':<15} {'$1.00':<8} {'0.0%':<8} {'100.0':<5} {'100.0':<6} {'STABLE_BUFFER':<15} {cash_reserve:<6.1f}% {cash_reserve:<8.1f}% {'0.0%':<7} Базовый буфер ликвидности")
    print(f"{'USDC_DCA':<7} {'Tactical Reserve':<15} {'$1.00':<8} {'0.0%':<8} {'100.0':<5} {'—':<6} {'LIMIT_POWDER':<15} {total_dry_powder:<6.1f}% {'0.0%':<8} {total_dry_powder:<6.1f}% Отложенные лимитные сетки выкупа")
    print("=" * 115)
    print(f"• Активов в активном портфеле: {len(active_portfolio)} / 20 (100% лимит)")
    print(f"• Стратегический потолок альтов (Target): {total_target:.1f}% | Фактически развёрнуто сегодня: {total_deployed:.1f}%")
    print(f"• Тактический Dry Powder под лимитные зоны: {total_dry_powder:.1f}% | Базовый кэш (USDC): {cash_reserve:.1f}%")
    print(f"• Совокупная ликвидная подушка (USDC + Dry Powder): {total_liquid:.1f}%")
    print(f"• На скамье наблюдения (Watchlist): {watchlist_count} проектов")
    print(f"[OK] Полный реестр экспортирован в: {report_file}")
    print("=" * 115)

    # Optional Telegram Alert
    try:
        from src.notifications.telegram import notify_portfolio_registry
        notify_portfolio_registry(active_portfolio, watchlist_count)
        print("[Telegram] Сводка портфеля отправлена в Telegram.")
    except Exception:
        pass


def run_pnl_view():
    """Displays portfolio PnL performance table."""
    from src.database.registry import CAFRegistry
    reg = CAFRegistry()
    reg.update_live_prices()
    summary = reg.get_pnl_summary()
    if not summary:
        print("\n" + "=" * 80)
        print("📊 PnL ТРЕКИНГ ПОРТФЕЛЯ (БАЗА ДАННЫХ)")
        print("=" * 80)
        print("[!] Нет активов с заданной ценой входа.")
        print("    Чтобы добавить актив в трекинг цен, используйте команду:")
        print("    python main.py --set-price --symbol SUI --entry 1.85 --current 2.10 --target 4.50")
        print("=" * 80)
        return

    print("\n" + "=" * 80)
    print("📊 PnL ТРЕКИНГ ПОРТФЕЛЯ")
    print("=" * 80)
    print(f"{'Тикер':<8} {'Проект':<18} {'Уровень':<16} {'Вход':<10} {'Текущая':<10} {'Цель':<10} {'PnL %':<10}")
    print("-" * 80)
    for a in summary:
        e_str = f"${a['entry_price']:.3f}" if a['entry_price'] else "—"
        c_str = f"${a['current_price']:.3f}" if a['current_price'] else "—"
        t_str = f"${a['target_price']:.3f}" if a['target_price'] else "—"
        pnl = a['pnl_pct']
        pnl_str = f"{pnl:+.1f}%" if pnl is not None else "—"
        print(f"{a['symbol']:<8} {a['name'][:16]:<18} {a['tier']:<16} {e_str:<10} {c_str:<10} {t_str:<10} {pnl_str:<10}")
    print("=" * 80)

    # Optional Telegram Alert
    try:
        from src.notifications.telegram import notify_pnl_summary
        notify_pnl_summary(summary)
        print("[Telegram] PnL сводка отправлена в Telegram.")
    except Exception:
        pass


def run_set_price(symbol: str, entry: float = None, current: float = None, target: float = None):
    """Sets entry/current/target price for an asset."""
    from src.database.registry import CAFRegistry
    reg = CAFRegistry()
    reg.update_price(
        symbol=symbol,
        entry_price=entry,
        current_price=current,
        target_price=target,
    )
    print(f"[OK] Цены для {symbol.upper()} успешно обновлены в базе данных.")
    run_pnl_view()


def run_risk_audit():
    """Executes institutional risk and derivatives safety audit."""
    print("\n" + "=" * 70)
    print("🛡️ [RISK AUDIT] ИНСТИТУЦИОНАЛЬНЫЙ АУДИТ РИСКОВ И ТИЛЬТ-КОНТРОЛЯ")
    print("=" * 70)
    from src.risk.risk_manager import InstitutionalRiskManager
    mgr = InstitutionalRiskManager()
    summary = mgr.audit_portfolio_risk()

    print(f"Статус портфеля: {'✅ В ПРЕДЕЛАХ НОРМЫ' if summary['is_healthy'] else '⚠️ ТРЕБУЕТСЯ ВНИМАНИЕ'}")
    print(f"Активных активов: {summary['total_active_assets']}")
    print("\n[+] Распределение по риск-кластерам (Лимит: 10.0%):")
    for cl, wt in summary['cluster_breakdown'].items():
        flag = "🚨" if wt > 10.0 else "✅"
        print(f"  {flag} {cl:<25}: {wt:.1f}%")

    if summary['cluster_breaches']:
        print("\n🚨 Превышение лимита кластеров:")
        for cb in summary['cluster_breaches']:
            print(f"  - {cb['cluster']}: {cb['weight_pct']}% (избыток +{cb['excess_pct']}%)")

    if summary['tilt_locks']:
        print("\n🔒 Активы с блокировкой тильта (Anti-Gemini Tilt Guard, PnL < -15%):")
        for t in summary['tilt_locks']:
            print(f"  - {t['symbol']} ({t['name']}): {t['pnl']:.1f}% ➔ ЗАПРЕТ УСРЕДНЕНИЯ И ПЛЕЧА")

    if summary.get('disqualified_for_long'):
        print("\n⛔ Дисквалификация из Лонгов (Hard Inflation Gate — Эмиссия > Сборов):")
        for d in summary['disqualified_for_long']:
            print(f"  - {d['symbol']} ({d['name']}): Эмиссия в {d['dilution_ratio']}x выше сборов ➔ 0% ВЕС / SHORT_RADAR")

    if summary['invalidation_alerts']:
        print("\n⛔ Недействительные тезисы (Drawdown > 25%):")
        for inv in summary['invalidation_alerts']:
            print(f"  - {inv['symbol']} ({inv['name']}): {inv['pnl']:.1f}% ➔ РЕВИЗИЯ ИЛИ ВЫХОД")

    print("\n" + "=" * 70)
    print(f"[OK] Подробный отчет сохранен в: {summary['report_path']}")
    print("=" * 70)


def run_deribit_analysis(currency: str = "ETH", force_refresh: bool = False):
    """Fetches live Deribit options data, institutional OI clusters, and pinning levels."""
    curr = currency.upper()
    print("\n" + "=" * 70)
    print(f"📈 [DERIBIT] АНАЛИЗ ОПЦИОННОГО РЫНКА И КЛАСТЕРОВ ОТКРЫТОГО ИНТЕРЕСА: {curr}")
    print("=" * 70)
    from src.scouts.deribit import DeribitScout
    scout = DeribitScout()
    data = scout.analyze_options_market(currency=curr, force_refresh=force_refresh)

    if data.get("empty"):
        print("[!] Не удалось получить данные из API Deribit.")
        return

    print(f"Спотовый индекс ({curr}/USD): ${data['index_price']:,.2f}")
    print(f"Историческая волатильность:   {data['historical_volatility_pct']:.1f}%")
    print(f"Средняя подразумеваемая IV:    {data['average_mark_iv_pct']:.1f}%")
    print(f"Открытый интерес (OI):         {data['total_open_interest_coins']:,.1f} {curr} (${data['total_open_interest_usd']:,.0f})")
    print(f"Суточный объём торгов:         ${data['total_24h_volume_usd']:,.0f}")
    print(f"Put / Call Ratio (по OI):      {data['put_call_ratio']} ➔ {data['sentiment']}")
    if data.get("max_pain_strike") is not None:
        print(f"Max Pain Strike:               ${data['max_pain_strike']:,.0f}")
    if data.get("call_wall_strike") is not None:
        print(f"Call Wall (Сопротивление):     ${data['call_wall_strike']:,.0f}")
    if data.get("put_wall_strike") is not None:
        print(f"Put Wall (Поддержка):          ${data['put_wall_strike']:,.0f}")
    if data.get("inflection_midpoint") is not None:
        print(f"Inflection Midpoint:           ${data['inflection_midpoint']:,.2f}")

    print("\n" + "-" * 85)
    print(f"{'Контракт':<22} {'Тип':<6} {'Страйк':<10} {'OI (монет)':<12} {'Премия ($)':<12} {'Pinning Уровень':<18}")
    print("-" * 85)
    for c in data.get("top_pinning_clusters", []):
        pin_str = f"${c['break_even_pinning_level']:,.2f}"
        print(f"{c['instrument']:<22} {c['type']:<6} ${c['strike']:<9,.0f} {c['open_interest']:<12,.1f} ${c['premium']:<11,.2f} {pin_str:<18}")

    print("\n[Институциональные уровни реакции (Market Maker Delta-Hedge Flow)]:")
    for c in data.get("top_pinning_clusters", [])[:5]:
        print(f"  • {c['instrument']}: {c['expected_market_reaction']} (Хедж: {c['forced_market_maker_flow']})")
    print("=" * 85)


def run_market_neutral(notional_usd: float = 100_000.0):
    """Executes non-directional, asymmetric profit strategies on market inefficiencies."""
    print("\n" + "=" * 75)
    print("⚖️ [MARKET-NEUTRAL] МОДУЛЬ РЫНОЧНО-НЕЙТРАЛЬНЫХ И ДЕЛЬТА-АРБИТРАЖНЫХ СТРАТЕГИЙ")
    print("=" * 75)
    from src.risk.market_neutral import MarketNeutralEngine
    from src.scouts.live_yield_scout import LiveYieldScout

    engine = MarketNeutralEngine()
    scout = LiveYieldScout()

    pair = engine.construct_pair_trade(
        long_benchmark="BTC",
        short_basket=["AKT", "RENDER"],
        total_notional_usd=notional_usd,
    )
    print("\n1. 📊 RELATIVE VALUE / BETA-NEUTRAL СТРАТЕГИЯ:")
    print(f"   • Лонг бенчмарка: {pair['long_leg']['symbol']} (${pair['long_leg']['capital_usd']:,.0f}, {pair['long_leg']['weight_pct']}%)")
    print("   • Шорт инфляционной корзины:")
    for s in pair["short_leg"]:
        print(f"     - SHORT {s['symbol']}: ${s['capital_usd']:,.0f} ({s['weight_pct']}%) ➔ {s['rationale']}")
    print("   • Сценарии выплат:")
    for sc, desc in pair["expected_payoff_scenarios"].items():
        print(f"     * {sc:<18}: {desc}")

    print("\n2. 💸 LIVE FUNDING RATE ARBITRAGE (CASH & CARRY):")
    print("   [Gate.io Spot/Perp Arbitrage with 7d Funding Stability]")
    gate_opps = scout.fetch_gate_funding_with_spot_filter(min_apr_pct=8.0)
    if gate_opps:
        for opp in gate_opps[:4]:
            print(f"   • {opp['symbol']}: Фандинг 8ч {opp['funding_rate_8h_pct']:+.4f}% | Годовой APR: {opp['current_apr_pct']:+.1f}% | 7d: {opp['stability_status']} | Спот 24ч объём: ${opp['spot_24h_vol_usd']:,.0f}")
    else:
        print("   • Нет доступных пар с устойчивым фандингом >= 8.0% APR и спотовой ликвидностью.")

    print("\n   [Hyperliquid Perpetual Funding Top Yields]")
    hl_opps = scout.fetch_hyperliquid_funding(min_apr_pct=8.0)
    if hl_opps:
        for opp in hl_opps[:4]:
            print(f"   • {opp['symbol']}: Фандинг 8ч {opp['funding_rate_8h_pct']:+.3f}% | APR: {opp['current_apr_pct']:+.1f}% | 24ч объём: ${opp['volume_24h_usd']:,.0f} | Открытый интерес: ${opp['open_interest_usd']:,.0f}")
    else:
        print("   • На Hyperliquid нет инструментов с APR фандинга >= 8.0%.")

    print("\n3. 💵 ФИКСИРОВАННЫЙ ДОХОД В ДОЛЛАРАХ (LIVE PENDLE PT MARKETS):")
    pt_markets = scout.fetch_pendle_pt_markets(chain_id=1, min_apy_pct=5.0)
    if pt_markets:
        for pt in pt_markets[:5]:
            print(f"   • {pt['pt_symbol']} (Экспирация: {pt['expiry_date']}): Фикс. доход {pt['implied_fixed_apy_pct']:.2f}% APY | Дисконт: {pt['discount_pct']:.2f}% | Ликвидность: ${pt['liquidity_usd']:,.0f}")
    else:
        print("   • На Pendle V2 нет активных пулов с APY >= 5.0%.")

    print("\n4. 🌊 ОТОБРАННЫЕ DEX LP ПУЛЫ (CGS: TVL >= $1.3M, РАНЖИРОВАНИЕ ПО VOL/TVL):")
    lp_pools = scout.fetch_dex_lp_pools(min_tvl_usd=1_300_000.0, limit=5)
    if lp_pools:
        for lp in lp_pools:
            print(f"   • [{lp['chain']}] {lp['project']} {lp['symbol']}: Vol/TVL {lp['vol_tvl_ratio']:.2f}x | TVL: ${lp['tvl_usd']:,.0f} | 24h Vol: ${lp['volume_1d_usd']:,.0f} | Base APY: {lp['apy_base_pct']:.1f}%")
    else:
        print("   • Нет доступных DEX LP пулов, прошедших фильтр CGS.")
    print("=" * 75)


def run_daemon_loop(interval_sec: int = 3600):
    """Continuous automated monitor for market anomalies, options pinning, and portfolio risk."""
    import time
    from datetime import datetime
    print("\n" + "=" * 70)
    print(f"🤖 [DAEMON] ЗАПУСК АВТОНОМНОГО МОНИТОРИНГА CAF-TERMINAL (ИНТЕРВАЛ: {interval_sec}c)")
    print("=" * 70)
    print("Включает: Daily Anomaly Sensor + Deribit Pinning Radar + Institutional Risk Audit")
    print("Для остановки нажмите Ctrl+C")
    print("-" * 70)

    from src.scouts.daily_sensor import run_daily_sensor
    from src.risk.risk_manager import InstitutionalRiskManager

    risk_mgr = InstitutionalRiskManager()
    cycle = 1

    try:
        while True:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n[DAEMON CYCLE #{cycle}] Сверка данных: {now_str}")

            # 1. Daily sensor (anomalies + buy zones + deribit options pinning)
            run_daily_sensor(force_refresh=True)

            # 2. Portfolio risk check (cluster limits & tilt locks)
            risk_summary = risk_mgr.audit_portfolio_risk()
            status_emoji = "✅" if risk_summary["is_healthy"] else "⚠️"
            print(f"[Risk Status] {status_emoji} Портфель: {len(risk_summary['cluster_breaches'])} кластерных превышений, {len(risk_summary['tilt_locks'])} тильт-блокировок.")

            print(f"[DAEMON] Цикл #{cycle} завершён. Следующая сверка через {interval_sec // 60} мин ({interval_sec} сек)...")
            cycle += 1
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print("\n[DAEMON] Мониторинг остановлен пользователем.")


def run_weekly_cycle(top_n: int = 20, candidates: int = 5, force_refresh: bool = False):
    """Executes the complete weekly investment cycle: Radar Top 20 + Committee."""
    print("\n" + "=" * 70)
    print("🗓️ ЕЖЕНЕДЕЛЬНЫЙ ИНВЕСТИЦИОННЫЙ ЦИКЛ CAF-TERMINAL")
    print("=" * 70)
    print("1. Поиск ТОП-20 Emerging / Incubator проектов на радаре")
    print("2. Заседание 3-агентного Инвестиционного Комитета по топ-сигналам")
    print("3. Обновление базы данных портфеля и реестра")
    print("4. Отправка дайджеста в Telegram")
    print("=" * 70)

    run_emerging_radar(top_n=top_n, force_refresh=force_refresh)
    run_committee(max_candidates=candidates, force_refresh=force_refresh)


def run_sentiment_analysis(force_refresh: bool = False):
    """Executes news sentiment, Fear & Greed index, and CryptoPanic scan."""
    print("\n" + "=" * 70)
    print("📰 [NEWS & SENTIMENT] СКАНЕР РЫНОЧНОГО НАСТРОЕНИЯ И ПАНИК-ФОНА")
    print("=" * 70)
    from src.scouts.news_sentiment import NewsSentimentScout
    from src.database.registry import CAFRegistry

    reg = CAFRegistry()
    active_assets = [a["symbol"] for a in reg.get_active_portfolio()[:10]]
    if not active_assets:
        active_assets = ["BTC", "ETH", "SOL", "HYPE", "AAVE", "RAY", "JUP"]

    scout = NewsSentimentScout()
    res = scout.audit_portfolio_sentiment(portfolio_symbols=active_assets, force_refresh=force_refresh)

    fng = res.get("fear_and_greed", {})
    print(f"\n1. 🌡️ ИНДЕКС СТРАХА И ЖАДНОСТИ (ALTERNATIVE.ME):")
    print(f"   • Текущее значение: {fng.get('value', 50)}/100 ({fng.get('classification', 'Neutral')})")
    print(f"   • Среднее за 7 дней: {fng.get('historical_7d_avg', 50.0)}")

    print(f"\n2. 📡 СТАТУС ИСТОЧНИКА CRYPTOPANIC:")
    cp_st = res.get("cryptopanic_status", "unknown")
    print(f"   • Статус API: {cp_st.upper()} ({res.get('cryptopanic_reason', 'OK')})")
    if cp_st == "unauthenticated":
        print("   • Инфо: Задайте CRYPTOPANIC_API_KEY в .env для получения персонального потока CryptoPanic.")
        print("   • Для отключения модуля: установите CRYPTOPANIC_ENABLED=false в .env.")

    alerts = res.get("alerts", [])
    if alerts:
        print(f"\n3. 🚨 ВАЖНЫЕ СИГНАЛЫ И АЛЕРТЫ ПО ПОРТФЕЛЮ ({len(alerts)}):")
        for a in alerts:
            toks = ", ".join(a.get("currencies", []))
            print(f"   • [{a['type']}] ({toks}): {a['title']}")
            if a.get("url"):
                print(f"     URL: {a['url']}")
    else:
        print("\n3. 🚨 ВАЖНЫЕ СИГНАЛЫ И АЛЕРТЫ ПО ПОРТФЕЛЮ: критических аномалий не обнаружено.")

    headlines = res.get("recent_headlines", [])
    if headlines:
        print(f"\n4. 🗞️ СВЕЖИЕ ЗАГОЛОВКИ ИНДУСТРИИ (OPEN RSS):")
        for h in headlines[:5]:
            print(f"   • [{h.get('published_at', '')}] {h['title']}")
    print("=" * 70)


def main():
    parser = argparse.ArgumentParser(description="CAF-Terminal: Automated Radar & CVE Scoring")
    # Cadence framework
    parser.add_argument("--daily",      action="store_true", help="[День] Экспресс-сенсор суточных аномалий (0 LLM, быстрый скан)")
    parser.add_argument("--weekly",     action="store_true", help="[Неделя] Полный еженедельный цикл: Радар Топ-20 + Комитет")
    parser.add_argument("--audit",      action="store_true", help="[Месяц] Ежемесячный аудит портфеля (пересчёт CVE, разлоки, GitHub)")
    parser.add_argument("--monthly",    action="store_true", help="Алиас для --audit")
    parser.add_argument("--rebalance",  action="store_true", help="[Квартал] Квартальная ребалансировка, PnL и фиксация прибыли")
    parser.add_argument("--quarterly",  action="store_true", help="Алиас для --rebalance")
    parser.add_argument("--risk",       action="store_true", help="[Risk] Институциональный аудит рисков портфеля и тильт-контроля")
    parser.add_argument("--risk-audit", action="store_true", help="Алиас для --risk")
    parser.add_argument("--deribit",    action="store_true", help="[Deribit] Онлайн-анализ опционов, открытого интереса и pinning-уровней")
    parser.add_argument("--options",    action="store_true", help="Алиас для --deribit")
    parser.add_argument("--currency",   type=str, default="ETH", help="Базовая валюта для Deribit (ETH или BTC, по умолчанию: ETH)")
    parser.add_argument("--daemon",     action="store_true", help="[Daemon] Непрерывный автономный цикл мониторинга опционов и рисков")
    parser.add_argument("--interval",   type=int, default=3600, help="Интервал автономной сверки в секундах (по умолчанию: 3600 = 1 час)")
    parser.add_argument("--neutral",    action="store_true", help="[Neutral] Модуль рыночно-нейтральных и дельта-арбитражных стратегий")
    parser.add_argument("--market-neutral", action="store_true", help="Алиас для --neutral")

    # Core components
    parser.add_argument("--deep-dive",  type=str, default="", help="[Dossier] Глубокий 10-пунктовый институциональный аудит токена")
    parser.add_argument("--dossier",    type=str, default="", help="Алиас для --deep-dive")
    parser.add_argument("--asymmetric", action="store_true", help="[Alpha] Поиск и скоринг 50x–100x асимметричных активов")
    parser.add_argument("--alpha",      action="store_true", help="Алиас для --asymmetric")
    parser.add_argument("--custodians", action="store_true", help="[Custodians] Скан PR BitGo, Fireblocks и Coinbase SDK на ранние листинги")
    parser.add_argument("--listings",   action="store_true", help="Алиас для --custodians")
    parser.add_argument("--mm",         action="store_true", help="[MM] Ончейн-скан кошельков Wintermute и DWF Labs")
    parser.add_argument("--mm-tracker", action="store_true", help="Алиас для --mm")
    parser.add_argument("--dex",        action="store_true", help="[DEX] Аудит ликвидности DexScreener и концентрации холдеров")
    parser.add_argument("--bubblemaps", action="store_true", help="Алиас для --dex")
    parser.add_argument("--liquidity",  action="store_true", help="[Flows] Эмиссия стейблкоинов, Tether Treasury и Jupiter DCA")
    parser.add_argument("--treasury",   action="store_true", help="Алиас для --liquidity")
    parser.add_argument("--radar",      action="store_true", help="Запустить поиск Emerging/Incubator проектов")
    parser.add_argument("--sentiment",  action="store_true", help="[Sentiment] Скан рыночного сентимента (Fear & Greed, CryptoPanic, RSS)")
    parser.add_argument("--news",       action="store_true", help="Алиас для --sentiment")
    parser.add_argument("--cve",        action="store_true", help="Запустить CVE скоринг ключевых активов")
    parser.add_argument("--committee",  action="store_true", help="Запустить 3-агентный инвестиционный комитет")
    parser.add_argument("--registry",   action="store_true", help="Показать реестр портфеля и базы проектов")
    parser.add_argument("--pnl",        action="store_true", help="Показать таблицу PnL доходности портфеля")
    parser.add_argument("--set-price",  action="store_true", help="Обновить цены входа/цели/текущую для токена")
    parser.add_argument("--symbol",     type=str, default="", help="Тикер токена для обновления цены")
    parser.add_argument("--entry",      type=float, default=None, help="Цена входа ($)")
    parser.add_argument("--current",    type=float, default=None, help="Текущая рыночная цена ($)")
    parser.add_argument("--target",     type=float, default=None, help="Целевая цена ($)")
    parser.add_argument("--update-prices", action="store_true", help="Синхронизировать живые рыночные цены и PnL для всех активов реестра")
    parser.add_argument("--seed",       action="store_true", help="Перезаполнить базу данных из истории беседы")
    parser.add_argument("--refresh",    action="store_true", help="Игнорировать кэш и обновить данные")
    parser.add_argument("--top",        type=int, default=20, help="Количество проектов в радаре (по умолчанию: 20)")
    parser.add_argument("--candidates", type=int, default=5,  help="Сколько сигналов рассматривает комитет (по умолчанию: 5)")

    args = parser.parse_args()

    # 1. Maintenance
    if args.update_prices:
        from src.database.registry import CAFRegistry
        reg = CAFRegistry()
        res = reg.update_live_prices(force_refresh=args.refresh)
        print(f"[+] Успешно обновлены живые цены для {res['updated_count']} из {res['total_assets']} активов в базе caf_registry.db.")
        return

    if args.seed:
        from src.database.registry import CAFRegistry
        reg = CAFRegistry()
        count = reg.seed_from_conversation()
        print(f"[+] База данных успешно наполнена {count} проектами.")
        return

    if args.set_price:
        if not args.symbol:
            print("[!] Укажите тикер токена: --symbol TICKER")
            return
        run_set_price(args.symbol, entry=args.entry, current=args.current, target=args.target)
        return

    # 2. Cadence framework execution
    if args.daily:
        from src.scouts.daily_sensor import run_daily_sensor
        run_daily_sensor(force_refresh=args.refresh)
        return

    if args.weekly:
        run_weekly_cycle(top_n=args.top, candidates=args.candidates, force_refresh=args.refresh)
        return

    if args.audit or args.monthly:
        from src.scoring.portfolio_audit import run_monthly_audit
        run_monthly_audit(force_refresh=args.refresh)
        return

    if args.rebalance or args.quarterly:
        from src.scoring.portfolio_audit import run_quarterly_rebalance
        run_quarterly_rebalance(force_refresh=args.refresh)
        return

    # 3. Individual views & runs
    target_ticker = args.deep_dive or args.dossier
    if target_ticker:
        from src.reports.deep_dive import DeepDiveEngine
        engine = DeepDiveEngine()
        engine.generate_dossier(target_ticker, force_refresh=args.refresh)
    elif args.custodians or args.listings:
        from src.scouts.custodian_watcher import run_custodian_scan
        run_custodian_scan(force_refresh=args.refresh)
    elif args.mm or args.mm_tracker:
        from src.scouts.mm_tracker import run_mm_scan
        run_mm_scan(force_refresh=args.refresh)
    elif args.dex or args.bubblemaps:
        from src.scouts.dex_scout import run_dex_scan
        run_dex_scan(symbol=args.symbol, force_refresh=args.refresh)
    elif args.liquidity or args.treasury:
        from src.scouts.liquidity_flow import run_liquidity_scan
        run_liquidity_scan(force_refresh=args.refresh)
    elif args.asymmetric or args.alpha:
        run_asymmetric_screening(top_n=args.top, force_refresh=args.refresh)
    elif args.risk or args.risk_audit:
        run_risk_audit()
    elif args.deribit or args.options:
        run_deribit_analysis(currency=args.currency, force_refresh=args.refresh)
    elif args.neutral or args.market_neutral:
        run_market_neutral()
    elif args.daemon:
        run_daemon_loop(interval_sec=args.interval)
    elif args.pnl:
        run_pnl_view()
    elif args.registry:
        run_registry_view()
    elif args.committee:
        run_committee(max_candidates=args.candidates, force_refresh=args.refresh)
    elif args.radar:
        run_emerging_radar(top_n=args.top, force_refresh=args.refresh)
    elif args.sentiment or args.news:
        run_sentiment_analysis(force_refresh=args.refresh)
    elif args.cve:
        run_cve_scoring(force_refresh=args.refresh)
    else:
        # Default: Full weekly cycle
        run_weekly_cycle(top_n=args.top, candidates=args.candidates, force_refresh=args.refresh)


if __name__ == "__main__":
    main()


