"""场外基金日频回测引擎：T 日收盘算信号，T+1 交易日净值成交。

- 二元仓位：全仓基金 / 全仓现金；可选 alt_nav 切换到第二只基金（peer）。
- 现金按年化 cash_annual 日复利计息。
- 申购按外扣法；赎回按持有自然日分档，<7 天强制 1.5% 惩罚性赎回费。
"""

import numpy as np
import pandas as pd

from ..common.calendar import align_fund_nav
from ..common.constants import PENALTY_DAYS, PENALTY_RATE, TRADING_DAYS
from ..common.result import BacktestResult, empty_trades, normalize_trades
from .fees import redemption_rate
from .signals import signal_state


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
    nav_aligned = align_fund_nav(fund_nav, calendar).reindex(dates)
    if nav_aligned.isna().any():
        raise ValueError("区间内场外基金净值缺失")
    buy_rate = float(fund_info.get("buy_rate", 0.0))
    # 外扣法：净申购金额 = 申购金额 / (1 + 费率)
    net_factor = 1.0 / (1.0 + buy_rate)
    vals = net_factor * nav_aligned.to_numpy() / nav_aligned.iloc[0]
    idx = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates], name="date")
    nav = pd.Series(np.concatenate([[1.0], vals]), index=idx, name="nav")
    positions = pd.Series("fund", index=dates, name="position")
    return BacktestResult(
        nav=nav,
        returns=nav.pct_change().dropna().rename("return"),
        positions=positions,
        trades=empty_trades(),
        meta={"start": str(dates[0].date()), "end": str(dates[-1].date())},
    )


def run_fund_backtest(
    nav,
    x,
    buy_above,
    sell_below,
    info,
    initial="fund",
    cash_annual=0.015,
    extra_buy=None,
    start=None,
    end=None,
    alt_nav=None,
    alt_info=None,
):
    """T 日算信号、T+1 净值成交的二元全仓/空仓回测（含现金收益与申赎费）。

    `alt_nav`/`alt_info` 非空时，非目标基金状态由「现金」改为「满仓持有第二只基金」
    （位置记为 `peer`），双边申赎费按各自费率扣除。
    """
    nav = nav.astype(float)
    x = x.reindex(nav.index)
    if isinstance(buy_above, pd.Series):
        buy_above = buy_above.reindex(nav.index)
    if isinstance(sell_below, pd.Series):
        sell_below = sell_below.reindex(nav.index)
    if extra_buy is not None:
        extra_buy = extra_buy.reindex(nav.index)
    alt_arr = None
    if alt_nav is not None:
        alt_nav = alt_nav.astype(float).reindex(nav.index)
        if alt_nav.isna().any():
            raise ValueError("alt_nav 与 nav 日期不一致")
        alt_arr = alt_nav.to_numpy(dtype=float)
    off_state = "peer" if alt_arr is not None else "cash"
    dates = nav.index
    mask = pd.Series(True, index=dates)
    if start is not None:
        mask &= dates >= pd.Timestamp(start)
    if end is not None:
        mask &= dates <= pd.Timestamp(end)
    idx = np.flatnonzero(mask.to_numpy())
    if len(idx) < 2:
        raise ValueError("回测区间交易日不足 2 天")

    target_all, action_all = signal_state(x, buy_above, sell_below, initial=initial, extra_buy=extra_buy)
    # T 日收盘出信号，最早 T+1 交易日净值成交：执行目标滞后 1 个交易日
    exec_target = target_all.shift(1).fillna(initial)
    if alt_arr is not None:
        exec_target = exec_target.replace({"cash": "peer"})
    target = exec_target.iloc[idx]
    action = action_all.iloc[idx]

    rf_daily = (1.0 + cash_annual) ** (1.0 / TRADING_DAYS) - 1.0 if cash_annual > 0 else 0.0

    nav_values = np.empty(len(idx) + 1)
    nav_values[0] = 1.0
    idx_dates = [dates[idx[0]] - pd.Timedelta(days=1)] + list(dates[idx])
    equity = 1.0
    holding = initial
    entry_date = dates[idx[0]] if holding in ("fund", "peer") else None
    trades = []
    position = []
    action_series = []

    nav_arr = nav.to_numpy(dtype=float)

    def _info_of(state):
        return info if state == "fund" else (alt_info if state == "peer" else None)

    def switch(day_date, old, new, signal_date, x_val):
        nonlocal equity, entry_date
        pre_equity = equity
        fee = 0.0
        fee_buy = 0.0
        fee_sell = 0.0
        hold_days = np.nan
        penalty = False
        buy_rate = np.nan
        redeem_rate = np.nan
        old_info = _info_of(old)
        new_info = _info_of(new)
        if old_info is not None:
            hold_days = (day_date - entry_date).days if entry_date is not None else 9999
            tiers = old_info.get("redeem_tiers") or [(0, PENALTY_DAYS, PENALTY_RATE)]
            rate = redemption_rate(hold_days, tiers)
            redeem_rate = rate
            fee_sell = equity * rate
            fee += fee_sell
            penalty = hold_days < PENALTY_DAYS
            equity -= fee_sell
        if new_info is not None:
            buy_rate = float(new_info.get("buy_rate", 0.0))
            # 外扣法：申购费用 = 金额 - 金额/(1+费率)
            fee_buy = equity * buy_rate / (1.0 + buy_rate)
            fee += fee_buy
            equity -= fee_buy
        size = lambda state: 1.0 if state in ("fund", "peer") else 0.0
        trades.append(
            {
                "date": day_date,
                "signal_date": signal_date,
                "from": old,
                "to": new,
                "price": "nav",
                "x": x_val,
                "turnover": abs(size(new) - size(old)),
                "cost_amount": fee,
                "cost_pct": fee / pre_equity if pre_equity > 0 else np.nan,
                "holding_days": hold_days,
                "redeem_rate": redeem_rate,
                "penalty_7d": penalty,
                "buy_rate": buy_rate,
            }
        )
        entry_date = day_date if new_info is not None else None
        return new

    for k, pos_i in enumerate(idx):
        day_date = dates[pos_i]
        # 1) 旧持仓获得 T+1 当日收益（现金按年化 cash_annual 计息，peer 获得第二只基金当日收益）
        if k > 0:
            if holding == "fund":
                equity *= nav_arr[pos_i] / nav_arr[idx[k - 1]]
            elif holding == "peer":
                equity *= alt_arr[pos_i] / alt_arr[idx[k - 1]]
            else:
                equity *= 1.0 + rf_daily
        # 2) T+1 收盘按目标仓位换仓并扣费
        tgt = target.iloc[k]
        if tgt != holding:
            sig_i = idx[k - 1] if k > 0 else pos_i
            sig_date = dates[sig_i]
            x_val = x.iloc[sig_i] if sig_i < len(x) else np.nan
            holding = switch(day_date, holding, tgt, sig_date, x_val)
        nav_values[k + 1] = equity
        position.append(holding)
        action_series.append(action.iloc[k])

    nav_series = pd.Series(nav_values, index=pd.DatetimeIndex(idx_dates, name="date"), name="nav")
    returns = nav_series.pct_change().dropna().rename("return")
    position_s = pd.Series(position, index=dates[idx], name="position")
    action_s = pd.Series(action_series, index=dates[idx], name="action")
    trades_df = normalize_trades(pd.DataFrame(trades))
    return BacktestResult(
        nav=nav_series,
        returns=returns,
        positions=position_s,
        trades=trades_df,
        meta={
            "initial_position": initial,
            "cash_annual": cash_annual,
            "lag": 1,
            "has_peer": alt_arr is not None,
            "action": action_s,
        },
    )


def buy_hold_nav(nav, start=None, end=None):
    """死拿基准：区间起点全仓买入持有，不计申赎费。"""
    mask = pd.Series(True, index=nav.index)
    if start is not None:
        mask &= nav.index >= pd.Timestamp(start)
    if end is not None:
        mask &= nav.index <= pd.Timestamp(end)
    sub = nav.loc[mask]
    vals = (sub / sub.iloc[0]).to_numpy()
    idx = [sub.index[0] - pd.Timedelta(days=1)] + list(sub.index)
    return pd.Series(np.concatenate([[1.0], vals]), index=pd.DatetimeIndex(idx, name="date"), name="nav")


def buy_hold_result(nav, start=None, end=None):
    """死拿基准的统一 BacktestResult，便于复用基金指标计算。"""
    bh = buy_hold_nav(nav, start=start, end=end)
    positions = pd.Series("fund", index=bh.index[1:], name="position")
    return BacktestResult(
        nav=bh,
        returns=bh.pct_change().dropna().rename("return"),
        positions=positions,
        trades=empty_trades(),
        meta={"start": str(bh.index[1].date()), "end": str(bh.index[-1].date())},
    )
