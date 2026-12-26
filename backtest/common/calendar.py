"""交易日历与净值对齐工具。"""

import pandas as pd


def align_fund_nav(fund_nav, calendar):
    """把场外基金净值对齐到给定交易日历；缺失日沿用上一净值（ffill）。"""
    calendar = pd.DatetimeIndex(calendar)
    series = pd.Series(fund_nav).astype(float)
    return series.reindex(calendar).ffill()
