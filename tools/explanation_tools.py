from typing import Any, Dict, List

from tools.scoring_tools import SCORE_MAX


def explain_stock_score(stock: Dict[str, Any]) -> Dict[str, Any]:
    """根据已计算的因子和分项得分生成可追溯的规则解释。"""
    factors = stock.get("factors", {})
    breakdown = stock.get("score_breakdown") or {}
    reasons: List[str] = []

    amount = factors.get("amount_ratio_1d")
    if amount is not None:
        if amount > 1.5:
            reasons.append(
                f"成交额为前一交易日的{amount:.2f}倍，获得{breakdown.get('amount', 0)}分，该项满分{SCORE_MAX['amount']}"
            )
        elif amount >= 1.2:
            reasons.append(
                f"成交额为前一交易日的{amount:.2f}倍，获得{breakdown.get('amount', 0)}分，该项满分{SCORE_MAX['amount']}"
            )
        elif amount >= 1.0:
            reasons.append(
                f"成交额较前一交易日增加{(amount - 1) * 100:.1f}%，获得{breakdown.get('amount', 0)}分，该项满分{SCORE_MAX['amount']}"
            )
        else:
            reasons.append(
                f"成交额为前一交易日的{amount:.2f}倍，该项获得{breakdown.get('amount', 0)}分，该项满分{SCORE_MAX['amount']}"
            )

    turnover = factors.get("turnover_ma5")
    if turnover is not None:
        reasons.append(
            f"5日平均换手率为{turnover:.2%}，该项获得{breakdown.get('turnover', 0)}分，该项满分{SCORE_MAX['turnover']}"
        )

    close = stock.get("price", factors.get("close"))
    ma10 = factors.get("MA10")
    ma20 = factors.get("MA20")
    if close is not None and ma20 is not None and close > ma20:
        reasons.append(
            f"收盘价{close:.2f}高于MA20 {ma20:.2f}，趋势项获得{breakdown.get('trend', 0)}分，该项满分{SCORE_MAX['trend']}"
        )
    elif close is not None and ma10 is not None and ma20 is not None and close > ma10:
        reasons.append(
            f"收盘价{close:.2f}高于MA10 {ma10:.2f}但未高于MA20 {ma20:.2f}，趋势项获得{breakdown.get('trend', 0)}分，该项满分{SCORE_MAX['trend']}"
        )
    else:
        reasons.append(f"均线趋势项获得{breakdown.get('trend', 0)}分，该项满分{SCORE_MAX['trend']}")

    return {
        "total_score": stock.get("score"),
        "reasons": reasons,
        "technical_notes": _technical_notes(factors),
        "rule_version": "v1",
    }


def _fmt_number(value: Any, digits: int) -> str:
    if value is None:
        return "无数据"
    return f"{float(value):.{digits}f}"


def _cross_label(value: Any) -> str:
    labels = {"golden": "金叉", "dead": "死叉", "none": "无交叉"}
    if value in labels:
        return labels[value]
    if value is None:
        return "无数据"
    return str(value)


def _has_any(factors: Dict[str, Any], fields: List[str]) -> bool:
    return any(field in factors for field in fields)


def _technical_notes(factors: Dict[str, Any]) -> List[str]:
    """描述已经算好的 MACD、RSI、KDJ。这些句子不改变总分。"""
    notes: List[str] = []
    if _has_any(factors, ["macd_dif", "macd_dea", "macd_hist", "macd_cross"]):
        notes.append(
            "MACD DIF "
            f"{_fmt_number(factors.get('macd_dif'), 4)}，DEA "
            f"{_fmt_number(factors.get('macd_dea'), 4)}，柱 "
            f"{_fmt_number(factors.get('macd_hist'), 4)}，"
            f"{_cross_label(factors.get('macd_cross'))}。不计入总分。"
        )
    if "rsi6" in factors:
        notes.append(
            f"RSI6 {_fmt_number(factors.get('rsi6'), 2)}。不计入总分。"
        )
    if _has_any(factors, ["kdj_k", "kdj_d", "kdj_j", "kdj_cross"]):
        notes.append(
            "KDJ K "
            f"{_fmt_number(factors.get('kdj_k'), 2)}，D "
            f"{_fmt_number(factors.get('kdj_d'), 2)}，J "
            f"{_fmt_number(factors.get('kdj_j'), 2)}，"
            f"{_cross_label(factors.get('kdj_cross'))}。不计入总分。"
        )
    return notes
