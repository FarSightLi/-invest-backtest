"""场内 ETF 基准净值：与策略同一口径的买入持有及 50/50 日再平衡（不计交易成本）。"""

import pandas as pd


def _nav_from_returns(dates, daily_returns):
    values = [1.0]
    idx = [dates[0] - pd.Timedelta(days=1)]
    nav = 1.0
    for day, r in zip(dates, daily_returns):
        nav *= 1.0 + r
        values.append(nav)
        idx.append(day)
    out = pd.Series(values, index=pd.DatetimeIndex(idx), name="nav")
    out.index.name = "date"
    return out


def _buy_hold_returns(open_p, close_p, price_mode):
    n = len(close_p)
    rets = [0.0] * n
    if price_mode == "open":
        rets[0] = close_p[0] / open_p[0] - 1.0
    for i in range(1, n):
        rets[i] = close_p[i] / close_p[i - 1] - 1.0
    return rets


def build_benchmarks(panel, price_mode):
    dates = panel.index
    low_ret = _buy_hold_returns(
        panel["low_open"].to_numpy(), panel["low_close"].to_numpy(), price_mode
    )
    high_ret = _buy_hold_returns(
        panel["high_open"].to_numpy(), panel["high_close"].to_numpy(), price_mode
    )
    half = [(a + b) / 2.0 for a, b in zip(low_ret, high_ret)]
    return {
        "buy_low": _nav_from_returns(dates, low_ret),
        "buy_high": _nav_from_returns(dates, high_ret),
        "half_half": _nav_from_returns(dates, half),
    }
