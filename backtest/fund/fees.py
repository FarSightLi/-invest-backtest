"""场外基金费率：申购折扣与分档赎回费。"""

from ..common.constants import PENALTY_DAYS, PENALTY_RATE


def redemption_rate(holding_days, tiers):
    """按持有自然日数匹配赎回费率；<7 天惩罚性赎回费强制 1.5%。"""
    if holding_days < PENALTY_DAYS:
        return PENALTY_RATE
    for lo, hi, rate in tiers:
        if lo <= holding_days < hi:
            return rate
    return tiers[-1][2] if tiers else 0.0


def with_subscription_discount(info, discount=None):
    """按渠道申购折扣重算申购费率。

    discount=None 时沿用数据源（天天基金 F10）解析出的优惠申购费率；
    discount=0.1 表示按基金合同原费率打 1 折（银行渠道口径）。
    """
    out = dict(info)
    if discount is None:
        return out
    raw = out.get("buy_rate_raw")
    if raw is not None:
        out["buy_rate"] = float(raw) * float(discount)
    return out
