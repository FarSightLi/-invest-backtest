"""场外基金信号：净值时间序列信号与二元全仓/离场状态机。

所有信号只使用 T 日及之前的数据；T 日收盘出信号，T+1 交易日净值执行。
"""

import numpy as np
import pandas as pd


SIGNAL_KINDS = (
    "ma_dev",
    "trailing_stop",
    "ma_ratio",
    "bond_circuit",
    "zscore",
    "sharpe_momentum",
    "rel_percentile",
    "donchian",
)


def compute_signal(nav, strategy, **params):
    """返回 (x, buy_above, sell_below, name[, extra_buy])；x 只用 T 日及之前数据。"""
    s = nav.astype(float)
    if strategy == "ma_dev":
        n = int(params["N"])
        ma = s.rolling(n).mean()
        x = (s - ma) / ma
        return x, 0.02, -0.02, f"均线偏离N={n}"
    if strategy == "trailing_stop":
        m = int(params["M"])
        peak = s.rolling(m).max()
        x = (s - peak) / peak
        return x, -0.01, -0.05, f"滚动止盈M={m}"
    if strategy == "ma_ratio":
        short, long = int(params["short"]), int(params["long"])
        x = s.rolling(short).mean() / s.rolling(long).mean()
        return x, 1.015, 0.985, f"双均线({short},{long})"
    if strategy == "bond_circuit":
        window = int(params.get("window", 20))
        sell_threshold = float(params["sell"])
        # 近 20 日窗口内的最大回撤（窗口内局部峰值到谷底）
        peak = s.rolling(window).max()
        local_dd = s / peak - 1.0
        x = local_dd.rolling(window).min()
        ma = s.rolling(window).mean()
        extra_buy = s > ma
        return (x, -0.005, sell_threshold, f"固收熔断{sell_threshold:.3f}", extra_buy)
    if strategy == "zscore":
        n = int(params["N"])
        ma = s.rolling(n).mean()
        std = s.rolling(n).std(ddof=1)
        x = (s - ma) / std
        return x, 0.8, -0.8, f"Z-Score N={n}"
    if strategy == "sharpe_momentum":
        n = int(params["N"])
        ret_n = s / s.shift(n) - 1.0
        vol_d = s.pct_change().rolling(n).std(ddof=1)
        x = ret_n / vol_d
        return x, 0.3, -0.3, f"夏普动量 N={n}"
    if strategy == "rel_percentile":
        window = int(params.get("window", 250))
        # 输入为 fund/红利 净值比；p 是 ratio 的 250 日滚动分位
        # 状态机用 1-p：p<0.2 -> 1-p>0.8 买本基金；p>0.8 -> 1-p<0.2 切红利
        p = s.rolling(window, min_periods=window).rank(pct=True)
        return 1.0 - p, 0.8, 0.2, f"红利相对分位 {window}日"
    if strategy == "donchian":
        n_in, n_out = int(params["N_in"]), int(params["N_out"])
        # 高低轨均不含 T 日
        high = s.shift(1).rolling(n_in).max()
        low = s.shift(1).rolling(n_out).min()
        x = s - low
        return x, high - low, 0.0, f"唐奇安({n_in},{n_out})"
    raise ValueError(f"未知策略：{strategy}")


def signal_state(x, buy_above, sell_below, initial="fund", extra_buy=None):
    """按阈值递推目标仓位（全仓 fund / 空仓 cash），返回 target 与逐日动作。

    阈值可以是标量，也可以是与 x 等长的 Series/ndarray（如唐奇安动态通道）。
    """
    buy_series = isinstance(buy_above, (pd.Series, np.ndarray, list))
    sell_series = isinstance(sell_below, (pd.Series, np.ndarray, list))
    prev = initial
    target, action = [], []
    for i, val in enumerate(x):
        ba = buy_above.iloc[i] if buy_series else buy_above
        sb = sell_below.iloc[i] if sell_series else sell_below
        need_buy = (pd.notna(val) and pd.notna(ba) and val > ba)
        if extra_buy is not None:
            need_buy = need_buy and bool(extra_buy.iloc[i])
        need_sell = (pd.notna(val) and pd.notna(sb) and val < sb)
        if need_buy:
            act, prev = "buy", "fund"
        elif need_sell:
            act, prev = "sell", "cash"
        else:
            act = "hold"
        target.append(prev)
        action.append(act)
    return pd.Series(target, index=x.index, name="target"), pd.Series(action, index=x.index, name="action")
