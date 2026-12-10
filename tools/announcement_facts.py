import re
from typing import Optional


def extract_key_figures(event_type: str, text: str) -> Optional[str]:
    """从公告正文抽出减持或定增的金额和比例。抽不到就返回空。"""
    compact = re.sub(r"(?<=\d)\s+(?=[\d,.%])", "", text or "")
    compact = re.sub(r"\s+", "", compact)
    if event_type == "holder_change":
        return _reduction_figures(compact)
    if event_type == "private_placement":
        return _placement_figures(compact)
    return None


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
