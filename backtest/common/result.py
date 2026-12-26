"""统一的回测结果结构与交易明细列定义。"""

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd


TRADE_COLUMNS = [
    "date",
    "signal_date",
    "from",
    "to",
    "price",
    "x",
    "turnover",
    "cost_amount",
    "cost_pct",
    "holding_days",
    "redeem_rate",
    "penalty_7d",
    "buy_rate",
]


@dataclass
class BacktestResult:
    """场内 ETF、场外基金、混合实验共用的结果结构。"""

    nav: pd.Series
    returns: pd.Series
    positions: pd.Series
    trades: pd.DataFrame
    meta: dict[str, Any] = field(default_factory=dict)


def empty_trades():
    return pd.DataFrame(columns=TRADE_COLUMNS)


def normalize_trades(trades):
    """补齐统一交易列并保留额外列，便于程序统一输出给 AI 分析。"""
    if trades is None or len(trades) == 0:
        return empty_trades()
    out = trades.copy()
    for col in TRADE_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan
    extra = [c for c in out.columns if c not in TRADE_COLUMNS]
    return out[TRADE_COLUMNS + extra]
