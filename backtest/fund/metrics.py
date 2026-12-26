"""场外基金专用指标：在通用指标上增加交易/胜率/轮次统计。"""

import numpy as np
import pandas as pd

from ..common.constants import TRADING_DAYS
from ..common.metrics import compute_metrics


def round_trip_stats(result, strategy_nav):
    """完整买卖波段胜率（含双边费用，不含空仓期现金收益）。"""
    trades = result.trades
    if trades is None or len(trades) == 0:
        return []
    buys = trades[trades["to"] == "fund"]
    sells = trades[trades["from"] == "fund"]
    rets = []
    for _, sell in sells.iterrows():
        prior_buys = buys[buys["date"] < sell["date"]]
        if prior_buys.empty:
            # 期初已持有：用起点净值作为买入基准
            buy_nav = strategy_nav.iloc[0]
        else:
            buy_date = prior_buys["date"].iloc[-1]
            loc = strategy_nav.index.get_loc(buy_date)
            buy_nav = strategy_nav.iloc[loc]
        loc_s = strategy_nav.index.get_loc(sell["date"])
        sell_nav = strategy_nav.iloc[loc_s]
        # 买卖费已在策略净值中扣减，直接比较买入/卖出日权益净值
        rets.append(sell_nav / buy_nav - 1.0)
    return rets


def compute_fund_metrics(result, bh_nav=None):
    nav = result.nav
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    base = compute_metrics(nav, trades=result.trades, positions=result.positions)
    ret = result.returns
    trades = len(result.trades)
    rets = round_trip_stats(result, nav)
    daily_win = float((ret > 0).mean()) if len(ret) else float("nan")
    trade_win = float(np.mean([r > 0 for r in rets])) if rets else np.nan
    win_vs_bh = np.nan
    if bh_nav is not None and len(bh_nav) == len(nav):
        bh_ret = bh_nav.pct_change().dropna()
        aligned_ret = ret.reindex(bh_ret.index)
        win_vs_bh = float((aligned_ret > bh_ret).mean())
    return {
        **base,
        "trades": trades,
        "annual_trades": trades / years if years > 0 else np.nan,
        "annual_turnover": trades / years if years > 0 else np.nan,
        "penalty_trades": int(result.trades["penalty_7d"].fillna(False).astype(bool).sum()) if trades else 0,
        "time_in_market": float((result.positions != "cash").mean()) if len(result.positions) else np.nan,
        "daily_win_rate": daily_win,
        "trade_win_rate": trade_win,
        "round_trips": len(rets),
        "daily_win_vs_bh": win_vs_bh,
        "years": years,
        "start": str(nav.index[0].date()),
        "end": str(nav.index[-1].date()),
    }
