from datetime import date
from typing import Any, Dict, Optional

from agent.market_agent import run_market_agent
from services.event_research_service import run_event_research
from services.research_collection_service import default_research_start
from services.financial_compare import financial_highlights
from services.financial_period_service import refresh_newer_financials
from tools.fundamental_tools import query_fundamentals
from tools.scoring_tools import SCORE_MAX, SCORE_TOTAL_MAX, score_rule_fields


def build_alignment_summary(
    market: Dict[str, Any],
    events: Dict[str, Any],
    fundamentals: Dict[str, Any],
) -> Dict[str, Any]:
    """只转述三块已有字段，不新增判断，也不改变分数。"""
    breakdown = market.get("score_breakdown") or {}
    snapshot = fundamentals.get("snapshot") or {}
    report_date = fundamentals.get("report_date") or snapshot.get("report_period")
    announcement_date = snapshot.get("announcement_date")
    evidence_ids = _cited_evidence_ids(events)
    market_as_of = market.get("data_as_of")
    lines = [
        (
            f"行情截止 {market_as_of}，分数 {market.get('score')}/{SCORE_TOTAL_MAX}，"
            f"只来自行情。成交额 {breakdown.get('amount')}/{SCORE_MAX['amount']}，"
            f"换手 {breakdown.get('turnover')}/{SCORE_MAX['turnover']}，"
            f"趋势 {breakdown.get('trend')}/{SCORE_MAX['trend']}。"
        ),
        _score_basis_line(market),
        (
            f"公告新闻 {events.get('start_date')} 至 {events.get('end_date')}，"
            f"状态 {events.get('status')}，证据编号 {'、'.join(evidence_ids) or '无'}。"
        ),
        _financial_line(report_date, announcement_date, fundamentals),
    ]
    if market_as_of and report_date:
        sentence = f"行情截止 {market_as_of}。财务报告期 {report_date}。"
        if fundamentals.get("valuation_date"):
            sentence += f"估值日 {fundamentals['valuation_date']}。"
        lines.append(sentence)
    lines.append(_range_line(market))
    lines.append(_technical_line(market))
    gap_line = _material_gap_line(events)
    if gap_line:
        lines.append(gap_line)
    return {
        "score_source": "market",
        "market_as_of": market_as_of,
        "score": market.get("score"),
        "score_breakdown": {
            "amount": breakdown.get("amount"),
            "turnover": breakdown.get("turnover"),
            "trend": breakdown.get("trend"),
        },
        **score_rule_fields(),
        "events_start": events.get("start_date"),
        "events_end": events.get("end_date"),
        "events_status": events.get("status"),
        "evidence_ids": evidence_ids,
        "financial_report_date": report_date,
        "financial_announcement_date": announcement_date,
        "pe_ttm": fundamentals.get("pe_ttm"),
        "pb": fundamentals.get("pb"),
        "valuation_date": fundamentals.get("valuation_date"),
        "sector": market.get("sector") or {},
        "lines": lines,
    }


def append_material_gaps(summary: str, calls) -> str:
    """模型漏写材料缺口时，把工具里已经写明的那一句补上。"""
    text = summary or ""
    extra = []
    for call in calls or []:
        if not isinstance(call, dict) or call.get("tool") != "query_stock":
            continue
        result = call.get("result") if isinstance(call.get("result"), dict) else {}
        for line in (result.get("alignment") or {}).get("lines") or []:
            if isinstance(line, str) and line.startswith("材料缺口：") and line not in text and line not in extra:
                extra.append(line)
    if not extra:
        return text
    body = text.rstrip()
    return f"{body}\n\n" + "\n".join(extra) if body else "\n".join(extra)


def _material_gap_line(events: Dict[str, Any]) -> str:
    """把未完成的材料写成来源名称。约定不调用的上证e互动单独写明。"""
    gaps = (events.get("report") or {}).get("data_gaps") or []
    named = []
    for gap in gaps:
        text = str(gap)
        if text.startswith("investor_qa"):
            named.append("上证e互动不调用，董秘问答未采集")
        elif text.startswith("model_analysis"):
            continue
        else:
            named.append(text)
    if not named:
        return ""
    return "材料缺口：" + "；".join(named) + "。"


def _financial_line(
    report_date: Optional[str],
    announcement_date: Optional[str],
    fundamentals: Dict[str, Any],
) -> str:
    text = f"财务报告期 {report_date}，公告日 {announcement_date}"
    bits = []
    if fundamentals.get("pe_ttm") is not None:
        bits.append(f"市盈率(TTM) {fundamentals['pe_ttm']:.2f}")
    if fundamentals.get("pb") is not None:
        bits.append(f"市净率 {fundamentals['pb']:.2f}")
    if bits:
        text += "，" + "，".join(bits)
        if fundamentals.get("valuation_date"):
            text += f"，估值日 {fundamentals['valuation_date']}"
    return text + "，不参与分数。"


def _score_basis_line(market: Dict[str, Any]) -> str:
    factors = market.get("factors") or {}
    breakdown = market.get("score_breakdown") or {}
    sentences = []
    if factors.get("amount_ratio_1d") is not None:
        sentences.append(
            f"成交额为前一日的 {factors['amount_ratio_1d']:.2f} 倍，得 {breakdown.get('amount')} 分"
        )
    if factors.get("turnover_ma5") is not None:
        sentences.append(
            f"5日换手 {factors['turnover_ma5'] * 100:.2f}%，得 {breakdown.get('turnover')} 分"
        )
    if factors.get("close") is not None and factors.get("MA20") is not None:
        distance = ""
        if factors.get("distance_ma20") is not None:
            distance = f"，距 MA20 {_format_pct(factors['distance_ma20'])}"
        ma10 = ""
        if factors.get("MA10") is not None:
            ma10 = f"，MA10 {factors['MA10']:.2f}"
        sentences.append(
            f"收盘 {factors['close']:.2f}{ma10}，MA20 {factors['MA20']:.2f}"
            f"{distance}，得 {breakdown.get('trend')} 分"
        )
    kdj = _kdj_text(factors)
    if kdj:
        sentences.append(f"{kdj}，不参与分数")
    if not sentences:
        return "分数对应的成交额、换手和均线未取得。"
    return "。".join(sentences) + "。"


def _kdj_text(factors: Dict[str, Any]) -> str:
    if factors.get("kdj_k") is None or factors.get("kdj_d") is None:
        return ""
    cross = {"golden": "金叉", "dead": "死叉"}.get(factors.get("kdj_cross"), "无交叉")
    text = f"KDJ {cross}，K {factors['kdj_k']:.1f}，D {factors['kdj_d']:.1f}"
    if factors.get("kdj_j") is not None:
        text += f"，J {factors['kdj_j']:.1f}"
    return text


def _range_line(market: Dict[str, Any]) -> str:
    factors = market.get("factors") or {}
    sector = market.get("sector") or {}
    industry = sector.get("industry") or "未取得"
    parts = []
    if factors.get("return_5d") is not None:
        parts.append(f"个股近5日 {_format_pct(factors['return_5d'])}")
    if sector.get("return_5d") is not None:
        parts.append(
            f"{industry}近5日 {_format_pct(sector['return_5d'])}"
            f"（{sector.get('base_date')} 至 {sector.get('as_of')}）"
        )
    else:
        parts.append(f"{industry}近5日未取得")
    if factors.get("return_20d") is not None:
        parts.append(f"个股近20日 {_format_pct(factors['return_20d'])}")
    if sector.get("return_20d") is not None:
        parts.append(
            f"{industry}近20日 {_format_pct(sector['return_20d'])}"
            f"（{sector.get('base_date_20d')} 至 {sector.get('as_of')}）"
        )
    if factors.get("drawdown_60d") is not None:
        parts.append(f"60日回撤 {_format_pct(factors['drawdown_60d'])}")
    strength = []
    if factors.get("relative_strength_5d") is not None:
        strength.append(f"5日 {_format_pct(factors['relative_strength_5d'])}")
    if factors.get("relative_strength_20d") is not None:
        strength.append(f"20日 {_format_pct(factors['relative_strength_20d'])}")
    if factors.get("relative_strength_matched") and strength:
        parts.append(
            "相对强弱" + "、".join(strength)
            + f"（相对全市场中位数，因子日 {market.get('data_as_of')}）"
        )
    elif factors.get("relative_strength_matched") is False and factors.get("return_5d") is not None:
        parts.append(f"相对强弱未计算，缺少 {market.get('data_as_of')} 的全市场中位数")
    return "，".join(parts) + "。不参与分数。"


def _technical_line(market: Dict[str, Any]) -> str:
    factors = market.get("factors") or {}
    cross = {"golden": "金叉", "dead": "死叉"}.get(factors.get("macd_cross"), "无交叉")
    bits = []
    if factors.get("macd_dif") is not None and factors.get("macd_dea") is not None:
        hist = factors.get("macd_hist")
        hist_text = f"，柱 {hist:.2f}" if hist is not None else ""
        bits.append(
            f"MACD {cross}，DIF {factors['macd_dif']:.2f}，"
            f"DEA {factors['macd_dea']:.2f}{hist_text}"
        )
    if factors.get("rsi6") is not None:
        bits.append(f"RSI6 {factors['rsi6']:.1f}")
    if not bits:
        return "MACD 和 RSI 未取得。不参与分数。"
    return "，".join(bits) + "。不参与分数。"


def _format_pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def _cited_evidence_ids(events: Dict[str, Any]):
    report = events.get("report") or {}
    cited = []
    for section in ("key_events", "positive_factors", "risk_factors"):
        for item in report.get(section) or []:
            for evidence_id in item.get("evidence_ids") or []:
                if evidence_id not in cited:
                    cited.append(evidence_id)
    if cited:
        return cited
    return [
        item.get("evidence_id")
        for item in events.get("evidence") or []
        if item.get("evidence_id")
    ]


def run_stock_report(
    stock: str,
    as_of: Optional[str] = None,
    explain: bool = False,
    use_model: bool = True,
    include_counterparties: bool = False,
) -> Dict[str, Any]:
    """单股报告。没问供应商时只做行情和近三年财务；问了供应商才检索原文。分数只来自行情。"""
    market = run_market_agent(stock=stock, as_of=as_of, explain=explain)
    if market.get("status") in {"invalid", "not_found", "ambiguous", "no_data"} and not market.get("code"):
        market["task_type"] = "stock_report"
        market["score_source"] = "market"
        return market

    code = market.get("code") or stock
    name = market.get("name")
    end = as_of or date.today().isoformat()
    start = default_research_start(end)
    if include_counterparties:
        try:
            events = run_event_research(
                stock_code=code,
                stock_name=name,
                start_date=start,
                end_date=end,
                use_model=use_model,
                include_counterparties=True,
            )
        except Exception as exc:
            events = {
                "status": "failed",
                "stock_code": code,
                "stock_name": name,
                "message": f"{type(exc).__name__}: {exc}",
            }
    else:
        events = {
            "status": "skipped",
            "stock_code": code,
            "stock_name": name,
            "evidence": [],
            "report": {"data_gaps": []},
        }
    fundamentals = query_fundamentals(
        stock=code,
        as_of=market.get("data_as_of") or as_of,
    )
    if include_counterparties:
        local_period = (fundamentals.get("snapshot") or {}).get("report_period") or fundamentals.get("report_date")
        refreshed = refresh_newer_financials(
            code,
            local_period,
            events.get("evidence") or [],
        )
        if refreshed.get("status") == "updated":
            fundamentals = query_fundamentals(
                stock=code,
                as_of=market.get("data_as_of") or as_of,
            )
        fundamentals["refresh_status"] = refreshed.get("status")
    else:
        fundamentals["comparison"] = financial_highlights(
            code,
            as_of=market.get("data_as_of") or as_of,
        )
        fundamentals["refresh_status"] = "skipped"
    alignment = build_alignment_summary(market, events, fundamentals)
    statuses = [market.get("status"), fundamentals.get("status")]
    if include_counterparties:
        statuses.append(events.get("status"))
    if all(item == "completed" for item in statuses):
        status = "completed"
    elif any(item in {"completed", "partial"} for item in statuses):
        status = "partial"
    else:
        status = market.get("status") or "failed"
    return {
        "status": status,
        "task_type": "stock_report",
        "code": code,
        "name": name,
        "score": market.get("score"),
        "score_breakdown": market.get("score_breakdown"),
        **score_rule_fields(),
        "data_as_of": market.get("data_as_of"),
        "score_source": "market",
        "sector": market.get("sector"),
        "alignment": alignment,
        "market": market,
        "events": events,
        "fundamentals": fundamentals,
        "show_counterparties": include_counterparties,
    }
