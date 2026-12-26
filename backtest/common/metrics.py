"""回测指标与分段指标。"""

import math

import numpy as np
import pandas as pd

from .constants import TRADING_DAYS


def compute_metrics(nav, trades=None, positions=None):
    """由净值序列计算常用指标；nav 首点为基准 1。"""
    nav = nav.dropna()
    if len(nav) < 2:
        return {
            key: float("nan")
            for key in (
                "total_return",
                "cagr",
                "max_drawdown",
                "annual_volatility",
                "sharpe",
                "calmar",
            )
        } | {"trades": float("nan"), "turnover": float("nan"), "time_in_market": float("nan")}

    total_return = nav.iloc[-1] / nav.iloc[0] - 1.0
    days = (nav.index[-1] - nav.index[0]).days
    years = days / 365.25 if days > 0 else len(nav) / TRADING_DAYS
    cagr = (1.0 + total_return) ** (1.0 / years) - 1.0 if years > 0 else total_return

    ret = nav.pct_change().dropna()
    std = ret.std(ddof=1)
    annual_vol = float(std * math.sqrt(TRADING_DAYS)) if len(ret) > 1 and std > 0 else float("nan")
    sharpe = (
        float(ret.mean() / std * math.sqrt(TRADING_DAYS))
        if len(ret) > 1 and std > 0
        else float("nan")
    )

    drawdown = nav / nav.cummax() - 1.0
    max_drawdown = float(drawdown.min())
    calmar = float(cagr / abs(max_drawdown)) if max_drawdown < 0 else float("nan")

    if trades is None:
        trade_count = float("nan")
        turnover = float("nan")
    else:
        trade_count = len(trades)
        turnover = float(trades["turnover"].sum()) if len(trades) else 0.0

    if positions is None or len(positions) == 0:
        time_in_market = float("nan")
    else:
        time_in_market = float((positions != "cash").mean())

    return {
        "total_return": float(total_return),
        "cagr": float(cagr),
        "max_drawdown": max_drawdown,
        "annual_volatility": annual_vol,
        "sharpe": sharpe,
        "calmar": calmar,
        "trades": float(trade_count),
        "turnover": turnover,
        "time_in_market": time_in_market,
    }


def sub_period_nav(nav, start=None, end=None):
    """截取区间净值并以区间前最后一点为基准归一化。"""
    if start is None and end is None:
        return nav
    start_ts = pd.Timestamp(start) if start is not None else None
    end_ts = pd.Timestamp(end) if end is not None else None

    before = nav.loc[nav.index < start_ts] if start_ts is not None else nav.iloc[:0]
    mask = pd.Series(True, index=nav.index)
    if start_ts is not None:
        mask &= nav.index >= start_ts
    if end_ts is not None:
        mask &= nav.index <= end_ts
    inside = nav.loc[mask]
    if before.empty:
        return inside
    base_idx = before.index[-1]
    base_val = before.iloc[-1]
    sub = pd.concat([pd.Series([base_val], index=[base_idx]), inside])
    return sub / base_val


def period_metrics(result, start=None, end=None):
    """按日期区间计算指标；交易次数/换手/持仓时间也按区间过滤。"""
    start_ts = pd.Timestamp(start) if start is not None else None
    end_ts = pd.Timestamp(end) if end is not None else None

    sub_nav = sub_period_nav(result.nav, start_ts, end_ts)

    trades = result.trades
    if len(trades) and (start_ts is not None or end_ts is not None):
        mask = pd.Series(True, index=trades.index)
        if start_ts is not None:
            mask &= trades["date"] >= start_ts
        if end_ts is not None:
            mask &= trades["date"] <= end_ts
        trades = trades.loc[mask]

    positions = result.positions
    if start_ts is not None or end_ts is not None:
        mask = pd.Series(True, index=positions.index)
        if start_ts is not None:
            mask &= positions.index >= start_ts
        if end_ts is not None:
            mask &= positions.index <= end_ts
        positions = positions.loc[mask]

    return compute_metrics(sub_nav, trades=trades, positions=positions)
