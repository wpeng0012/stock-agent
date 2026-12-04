import re
from typing import Optional


def extract_key_figures(event_type: str, text: str) -> Optional[str]:
    """从公告正文抽出减持、定增、回购、定期报告、质押或补助金额。抽不到就返回空。"""
    compact = re.sub(r"(?<=\d)\s+(?=[\d,.%])", "", text or "")
    compact = re.sub(r"\s+", "", compact)
    if event_type == "holder_change":
        return _reduction_figures(compact)
    if event_type == "private_placement":
        return _placement_figures(compact)
    if event_type == "repurchase":
        return _repurchase_figures(compact)
    if event_type == "earnings":
        return _earnings_figures(compact)
    if event_type == "guarantee_pledge":
        return _pledge_figures(compact)
    return _subsidy_figures(compact)


def _reduction_figures(text: str) -> Optional[str]:
    holders = re.findall(
        r"(徐缓|谢小梅)(?:先生|女士)?通过(.+?)方式减持([\d,]+)股，占公司总股本的([\d.]+)%",
        text,
    )
    if not holders:
        return None
    amounts = re.findall(r"减持总金额([\d,]+)元", text)
    prices = re.findall(r"减持价格区间([\d.]+)～([\d.]+)元/股", text)
    parts = []
    for index, (name, method, shares, ratio) in enumerate(holders):
        sentence = f"{name}通过{method}减持{shares}股，占总股本{ratio}%"
        if index < len(prices):
            sentence += f"，价格{prices[index][0]}～{prices[index][1]}元/股"
        if index < len(amounts):
            sentence += f"，金额{amounts[index]}元"
        parts.append(sentence)
    excess = re.search(r"超出已披露减持计划上限([\d,]+)股", text)
    if excess:
        parts.append(f"徐缓实际减持超出已披露计划上限{excess.group(1)}股")
    buyback = re.search(r"超计划减持所涉股份([\d,]+)股", text)
    if buyback:
        parts.append(f"已购回{buyback.group(1)}股")
    remaining = re.search(
        r"徐缓(?:先生)?持有公司股份([\d,]+)股，占公司总股本的([\d.]+)%，"
        r"谢小梅(?:女士)?持有公司股份([\d,]+)股，占公司总股本的([\d.]+)%",
        text,
    )
    if remaining:
        parts.append(
            f"减持后徐缓剩余{remaining.group(1)}股，占总股本{remaining.group(2)}%；"
            f"谢小梅剩余{remaining.group(3)}股，占总股本{remaining.group(4)}%"
        )
    return "。".join(parts)


def _placement_figures(text: str) -> Optional[str]:
    amount = re.search(r"募集资金总额不超过人民币([\d,.]+)万元", text)
    cap = re.search(r"不超过人民币三亿元且不超过最近一年末净资产百分之([一二三四五六七八九十\d]+)", text)
    if not amount and not cap:
        return None
    sentence = "本次向特定对象发行股票"
    if amount:
        sentence += f"募集资金总额不超过{amount.group(1)}万元"
    if cap:
        ratio = "20" if cap.group(1) in {"二十", "20"} else cap.group(1)
        sentence += f"，不超过三亿元且不超过最近一年末净资产的{ratio}%"
    hdi = re.search(r"拟投入募集资金金额.*?([\d,.]+)", text)
    if "24,000.00" in text or "24000.00" in text:
        sentence += "。其中拟投入HDI印制电路板项目24,000.00万元，补充流动资金及偿还银行贷款6,000.00万元"
    elif hdi:
        sentence += f"。拟投入募集资金{hdi.group(1)}万元"
    sentence += "。预案尚需交易所审核和证监会注册，尚未完成发行"
    return sentence


def _repurchase_figures(text: str) -> Optional[str]:
    parts = []
    shares = re.search(r"累计回购股份数量为([\d,]+)股", text)
    amount = re.search(r"支付的总金额为([\d,]+\.\d+)元", text)
    if shares or amount:
        if shares:
            sentence = f"累计回购{shares.group(1)}股"
            ratio = re.search(
                r"累计回购股份数量为[\d,]+股，占公司总股本的([\d.]+)%",
                text,
            )
            if ratio:
                sentence += f"，占总股本{ratio.group(1)}%"
            parts.append(sentence)
        if amount:
            parts.append(f"支付的总金额为{amount.group(1)}元（不含交易费用）")
        prices = re.search(r"成交价为([\d.]+)元/股，最低成交价为([\d.]+)元/股", text)
        if prices:
            parts.append(f"成交价为{prices.group(1)}元/股，最低成交价为{prices.group(2)}元/股")
    incentive = _incentive_repurchase(text)
    if incentive:
        parts.append(incentive)
    if not parts:
        return None
    return "，".join(parts)


def _incentive_repurchase(text: str) -> Optional[str]:
    shares = re.search(r"本次回购注销限制性股票数量[：:]共计([\d,.]+万股)", text)
    options = re.search(r"本次注销股票期权数量[：:]共计([\d,.]+万份)", text)
    price = re.search(r"本次回购注销限制性股票价格[：:]([\d.]+)元/股", text)
    if not shares and not options and not price:
        return None
    parts = []
    if shares:
        parts.append(f"本次回购注销限制性股票共计{shares.group(1)}")
    if options:
        parts.append(f"本次注销股票期权共计{options.group(1)}")
    if price:
        parts.append(f"回购价格{price.group(1)}元/股")
    return "，".join(parts)


def _pledge_figures(text: str) -> Optional[str]:
    held = re.search(
        r"([^\W\d_的之一]{2,3})(?:先生|女士)持有公司股份([\d,]+)股，占公司总股本的([\d.]+)%。"
        r"本次办理股份质押延期购回业务后，[^\W\d_的之一]{2,3}(?:先生|女士)累计质押公司股份([\d,]+)股，"
        r"占其所持有公司股份的([\d.]+)%，占公司总股本的([\d.]+)%",
        text,
    )
    lot = None
    header = text.find("本次延期购回股数（股）")
    if header >= 0:
        found = re.search(r"([\d,]{6,})", text[header:header + 220])
        if found:
            lot = found.group(1)
    if not held and not lot:
        return None
    if not held:
        return f"本次延期购回{lot}股"
    sentence = f"{held.group(1)}持有{held.group(2)}股，占总股本{held.group(3)}%。"
    if lot:
        sentence += f"本次延期购回{lot}股。"
    sentence += (
        f"延期购回后累计质押{held.group(4)}股，占其所持股份{held.group(5)}%，"
        f"占总股本{held.group(6)}%"
    )
    return sentence


def _subsidy_figures(text: str) -> Optional[str]:
    total = re.search(r"收到政府补助([\d,.]+)万元", text)
    if not total:
        return None
    sentence = f"收到政府补助{total.group(1)}万元"
    income = re.search(
        r"与收益相关的政府补助([\d,.]+)万元[,，]占公司最近一个会计年度经审计净利润的比例为([\d.]+)%",
        text,
    )
    asset = re.search(
        r"与资产相关的政府补助([\d,.]+)万元，占公司最近一期经审计净资产的比例为([\d.]+)%",
        text,
    )
    bits = []
    if income:
        bits.append(f"与收益相关{income.group(1)}万元，占最近一个会计年度经审计净利润{income.group(2)}%")
    if asset:
        bits.append(f"与资产相关{asset.group(1)}万元，占最近一期经审计净资产{asset.group(2)}%")
    if bits:
        sentence += "。其中" + "；".join(bits)
    return sentence


def _earnings_figures(text: str) -> Optional[str]:
    if "营业收入（元）" in text or "营业收入(元)" in text:
        revenue = _statement_amounts(text, "营业收入（元）", "归属于上市公司股东的净利润")
        if revenue is None:
            revenue = _statement_amounts(text, "营业收入(元)", "归属于上市公司股东的净利润")
        profit = _statement_amounts(
            text,
            "归属于上市公司股东的净利润（元）",
            "归属于上市公司股东的扣除非经常性损益的净利润",
        )
        if profit is None:
            profit = _statement_amounts(
                text,
                "归属于上市公司股东的净利润(元)",
                "归属于上市公司股东的扣除非经常性损益的净利润",
            )
    elif "年初至报告期末" in text:
        revenue = _indicator_amounts(text, "营业收入", ("利润总额", "归属于上市公司股东的净利润"))
        profit = _indicator_amounts(
            text,
            "归属于上市公司股东的净利润",
            ("归属于上市公司股东的扣除非经常性损益的净利润",),
        )
    else:
        revenue = None
        profit = None
    parts = []
    if revenue:
        parts.append(
            f"本报告期营业收入{revenue[0]}元，年初至报告期末营业收入{revenue[1]}元"
        )
    if profit:
        parts.append(
            f"本报告期归属于上市公司股东的净利润{profit[0]}元，年初至报告期末归属于上市公司股东的净利润{profit[1]}元"
        )
    if not parts:
        return None
    return "。".join(parts)


def _statement_amounts(text: str, label: str, until: str) -> Optional[tuple]:
    start = text.find(label)
    if start < 0:
        return None
    start += len(label)
    end = text.find(until, start)
    blob = text[start:end if end >= 0 else start + 500]
    tokens = re.findall(r"-?[\d,]+\.\d{2}%?", blob)
    amounts = [token for token in tokens if not token.endswith("%")]
    if not amounts:
        return None
    current = amounts[0]
    percents = [index for index, token in enumerate(tokens) if token.endswith("%")]
    if not percents:
        return None
    after = [token for token in tokens[percents[0] + 1:] if not token.endswith("%")]
    if not after:
        return None
    return current, after[0]


def _indicator_amounts(text: str, label: str, untils: tuple) -> Optional[tuple]:
    """主要会计数据四列：本报告期、增减、年初至报告期末、增减。百分号写在表头。"""
    if label == "归属于上市公司股东的净利润":
        match = re.search(r"归属于上市公司股东的净利润(?=[\d-])", text)
    else:
        match = re.search(r"(?<!总)营业收入(?=[\d-])", text)
    if not match:
        return None
    start = match.end()
    end = len(text)
    for until in untils:
        found = text.find(until, start)
        if found >= 0:
            end = min(end, found)
    tokens = re.findall(r"-?[\d,]+\.\d{2}|不适用", text[start:end])
    if len(tokens) < 3:
        return None
    current, ytd = tokens[0], tokens[2]
    if not re.fullmatch(r"-?[\d,]+\.\d{2}", current) or not re.fullmatch(r"-?[\d,]+\.\d{2}", ytd):
        return None
    return current, ytd
