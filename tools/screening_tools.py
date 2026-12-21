from pathlib import Path
from typing import Any, Dict, List, Optional

import re

import pandas as pd

from tools.score_history import HISTORY_DIR, remember_score_list
from tools.scoring_tools import calculate_scores, score_rule_fields


BASE_DIR = Path(__file__).resolve().parents[1]
FACTOR_FILE = BASE_DIR / "data" / "stock_factor_daily.csv"


def append_score_roster(summary: str, calls: List[Dict[str, Any]]) -> str:
    """书面回答漏掉达标股票时，补上全部代码、名称和三项分数。"""
    for call in calls:
        if call.get("tool") != "screen_stocks":
            continue
        result = call.get("result") or {}
        if not isinstance(result, dict) or result.get("min_score") is None:
            continue
        stocks = result.get("stocks") or []
        text = summary or ""
        if stocks and all(str(stock.get("code")) in text for stock in stocks):
            continue
        if result.get("history_slice") and not stocks:
            message = result.get("message") or ""
            if message and message not in text:
                return text.rstrip() + "\n\n" + message
            continue
        lines = []
        for stock in stocks:
            breakdown = stock.get("score_breakdown") or {}
            lines.append(
                f"{stock.get('code')} {stock.get('name')} {stock.get('score')}"
                f"（成交额{breakdown.get('amount')}，换手{breakdown.get('turnover')}，趋势{breakdown.get('trend')}）"
            )
        if result.get("history_slice"):
            previous = (result.get("history") or {}).get("previous_as_of") or ""
            heading = (
                f"相较{previous}{result.get('slice_label')}{result.get('min_score')}分的股票，"
                f"共{len(stocks)}只，行情截止{result.get('data_as_of')}。"
            )
        else:
            heading = (
                f"达到{result.get('min_score')}分的全部股票，共{len(stocks)}只，"
                f"行情截止{result.get('data_as_of')}。"
            )
        note = (
            f"\n\n{heading}分数是成交额、换手、趋势三项相加：\n"
            + "\n".join(lines)
        )
        return text.rstrip() + note
    return summary or ""


def append_shortlist_context(summary: str, calls: List[Dict[str, Any]]) -> str:
    """书面回答漏掉短线候选的公告或财务时，按原数补上。分数线名单不补。"""
    text = summary or ""
    for call in calls:
        if call.get("tool") != "screen_stocks":
            continue
        result = call.get("result") or {}
        if not isinstance(result, dict) or result.get("min_score") is not None:
            continue
        stocks = [
            stock for stock in result.get("stocks") or []
            if stock.get("financial_summary") or stock.get("filing_highlights")
        ]
        missing = [stock for stock in stocks if not _context_written(text, stock)]
        if not missing:
            continue
        lines = [_context_line(stock) for stock in missing]
        text = text.rstrip() + "\n\n短线候选附带的公告和财务，不参与分数：\n" + "\n".join(lines)
    return text


def _context_written(text: str, stock: Dict[str, Any]) -> bool:
    marker = f"{stock.get('code')} {stock.get('name')}"
    position = text.find(marker)
    if position < 0:
        return False
    tail = text[position:]
    summary = stock.get("financial_summary") or {}
    periods = summary.get("periods") or []
    if periods:
        marker_text = periods[-1].get("text") or ""
        if marker_text and marker_text not in tail:
            return False
    else:
        revenue = summary.get("revenue")
        if revenue is not None and _plain_number(revenue) not in tail:
            return False
    for item in (stock.get("filing_highlights") or {}).get("items") or []:
        figures = item.get("key_figures")
        if figures and figures not in tail:
            return False
    return True


def _context_line(stock: Dict[str, Any]) -> str:
    summary = stock.get("financial_summary") or {}
    parts = [f"{stock.get('code')} {stock.get('name')} {stock.get('score')}"]
    periods = summary.get("periods") or []
    if periods:
        bits = [f"{item.get('title')}：{item.get('text')}" for item in periods if item.get("text")]
        parts.append("财务：" + "；".join(bits))
    elif summary.get("status") in {"no_data", "failed"}:
        parts.append(summary.get("message") or "近3年财务没有取到。")
    elif summary:
        parts.append(
            "财务：报告期"
            f"{summary.get('report_period') or '未知'}，"
            f"营业收入{_plain_number(summary.get('revenue'))}，"
            f"净利润{_plain_number(summary.get('net_profit'))}"
        )
    for gap in summary.get("gaps") or []:
        parts.append(gap)
    filings = stock.get("filing_highlights") or {}
    if filings.get("status") == "failed":
        parts.append(filings.get("message") or "公告没有取到")
    for item in filings.get("items") or []:
        published = str(item.get("published_at") or "")[:10]
        line = f"公告：{item.get('title')}"
        if published:
            line += f"（{published}）"
        if item.get("key_figures"):
            line += f"。{item['key_figures']}"
        parts.append(line)
    return "。".join(parts)


def _plain_number(value: Any) -> str:
    if value is None:
        return "未取得"
    if isinstance(value, float):
        return format(value, "f").rstrip("0").rstrip(".")
    return str(value)


def score_floor_from_query(query: str) -> Optional[int]:
    """从提问里读取分数线。90分以上、不低于90分、全市场90分，都表示总分达到该分数。"""
    text = query or ""
    patterns = (
        r"(\d{1,3})\s*分(?:及以上|以上|起)",
        r"(?:不低于|不少于|至少|达到)\s*(\d{1,3})\s*分",
        r"全市场\s*(\d{1,3})\s*分",
    )
    for pattern in patterns:
        matched = re.search(pattern, text)
        if not matched:
            continue
        value = int(matched.group(1))
        if 0 <= value <= 100:
            return value
    return None


def screen_candidates(
    as_of: Optional[str] = None,
    top_n: int = 10,
    factor_file: Path = FACTOR_FILE,
    min_score: Optional[int] = None,
    history_dir: Path = HISTORY_DIR,
) -> Dict[str, Any]:
    """读取因子数据，使用公共评分函数筛选候选股票。

    给出 min_score 时返回全部达到该分数的股票。否则仍按 top_n 取前几名，最多 100 名。
    """

    if min_score is None and (top_n < 1 or top_n > 100):
        raise ValueError("top_n must be between 1 and 100")
    if min_score is not None and not 0 <= int(min_score) <= 100:
        raise ValueError("min_score must be between 0 and 100")

    df = pd.read_csv(
        factor_file,
        dtype={"code": str}
    )

    required = {
        "date",
        "code",
        "name",
        "close",
        "amount_ratio_1d",
        "turnover_ma5",
        "MA10",
        "MA20",
    }

    missing = sorted(required.difference(df.columns))

    if missing:
        raise ValueError(
            "missing factor columns: " + ", ".join(missing)
        )

    data_as_of = str(df["date"].max())

    if as_of is not None:
        available = df[df["date"] <= str(as_of)]

        if available.empty:
            return {
                "status": "no_data",
                "data_as_of": None,
                "stocks": [],
                "missing_fields": ["date"],
            }

        data_as_of = str(available["date"].max())
        df = available

    # 取实际数据日期对应的股票
    latest = df[df["date"] == data_as_of].copy()

    # 排除名称中包含 ST 的股票
    normalized_names = (
        latest["name"]
        .fillna("")
        .astype(str)
        .str.upper()
        .str.replace(" ", "", regex=False)
    )
    latest = latest[~normalized_names.str.contains("ST", na=False)]

    # 排除评分所需因子缺失的股票
    latest = latest.dropna(
        subset=[
            "close",
            "amount_ratio_1d",
            "turnover_ma5",
            "MA10",
            "MA20",
        ]
    )

    # 调用公共评分函数
    latest = calculate_scores(latest)
    scored_now = {
        str(row["code"]).zfill(6): {
            "score": int(row["score"]),
            "amount": int(row["score_amount"]),
            "turnover": int(row["score_turnover"]),
            "trend": int(row["score_trend"]),
        }
        for _, row in latest.iterrows()
    }

    # 按总分降序排列，同分时按股票代码排列
    latest = latest.sort_values(
        ["score", "code"],
        ascending=[False, True]
    )
    if min_score is not None:
        latest = latest[latest["score"] >= int(min_score)]
    else:
        latest = latest.head(top_n)

    stocks: List[Dict[str, Any]] = []

    for _, row in latest.iterrows():
        stocks.append(
            {
                "code": str(row["code"]).zfill(6),
                "name": row["name"],
                "price": float(row["close"]),
                "data_as_of": data_as_of,
                "score": int(row["score"]),
                "score_breakdown": {
                    "amount": int(row["score_amount"]),
                    "turnover": int(row["score_turnover"]),
                    "trend": int(row["score_trend"]),
                },
                "factors": {
                    "amount_ratio_1d": float(row["amount_ratio_1d"]),
                    "turnover_ma5": float(row["turnover_ma5"]),
                    "MA10": float(row["MA10"]),
                    "MA20": float(row["MA20"]),
                },
            }
        )

    result = {
        "status": "completed",
        "data_as_of": data_as_of,
        "min_score": None if min_score is None else int(min_score),
        "matched_count": len(stocks),
        "stocks": stocks,
        "missing_fields": [],
        **score_rule_fields(),
    }
    if min_score is not None:
        result["history"] = remember_score_list(result, history_dir)
        result["_scored_now"] = scored_now
    return result
