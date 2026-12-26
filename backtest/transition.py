"""场外红利基金一次性切换到场内 ETF 轮动的混合回测引擎。

规则：
- 起点全仓买入场外基金（扣申购费），持有至首次出现 x < low 的 T 日；
- T+1 按场外基金复权净值赎回并扣分档赎回费（持有 <7 天强制 1.5%）；
- 赎回款在 T+delay 交易日开盘买入场内低侧 ETF（159915），期间现金无收益；
- 此后按原规则在低侧/高侧 ETF 间轮动（T 日收盘出信号，T+1 日开盘成交，扣佣金）。
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import (
    DEFAULT_COMMISSION_RATE,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_MIN_COMMISSION,
)
from .funds import PENALTY_DAYS, PENALTY_RATE, redemption_rate
from .signals import desired_positions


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
]


@dataclass
class TransitionResult:
    nav: pd.Series
    returns: pd.Series
    positions: pd.Series
    trades: pd.DataFrame
    trigger_date: pd.Timestamp | None = None
    redeem_date: pd.Timestamp | None = None
    etf_entry_date: pd.Timestamp | None = None


def _align_fund_nav(fund_nav, calendar):
    """把场外基金净值对齐到交易日历；缺失日沿用上一净值（部分新基金初期仅周更）。"""
    s = fund_nav.astype(float).reindex(calendar)
    return s.ffill()


def run_fund_buy_hold(fund_nav, fund_info, calendar, start=None, end=None):
    """场外基金期初全仓买入并持有（扣申购费，不计期末赎回费）。"""
    calendar = pd.DatetimeIndex(calendar)
    mask = pd.Series(True, index=calendar)
    if start is not None:
        mask &= calendar >= pd.Timestamp(start)
    if end is not None:
        mask &= calendar <= pd.Timestamp(end)
    dates = calendar[mask.to_numpy()]
    if len(dates) < 2:
        raise ValueError("回测区间交易日不足 2 天")
    nav_aligned = _align_fund_nav(fund_nav, calendar).reindex(dates)
    if nav_aligned.isna().any():
        raise ValueError("区间内场外基金净值缺失")
    buy_rate = float(fund_info.get("buy_rate", 0.0))
    # 外扣法：净申购金额 = 申购金额 / (1 + 费率)
    net_factor = 1.0 / (1.0 + buy_rate)
    vals = net_factor * nav_aligned.to_numpy() / nav_aligned.iloc[0]
    idx = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates], name="date")
    nav = pd.Series(np.concatenate([[1.0], vals]), index=idx, name="nav")
    positions = pd.Series("fund", index=dates, name="position")
    trades = pd.DataFrame(columns=TRADE_COLUMNS)
    return TransitionResult(
        nav=nav,
        returns=nav.pct_change().dropna().rename("return"),
        positions=positions,
        trades=trades,
    )


def run_fund_to_etf_transition(
    fund_nav,
    fund_info,
    panel,
    x,
    low,
    high,
    cfg,
    start=None,
    end=None,
    delay=1,
):
    """红利基金 -> 场内 ETF 一次性过渡 + 原规则 ETF 轮动。

    `delay` 为首次切换买 ETF 的交易日偏移：1 表示 T+1 开盘、2 表示 T+2 开盘、3 表示 T+3 开盘。
    赎回日固定为 T+1 交易日复权净值；`delay>1` 时赎回确认后到买入前视为现金、无收益。
    """
    delay = int(delay)
    if delay < 1:
        raise ValueError("delay 至少为 1（T+1 开盘买入）")
    fees_cfg = cfg.get("fees") or {}
    commission_rate = float(fees_cfg.get("commission_rate", DEFAULT_COMMISSION_RATE))
    min_commission = float(fees_cfg.get("min_commission", DEFAULT_MIN_COMMISSION))
    initial_capital = float(cfg.get("initial_capital", DEFAULT_INITIAL_CAPITAL))
    if initial_capital <= 0:
        raise ValueError("initial_capital 必须大于 0")

    calendar = pd.DatetimeIndex(panel.index)
    mask = pd.Series(True, index=calendar)
    if start is not None:
        mask &= calendar >= pd.Timestamp(start)
    if end is not None:
        mask &= calendar <= pd.Timestamp(end)
    dates = calendar[mask.to_numpy()]
    if len(dates) < 2:
        raise ValueError("回测区间交易日不足 2 天")

    sub = panel.reindex(dates)
    x_s = pd.Series(x, index=calendar).reindex(dates).astype(float)
    fnav = _align_fund_nav(fund_nav, calendar).reindex(dates)
    if fnav.isna().any():
        raise ValueError("区间内场外基金净值缺失")

    low_open = sub["low_open"].to_numpy(dtype=float)
    low_close = sub["low_close"].to_numpy(dtype=float)
    high_open = sub["high_open"].to_numpy(dtype=float)
    high_close = sub["high_close"].to_numpy(dtype=float)
    fnav_arr = fnav.to_numpy(dtype=float)
    x_arr = x_s.to_numpy(dtype=float)

    def commission(amount):
        return max(min_commission, amount * commission_rate)

    # 首次满足 x < low 的 T 日
    hit_idx = np.flatnonzero(x_arr < low)
    fee_rows = []

    def add_trade(day_date, signal_date, old, new, price, x_val, turnover,
                  fee, pre_equity, holding_days=np.nan, redeem_rate=np.nan, penalty=False):
        fee_rows.append(
            {
                "date": day_date,
                "signal_date": signal_date,
                "from": old,
                "to": new,
                "price": price,
                "x": x_val,
                "turnover": turnover,
                "cost_amount": fee,
                "cost_pct": fee / pre_equity if pre_equity > 0 else np.nan,
                "holding_days": holding_days,
                "redeem_rate": redeem_rate,
                "penalty_7d": penalty,
            }
        )

    equity = initial_capital
    buy_rate = float(fund_info.get("buy_rate", 0.0))
    init_fee = equity * buy_rate / (1.0 + buy_rate)
    equity -= init_fee
    entry_date = dates[0]

    if len(hit_idx) == 0:
        # 区间内未触发：等同场外买入持有
        net_factor = 1.0 / (1.0 + buy_rate)
        vals = net_factor * fnav_arr / fnav_arr[0]
        idx = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates], name="date")
        nav = pd.Series(np.concatenate([[1.0], vals]), index=idx, name="nav")
        return TransitionResult(
            nav=nav,
            returns=nav.pct_change().dropna().rename("return"),
            positions=pd.Series("fund", index=dates, name="position"),
            trades=pd.DataFrame(columns=TRADE_COLUMNS),
        )

    t_idx = int(hit_idx[0])
    trigger_date = dates[t_idx]
    r_idx = t_idx + 1  # T+1 赎回日
    if r_idx >= len(dates):
        raise ValueError("首次触发在区间最后一个交易日，无法在 T+1 赎回")
    redeem_date = dates[r_idx]
    entry_idx = t_idx + delay  # T+delay 开盘买入 ETF
    if entry_idx >= len(dates):
        raise ValueError("首次切换的 ETF 买入日超出回测区间")
    etf_entry_date = dates[entry_idx]

    redeem_tiers = fund_info.get("redeem_tiers") or [(0, PENALTY_DAYS, PENALTY_RATE)]
    hold_days = (redeem_date - entry_date).days
    redeem_rate = redemption_rate(hold_days, redeem_tiers)
    penalty = hold_days < PENALTY_DAYS

    # 场外基金从起点到 T+1 按复权净值增长，再扣赎回费
    fund_value_r = equity * fnav_arr[r_idx] / fnav_arr[0]
    redeem_fee = fund_value_r * redeem_rate
    proceeds = fund_value_r - redeem_fee

    desired_all = desired_positions(x_s, low, high, "cash")

    nav_values = np.empty(len(dates) + 1)
    nav_values[0] = 1.0
    positions = []
    holding = "fund"
    is_first_entry = True
    equity_now = equity

    for i in range(len(dates)):
        if i < r_idx:
            # 第一阶段：持有场外基金（T+1 当日收益仍计入，T+1 收盘赎回）
            equity_now = equity * fnav_arr[i] / fnav_arr[0]
            positions.append("fund")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i == r_idx:
            if entry_idx == r_idx:
                # delay=1：按题设为 T+1 开盘买入（与 T+1 净值赎回同日，属乐观上限口径）
                pre_equity = fund_value_r
                buy_fee = commission(proceeds)
                equity_now = (proceeds - buy_fee) * low_close[i] / low_open[i]
                add_trade(
                    dates[i], trigger_date, "fund", "low", "open", x_arr[t_idx], 2.0,
                    redeem_fee + buy_fee, pre_equity, hold_days, redeem_rate, penalty,
                )
                holding = "low"
                is_first_entry = False
                positions.append("low")
            else:
                # 赎回确认后先转为现金（无收益），等待 T+delay 开盘买入
                equity_now = proceeds
                positions.append("cash")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i < entry_idx:
            # 在途现金，无收益
            equity_now = proceeds
            positions.append("cash")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i == entry_idx and is_first_entry:
            # delay>1：当日开盘买入低侧 ETF，扣佣金并赚取今开至今收
            buy_fee = commission(proceeds)
            equity_now = (proceeds - buy_fee) * low_close[i] / low_open[i]
            add_trade(
                dates[i], trigger_date, "fund", "low", "open", x_arr[t_idx], 2.0,
                redeem_fee + buy_fee, fund_value_r, hold_days, redeem_rate, penalty,
            )
            holding = "low"
            is_first_entry = False
            positions.append("low")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        # 第二阶段：ETF 轮动（T-1 日收盘信号 -> T 日开盘成交）
        target = desired_all.iloc[i - 1]
        if holding == "low":
            equity_now *= low_open[i] / low_close[i - 1]
        elif holding == "high":
            equity_now *= high_open[i] / high_close[i - 1]

        if target != holding:
            pre_equity = equity_now
            fee = 0.0
            if holding != "cash":
                f_sell = commission(equity_now)
                fee += f_sell
                equity_now -= f_sell
            if target != "cash":
                f_buy = commission(equity_now)
                fee += f_buy
                equity_now -= f_buy
            turnover = 2.0 if (holding != "cash" and target != "cash") else 1.0
            add_trade(
                dates[i], dates[i - 1], holding, target, "open",
                x_arr[i - 1], turnover, fee, pre_equity,
            )
            holding = target

        if holding == "low":
            equity_now *= low_close[i] / low_open[i]
        elif holding == "high":
            equity_now *= high_close[i] / high_open[i]
        positions.append(holding)
        nav_values[i + 1] = equity_now / initial_capital

    idx = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates], name="date")
    nav = pd.Series(nav_values, index=idx, name="nav")
    trades_df = pd.DataFrame(fee_rows, columns=TRADE_COLUMNS)
    return TransitionResult(
        nav=nav,
        returns=nav.pct_change().dropna().rename("return"),
        positions=pd.Series(positions, index=dates, name="position"),
        trades=trades_df,
        trigger_date=trigger_date,
        redeem_date=redeem_date,
        etf_entry_date=etf_entry_date,
    )
