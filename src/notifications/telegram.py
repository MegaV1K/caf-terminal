"""
Telegram notification module for CAF-Terminal.
Sends summaries after each committee or radar run.

Setup:
1. Create a bot via @BotFather → get TELEGRAM_BOT_TOKEN
2. Start a conversation with your bot → get your TELEGRAM_CHAT_ID
   (or send a message and check https://api.telegram.org/bot<TOKEN>/getUpdates)
3. Add to .env:
   TELEGRAM_BOT_TOKEN=1234567890:AAxxxxxx
   TELEGRAM_CHAT_ID=123456789

Usage:
    from src.notifications.telegram import notify, notify_committee_results
    notify("CAF Radar finished — 12 signals found")
    notify_committee_results(reports)
"""

import os
import re
from html import escape
from typing import Any, Dict, List, Optional
import requests
from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


def notify(message: str, parse_mode: str = "HTML") -> bool:
    """
    Sends a message to the configured Telegram chat.
    Returns True on success, False on failure.
    Includes fallback to plain text if HTML parsing fails.
    """
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False

    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": parse_mode,
            },
            timeout=10,
        )
        if not resp.ok and parse_mode == "HTML":
            # Fallback to plain text if HTML parsing or unsupported characters failed
            clean_text = re.sub(r"<[^>]+>", "", message)
            resp = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": clean_text,
                },
                timeout=10,
            )
        if not resp.ok:
            print(f"[Telegram] Failed: {resp.status_code} — {resp.text[:200]}")
            return False
        return True
    except Exception as e:
        print(f"[Telegram] Error: {e}")
        return False


def notify_committee_results(reports: List[Any]) -> None:
    """
    Sends a formatted Telegram summary of Investment Committee verdicts.
    Always notifies the user about committee deliberations.
    """
    if not reports:
        return

    full_cafs  = [r for r in reports if r.verdict.value == "FULL_CAF"]
    incubators = [r for r in reports if r.verdict.value == "INCUBATOR"]
    passes     = [r for r in reports if r.verdict.value == "PASS"]

    lines = ["<b>🏛️ CAF-Terminal | Заседание Инвестиционного Комитета</b>\n"]

    if full_cafs:
        lines.append("🔴 <b>FULL CAF — Срочный глубокий анализ:</b>")
        for r in full_cafs:
            lines.append(
                f"  • <b>{r.signal.symbol}</b> ({r.signal.name}) "
                f"— {r.signal.signal_type} | Уверенность: {r.conviction_score:.0f}%"
            )

    if incubators:
        lines.append("\n📋 <b>INCUBATOR — Добавить в портфель наблюдения:</b>")
        for r in incubators:
            lines.append(
                f"  • <b>{r.signal.symbol}</b> ({r.signal.name}) "
                f"— {r.signal.signal_type} | Уверенность: {r.conviction_score:.0f}%"
            )

    if passes and not full_cafs and not incubators:
        lines.append("⚪ <b>Все кандидаты отклонены (PASS):</b>")
        for r in passes:
            lines.append(f"  • <b>{r.signal.name}</b> ({r.signal.symbol}) — риски превышают потенциал")
        lines.append("\n<i>💡 Качественных точек входа в этом цикле не найдено. Капитал защищён от сомнительных токенов.</i>")
    elif passes:
        lines.append(f"\n⚪ <b>Отклонено:</b> {', '.join(r.signal.symbol for r in passes)}")

    lines.append(f"\n<i>Всего рассмотрено сигналов: {len(reports)}</i>")
    message = "\n".join(lines)
    sent = notify(message)
    if sent:
        print("[Telegram] Уведомление отправлено.")


def notify_radar_results(candidates: List[Dict[str, Any]], top_n: int = 5) -> None:
    """Sends top radar findings as a Telegram notification."""
    if not candidates:
        return

    lines = ["<b>📡 CAF-Terminal | Emerging Radar (Топ-Недели)</b>\n"]
    lines.append(f"Топ-{top_n} проектов по скорингу и ончейн-динамике:\n")

    for i, c in enumerate(candidates[:top_n], 1):
        tvl = f"${c.get('tvl', 0):,.0f}" if c.get("tvl") else "N/A"
        c7d = c.get('change_7d', 0)
        c7d_str = f"+{c7d:.1f}%" if c7d > 0 else f"{c7d:.1f}%"
        score = c.get("radar_score", 0)
        lines.append(
            f"{i}. <b>{c.get('symbol', '?')}</b> {c.get('name', '')} "
            f"({c.get('category', 'DeFi')})\n"
            f"   TVL: {tvl} (7d: {c7d_str}) | Score: <b>{score}</b>"
        )

    lines.append(f"\n<i>Полный отчёт сохранён в reports/</i>")
    notify("\n".join(lines))


def notify_daily_flash(anomalies: List[Dict[str, Any]]) -> None:
    """Sends immediate alert if daily flash anomalies are detected."""
    if not anomalies:
        return

    lines = ["<b>⚡ CAF-Terminal | Дневной сенсор: Обнаружены аномалии!</b>\n"]
    for a in anomalies[:5]:
        reason = a.get("reason", "Всплеск метрик")
        metric = a.get("metric_str", "")
        lines.append(f"• <b>{a.get('name')}</b> ({a.get('symbol')}) — {reason}: <code>{metric}</code>")

    lines.append("\n<i>Запустите 'python main.py --committee' для вынесения вердикта.</i>")
    notify("\n".join(lines))


def notify_daily_heartbeat(
    anomalies: List[Dict[str, Any]],
    buy_triggers: List[Dict[str, Any]],
    options_alerts: Optional[List[Dict[str, Any]]] = None,
    sentiment: Optional[Dict[str, Any]] = None,
    custodian_signals: Optional[List[Dict[str, Any]]] = None,
    mm_signals: Optional[List[Dict[str, Any]]] = None,
    dex_signals: Optional[List[Dict[str, Any]]] = None,
    liquidity_flow: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Sends daily status report to Telegram.
    If anomalies, buy_triggers, options_alerts, sentiment, custodian, MM, or DEX signals exist -> highlights them.
    If calm -> confirms portfolio health and status.
    """
    from datetime import datetime
    lines = ["<b>⚡ CAF-Terminal | Ежедневный Утренний Отчёт</b>\n"]

    if custodian_signals:
        lines.append("🔍 <b>Сигналы предлистинга (Кастодианы BitGo/Coinbase):</b>")
        for cs in custodian_signals[:3]:
            c_name = escape(str(cs.get("custodian", "")))
            c_asset = escape(str(cs.get("asset_detected", "")))
            c_st = escape(str(cs.get("status", "")))
            c_title = escape(str(cs.get("pr_title", "")[:60]))
            lines.append(f"  • <b>{c_name}</b>: токен <code>{c_asset}</code> ({c_st}, {cs['confidence_pct']:.0f}%) -> <i>{c_title}</i>")
        lines.append("")

    if mm_signals:
        lines.append("🏦 <b>Ончейн-потоки маркетмейкеров (Wintermute/DWF):</b>")
        for ms in mm_signals[:3]:
            amt = ms.get("amount", 0.0)
            amt_str = f"{amt:,.0f}" if amt < 1_000_000 else f"{amt / 1_000_000:.2f}M"
            mm_name = escape(str(ms.get("mm_name", "")))
            mm_sym = escape(str(ms.get("symbol", "")))
            mm_dir = escape(str(ms.get("direction", "")))
            lines.append(f"  • <b>{mm_name}</b>: <code>{mm_sym}</code> ({amt_str}) -> <i>{mm_dir}</i>")
        lines.append("")

    if dex_signals:
        lines.append("💧 <b>DEX-ликвидность (DexScreener / Холдеры):</b>")
        for dx in dex_signals[:3]:
            dx_sym = escape(str(dx.get("symbol", "")))
            dx_chain = escape(str(dx.get("chain_id", "")))
            ha = dx.get("holder_audit") or {}
            dx_risk = escape(str(ha.get("concentration_risk", "UNKNOWN")))
            lines.append(f"  • <b>{dx_sym}</b> ({dx_chain}): ликв. <code>${dx['liquidity_usd']:,.0f}</code> | Риск: <i>{dx_risk}</i>")
        lines.append("")

    if liquidity_flow:
        from src.scouts.liquidity_flow import format_liquidity_telegram_lines
        lines.extend(format_liquidity_telegram_lines(liquidity_flow))

    if sentiment:
        fng = sentiment.get("fear_and_greed", {})
        val = fng.get("value", 50)
        cls_name = escape(str(fng.get("classification", "Neutral")))
        avg7d = fng.get("historical_7d_avg", 50.0)
        lines.append(f"🌡️ <b>Сентимент (Fear & Greed):</b> <b>{val}/100</b> ({cls_name}, 7d ср: {avg7d})")
        if sentiment.get("alerts"):
            for al in sentiment["alerts"][:2]:
                curr_str = escape(", ".join(al.get("currencies", [])))
                al_type = escape(str(al.get("type", "")))
                al_title = escape(str(al.get("title", "")))
                lines.append(f"  • ⚠️ <b>{al_type}</b> ({curr_str}): {al_title}")
        lines.append("")

    if options_alerts:
        lines.append("📈 <b>Опционные уровни Pinning (Deribit):</b>")
        for oa in options_alerts[:4]:
            oa_asset = escape(str(oa.get("asset", "")))
            oa_inst = escape(str(oa.get("instrument", "")))
            oa_react = escape(str(oa.get("reaction", "")))
            lines.append(f"  • <b>{oa_asset}</b> (${oa['spot_price']:,.0f}): в {oa['distance_pct']:.1f}% от <code>{oa_inst}</code> (${oa['pinning_level']:,.0f})")
            lines.append(f"    -> <i>{oa_react}</i>")
        lines.append("")

    if buy_triggers:
        lines.append("🎯 <b>Вход в зоны добора (Buy Zones):</b>")
        for bt in buy_triggers:
            c_str = f"${bt['current_price']:.2f}" if bt['current_price'] >= 1.0 else f"${bt['current_price']:.3f}"
            bt_sym = escape(str(bt.get("symbol", "")))
            bt_zone = escape(str(bt.get("buy_zone", "")))
            lines.append(f"  • <b>{bt_sym}</b> ({c_str}, откат {bt['pullback_pct']:+.1f}%): Dry Powder <b>{bt['dry_powder']:.1f}%</b> -> <i>{bt_zone}</i>")
        lines.append("")

    if anomalies:
        lines.append("🚨 <b>Рыночные аномалии за 24ч:</b>")
        for a in anomalies[:5]:
            a_name = escape(str(a.get("name", "")))
            a_sym = escape(str(a.get("symbol", "")))
            a_reason = escape(str(a.get("reason", "")))
            a_metric = escape(str(a.get("metric_str", "")))
            lines.append(f"  • <b>{a_name}</b> ({a_sym}): {a_reason} — <code>{a_metric}</code>")
        lines.append("")

    if not anomalies and not buy_triggers:
        lines.append("🟢 <b>Рыночный фон стабилен:</b>")
        lines.append("  • Аномальных скачков TVL (&gt;25%) и объёмов не обнаружено.")
        lines.append("  • Цены портфеля находятся вне лимитных сеток накопления.")

    try:
        from src.database.registry import CAFRegistry
        reg = CAFRegistry()
        p = reg.get_active_portfolio()
        total_deployed = sum(a.get("target_weight", 0) for a in p) if p else 0.0
        lines.append(f"\n📊 <b>Статус портфеля:</b> {len(p)} активов в мониторинге")
        lines.append(f"• Аллокация альтов: <b>{total_deployed:.1f}%</b> | Буфер кэша (USDC): <b>{max(0.0, round(100.0 - total_deployed, 1)):.1f}%</b>")
    except Exception:
        pass

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"\n<i>Время сверки: {now_str}</i>")
    notify("\n".join(lines))


def notify_audit_results(audit_summary: Dict[str, Any]) -> None:
    """Sends monthly portfolio audit results to Telegram."""
    total = audit_summary.get("total_assets", 0)
    promotions = audit_summary.get("promotions", [])
    demotions = audit_summary.get("demotions", [])
    active_dev = audit_summary.get("active_dev_count", 0)

    lines = ["<b>🔍 CAF-Terminal | Ежемесячный Аудит Портфеля</b>\n"]
    lines.append(f"• Проверено активов в базе: <b>{total}</b>")
    lines.append(f"• Активная разработка (GitHub): <b>{active_dev}</b> проектов\n")

    if promotions:
        lines.append("📈 <b>Повышение статуса / Переход в Core:</b>")
        for p in promotions:
            lines.append(f"  • <b>{p['symbol']}</b>: {p['old_tier']} ➔ <b>{p['new_tier']}</b> (Score: {p['score']})")

    if demotions:
        lines.append("\n📉 <b>Предупреждение / Снижение тира:</b>")
        for d in demotions:
            lines.append(f"  • <b>{d['symbol']}</b>: {d['old_tier']} ➔ <b>{d['new_tier']}</b> ({d.get('reason', '')})")

    if not promotions and not demotions:
        lines.append("✅ <i>Все фундаментальные тезисы подтверждены. Изменений в структуре тиров нет.</i>")

    lines.append("\n<i>Полный аудит сохранён в reports/</i>")
    notify("\n".join(lines))


def notify_rebalance_results(rebalance_summary: Dict[str, Any]) -> None:
    """Sends quarterly rebalancing recommendations to Telegram."""
    avg_pnl = rebalance_summary.get("avg_pnl", 0.0)
    targets_hit = rebalance_summary.get("targets_hit", [])
    drawdowns = rebalance_summary.get("drawdowns", [])

    lines = ["<b>⚖️ CAF-Terminal | Квартальная Ребалансировка и PnL</b>\n"]
    sign = "+" if avg_pnl > 0 else ""
    lines.append(f"• Средняя доходность портфеля: <b>{sign}{avg_pnl:.1f}%</b>\n")

    if targets_hit:
        lines.append("🎯 <b>Целевая цена достигнута (Take Profit):</b>")
        for t in targets_hit:
            lines.append(f"  • <b>{t['symbol']}</b>: PnL <b>+{t['pnl']:.1f}%</b> (Текущая: ${t['current']:.2f} / Цель: ${t['target']:.2f})")

    if drawdowns:
        lines.append("\n⚠️ <b>Глубокая просадка (Проверить тезис):</b>")
        for d in drawdowns:
            lines.append(f"  • <b>{d['symbol']}</b>: PnL <b>{d['pnl']:.1f}%</b>")

    lines.append("\n<b>Рекомендуемое распределение капитала:</b>")
    lines.append("• Core: <b>55%</b> | High Conviction: <b>30%</b> | Incubator: <b>15%</b>")
    lines.append("\n<i>Полный отчёт: reports/</i>")
    notify("\n".join(lines))


def notify_portfolio_registry(active_portfolio: List[Dict[str, Any]], watchlist_count: int) -> None:
    """Sends current active portfolio card to Telegram with Valuation & Tactical Deployments."""
    from src.scoring.valuation import ValuationEngine

    val_ratings = {
        a["symbol"]: ValuationEngine.evaluate_entry(
            symbol=a["symbol"],
            name=a["name"],
            tier=a["tier"],
            cluster=a.get("cluster") or a.get("sector") or "",
            fundamental_score=a["score"] or 70.0,
            target_weight=a.get("target_weight") or 0.0,
        )
        for a in active_portfolio
    }

    core = [a for a in active_portfolio if a['tier'] in ('Core', 'Core Candidate')]
    high_conv = [a for a in active_portfolio if a['tier'] == 'High Conviction']
    incubator = [a for a in active_portfolio if a['tier'] in ('Invest', 'Incubator')]

    total_target = sum(r.target_weight for r in val_ratings.values())
    total_deployed = sum(r.deployed_weight for r in val_ratings.values())
    total_dry_powder = sum(r.dry_powder_weight for r in val_ratings.values())
    structural_cash = max(0.0, round(100.0 - total_target, 1))

    lines = ["<b>💼 CAF-Terminal | Институциональный Портфель (20 активов)</b>\n"]

    if core:
        core_sum = sum(a.get("target_weight", 0) or 0 for a in core)
        lines.append(f"🟢 <b>Core ({core_sum:.1f}% Target):</b>")
        for a in core:
            vr = val_ratings[a["symbol"]]
            lines.append(f"  • <b>{vr.symbol}</b> — Цель: <b>{vr.target_weight:.1f}%</b> (Развёрнуто: {vr.deployed_weight:.1f}%) | {vr.entry_signal} <i>[{vr.cluster}]</i>")

    if high_conv:
        hc_sum = sum(a.get("target_weight", 0) or 0 for a in high_conv)
        lines.append(f"\n🔵 <b>High Conviction ({hc_sum:.1f}% Target):</b>")
        for a in high_conv:
            vr = val_ratings[a["symbol"]]
            lines.append(f"  • <b>{vr.symbol}</b> — Цель: <b>{vr.target_weight:.1f}%</b> (Развёрнуто: {vr.deployed_weight:.1f}%) | {vr.entry_signal} <i>[{vr.cluster}]</i>")

    if incubator:
        inc_sum = sum(a.get("target_weight", 0) or 0 for a in incubator)
        lines.append(f"\n🟡 <b>Incubator ({inc_sum:.1f}% Target):</b>")
        for a in incubator:
            vr = val_ratings[a["symbol"]]
            lines.append(f"  • <b>{vr.symbol}</b> — Цель: <b>{vr.target_weight:.1f}%</b> (Развёрнуто: {vr.deployed_weight:.1f}%) | {vr.entry_signal} <i>[{vr.cluster}]</i>")

    lines.append(f"\n📊 <b>Тактическое развёртывание:</b>")
    lines.append(f"• Фактически развёрнуто: <b>{total_deployed:.1f}%</b>")
    lines.append(f"• Тактический Dry Powder под сетки: <b>{total_dry_powder:.1f}%</b>")
    lines.append(f"• Базовый кэш (USDC): <b>{structural_cash:.1f}%</b>")
    lines.append(f"• Совокупная ликвидность: <b>{round(structural_cash + total_dry_powder, 1):.1f}%</b>")
    lines.append(f"\n• Активов в портфеле: <b>{len(active_portfolio)} / 20</b> | Watchlist: <b>{watchlist_count}</b>")
    lines.append("\n<i>Полный отчет: reports/caf_portfolio_registry.md</i>")
    notify("\n".join(lines))


def notify_pnl_summary(pnl_data: List[Dict[str, Any]]) -> None:
    """Sends PnL performance table to Telegram."""
    if not pnl_data:
        return
    lines = ["<b>📊 CAF-Terminal | Доходность Портфеля (PnL)</b>\n"]
    for p in pnl_data:
        pnl = p.get('pnl_pct')
        sign = "+" if pnl and pnl > 0 else ""
        pnl_str = f"{sign}{pnl:.1f}%" if pnl is not None else "—"
        cur_str = f"${p['current_price']:.3f}" if p.get('current_price') else "—"
        e_str = f"${p['entry_price']:.3f}" if p.get('entry_price') else "—"
        lines.append(f"• <b>{p['symbol']}</b> ({p['tier']}): <b>{pnl_str}</b> (Вход: {e_str} / Текущая: {cur_str})")
    notify("\n".join(lines))

