"""场内 ETF 日频轮动回测核心：T 日收盘算信号，下一交易日开盘/收盘全仓切换。"""

import numpy as np
import pandas as pd

from ..common.constants import (
    DEFAULT_COMMISSION_RATE,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_MIN_COMMISSION,
    TRADING_DAYS,
)
from ..common.result import BacktestResult, normalize_trades
from .signals import desired_positions


WEIGHTS = {
    "low": (1.0, 0.0),
    "high": (0.0, 1.0),
    "cash": (0.0, 0.0),
}


def _turnover(old, new):
    old_w = WEIGHTS[old]
    new_w = WEIGHTS[new]
    return abs(new_w[0] - old_w[0]) + abs(new_w[1] - old_w[1])


def run_backtest(panel, x, low, high, cfg, initial_position=None):
    execution = cfg.get("execution") or {}
    price_mode = execution.get("price", "open")
    lag = int(execution.get("lag", 1))
    initial_capital = float(cfg.get("initial_capital", DEFAULT_INITIAL_CAPITAL))
    fees_cfg = cfg.get("fees") or {}
    commission_rate = float(fees_cfg.get("commission_rate", DEFAULT_COMMISSION_RATE))
    min_commission = float(fees_cfg.get("min_commission", DEFAULT_MIN_COMMISSION))
    cash_annual = float(fees_cfg.get("cash_annual", 0.0))
    initial = initial_position or cfg.get("initial_position", "cash")

    if price_mode not in ("open", "close"):
        raise ValueError(f"未知成交价模式：{price_mode}")
    if initial not in WEIGHTS:
        raise ValueError(f"未知初始仓位：{initial}")
    if price_mode == "open" and lag < 1:
        raise ValueError("开盘成交模式下 lag 至少为 1")
    if initial_capital <= 0:
        raise ValueError("initial_capital 必须大于 0")
    if commission_rate < 0 or min_commission < 0:
        raise ValueError("佣金率与最低佣金不能为负数")
    if cash_annual < 0:
        raise ValueError("cash_annual 不能为负数")

    dates = panel.index
    n = len(panel)
    low_open = panel["low_open"].to_numpy(dtype=float)
    low_close = panel["low_close"].to_numpy(dtype=float)
    high_open = panel["high_open"].to_numpy(dtype=float)
    high_close = panel["high_close"].to_numpy(dtype=float)
    x_arr = x.to_numpy(dtype=float)
    desired = desired_positions(x, low, high, initial).to_numpy()

    rf_daily = (1.0 + cash_annual) ** (1.0 / TRADING_DAYS) - 1.0
    equity = initial_capital
    holding = initial
    nav_values = [1.0]
    nav_dates = [dates[0] - pd.Timedelta(days=1)]
    positions = []
    trades = []

    def commission(amount):
        return max(min_commission, amount * commission_rate)

    def switch(day_idx, holding, target):
        """在 day_idx 的开盘/收盘按当前权益调仓并扣佣金，返回新持仓。"""
        nonlocal equity
        turnover = _turnover(holding, target)
        before = equity
        fee = 0.0
        if holding != "cash":
            sell_fee = commission(equity)
            fee += sell_fee
            equity -= sell_fee
        if target != "cash":
            buy_fee = commission(equity)
            fee += buy_fee
            equity -= buy_fee
        cost_pct = fee / before
        j = day_idx - lag
        trades.append(
            {
                "date": dates[day_idx],
                "signal_date": dates[j] if j >= 0 else pd.NaT,
                "price": price_mode,
                "from": holding,
                "to": target,
                "x": x_arr[j] if j >= 0 else float("nan"),
                "turnover": turnover,
                "cost_amount": fee,
                "cost_pct": cost_pct,
            }
        )
        return target

    for i in range(n):
        target = desired[i - lag] if i - lag >= 0 else initial

        # 空仓现金可选计息（默认 0，与原有口径一致）
        if i > 0 and holding == "cash" and rf_daily > 0:
            equity *= 1.0 + rf_daily

        if price_mode == "open":
            # 1) 旧持仓从昨收到今开
            if i > 0:
                if holding == "low":
                    equity *= low_open[i] / low_close[i - 1]
                elif holding == "high":
                    equity *= high_open[i] / high_close[i - 1]
            # 2) 今开按目标调仓并扣佣金
            if target != holding:
                holding = switch(i, holding, target)
            # 3) 新持仓从今开到今收
            if holding == "low":
                equity *= low_close[i] / low_open[i]
            elif holding == "high":
                equity *= high_close[i] / high_open[i]
        else:  # close：当日先按昨收至今收计算旧持仓，再按今收调仓
            if i > 0:
                if holding == "low":
                    equity *= low_close[i] / low_close[i - 1]
                elif holding == "high":
                    equity *= high_close[i] / high_close[i - 1]
            if target != holding:
                holding = switch(i, holding, target)

        nav_values.append(equity / initial_capital)
        nav_dates.append(dates[i])
        positions.append(holding)

    nav_series = pd.Series(np.asarray(nav_values), index=pd.DatetimeIndex(nav_dates), name="nav")
    nav_series.index.name = "date"
    returns = nav_series.pct_change().dropna().rename("return")
    positions = pd.Series(positions, index=dates, name="position")
    trades_df = normalize_trades(pd.DataFrame(trades))
    return BacktestResult(
        nav=nav_series,
        returns=returns,
        positions=positions,
        trades=trades_df,
        meta={
            "initial_position": initial,
            "price_mode": price_mode,
            "lag": lag,
            "cash_annual": cash_annual,
        },
    )
