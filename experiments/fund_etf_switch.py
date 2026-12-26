"""跨套件实验：场外红利基金一次性过渡到场内 ETF 轮动（只输出原始回测结果）。

对 3 只场外红利基金分别比较：
- A：纯红利基金死拿（场外复权净值，期初扣申购费）
- B：原版 159915 / 512890 轮动（初始空仓，T 日收盘信号，T+1 开盘成交）
- C：起点持有场外红利基金，首次 x<0.19 时 T+1 赎回并切入 ETF 轮动
     （T+1/T+2/T+3 开盘买入敏感性）

运行：.venv/bin/python -m experiments.fund_etf_switch
输出：results/fund_etf_switch/（含 runs/<run_id>/ 标准回测文件）
"""

from pathlib import Path

import numpy as np
import pandas as pd

from backtest.common.calendar import align_fund_nav
from backtest.common.fund_data import load_fund_info, load_fund_nav
from backtest.common.market_data import load_panel
from backtest.common.metrics import compute_metrics
from backtest.common.output import flatten_run_row, write_run_output
from backtest.common.result import BacktestResult, normalize_trades
from backtest.etf.config import load_config
from backtest.etf.engine import run_backtest
from backtest.etf.signals import compute_x, desired_positions
from backtest.fund.engine import run_fund_buy_hold
from backtest.fund.fees import redemption_rate, with_subscription_discount


ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "results" / "fund_etf_switch"
STRATEGY_CFG = ROOT / "strategies" / "etf" / "cyb_dividend.yaml"

FUNDS = {
    "017960": "招商趋势领航混合A",
    "012761": "华泰柏瑞上证红利ETF联接A",
    "021561": "天弘中证央企红利50指数发起A",
}
LOW, HIGH = 0.19, 0.34
DELAYS = (1, 2, 3)
BANK_SUBSCRIPTION_DISCOUNT = 0.1  # 银行渠道申购费 1 折


def run_fund_to_etf_transition(fund_nav, fund_info, panel, x, low, high, cfg,
                               start=None, end=None, delay=1):
    """场外基金 -> 场内 ETF 一次性过渡 + 原规则 ETF 轮动（实验用混合引擎）。"""
    delay = int(delay)
    if delay < 1:
        raise ValueError("delay 至少为 1（T+1 开盘买入）")
    fees_cfg = cfg.get("fees") or {}
    commission_rate = float(fees_cfg.get("commission_rate", 0.0002354))
    min_commission = float(fees_cfg.get("min_commission", 5.0))
    initial_capital = float(cfg.get("initial_capital", 20000.0))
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
    fnav = align_fund_nav(fund_nav, calendar).reindex(dates)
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
        net_factor = 1.0 / (1.0 + buy_rate)
        vals = net_factor * fnav_arr / fnav_arr[0]
        idx = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates], name="date")
        nav = pd.Series(np.concatenate([[1.0], vals]), index=idx, name="nav")
        return BacktestResult(
            nav=nav,
            returns=nav.pct_change().dropna().rename("return"),
            positions=pd.Series("fund", index=dates, name="position"),
            trades=normalize_trades(pd.DataFrame()),
            meta={"trigger_date": None, "redeem_date": None,
                  "etf_entry_date": None, "delay": delay},
        )

    t_idx = int(hit_idx[0])
    trigger_date = dates[t_idx]
    r_idx = t_idx + 1
    if r_idx >= len(dates):
        raise ValueError("首次触发在区间最后一个交易日，无法在 T+1 赎回")
    redeem_date = dates[r_idx]
    entry_idx = t_idx + delay
    if entry_idx >= len(dates):
        raise ValueError("首次切换的 ETF 买入日超出回测区间")
    etf_entry_date = dates[entry_idx]

    redeem_tiers = fund_info.get("redeem_tiers") or [(0, 7, 0.015)]
    hold_days = (redeem_date - entry_date).days
    redeem_rate = redemption_rate(hold_days, redeem_tiers)
    penalty = hold_days < 7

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
            equity_now = equity * fnav_arr[i] / fnav_arr[0]
            positions.append("fund")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i == r_idx:
            if entry_idx == r_idx:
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
                equity_now = proceeds
                positions.append("cash")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i < entry_idx:
            equity_now = proceeds
            positions.append("cash")
            nav_values[i + 1] = equity_now / initial_capital
            continue

        if i == entry_idx and is_first_entry:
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
    trades_df = normalize_trades(pd.DataFrame(fee_rows))
    return BacktestResult(
        nav=nav,
        returns=nav.pct_change().dropna().rename("return"),
        positions=pd.Series(positions, index=dates, name="position"),
        trades=trades_df,
        meta={
            "trigger_date": trigger_date,
            "redeem_date": redeem_date,
            "etf_entry_date": etf_entry_date,
            "delay": delay,
        },
    )


def window_bounds(fund_nav, panel_index, label, end):
    if label == "全周期":
        start = max(fund_nav.index.min(), panel_index.min())
    elif label == "近3年":
        start = max(fund_nav.index.min(), panel_index.min(), end - pd.DateOffset(years=3))
    else:
        raise ValueError(label)
    start = panel_index[panel_index >= start][0]
    return start, end


def _latest_etf_signal(panel, x, result, low, high, initial="cash", price="open"):
    desired = desired_positions(x, low, high, initial)
    date = panel.index[-1]
    xv = float(x.loc[date])
    zone = "low" if xv < low else ("high" if xv > high else "middle")
    return {
        "date": date,
        "x": xv,
        "low": low,
        "high": high,
        "zone": zone,
        "current_position": result.positions.iloc[-1],
        "target_next": desired.iloc[-1],
        "next_execution": f"next_trading_day_{price}",
    }


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config(STRATEGY_CFG)
    panel, panel_coverage = load_panel(cfg)
    x = compute_x(panel, cfg["x"])
    end = panel.index.max()
    thresholds = cfg["thresholds"]
    low = float(thresholds["low"])
    high = float(thresholds["high"])

    all_rows = []
    detail_rows = []
    first_trigger_rows = []

    def write_run(run_id, res, meta, coverage, latest_signal=None, extra_config=None):
        metrics = compute_metrics(res.nav, res.trades, res.positions)
        row = flatten_run_row(meta, metrics)
        all_rows.append(row)
        run_cfg = {
            "experiment": "fund_etf_switch",
            "run": meta,
            "etf_strategy": cfg,
            **(extra_config or {}),
        }
        write_run_output(
            OUT_DIR / "runs" / run_id,
            res,
            metrics,
            config=run_cfg,
            coverage=coverage,
            latest_signal=latest_signal,
            meta=meta,
        )
        return metrics

    for code, name in FUNDS.items():
        nav_df = load_fund_nav(code)
        fund_nav = nav_df["adj_nav"]
        info = with_subscription_discount(load_fund_info(code), BANK_SUBSCRIPTION_DISCOUNT)
        for wname in ("全周期", "近3年"):
            start, wrap_end = window_bounds(fund_nav, panel.index, wname, end)
            panel_sub = panel.loc[start:wrap_end]
            x_sub = x.loc[panel_sub.index]
            coverage = {
                "panel": panel_coverage,
                "fund": {
                    "code": code,
                    "name": name,
                    "start": str(start.date()),
                    "end": str(wrap_end.date()),
                    "buy_rate": info["buy_rate"],
                },
            }
            latest = {
                "date": panel_sub.index[-1],
                "x": float(x_sub.iloc[-1]),
                "low": low,
                "high": high,
                "zone": "low" if float(x_sub.iloc[-1]) < low else (
                    "high" if float(x_sub.iloc[-1]) > high else "middle"
                ),
                "next_execution": "next_trading_day_open",
            }

            # A: 场外基金死拿（期初扣申购费）
            res_a = run_fund_buy_hold(fund_nav, info, panel.index, start=start, end=wrap_end)
            meta_a = {
                "suite": "experiment_fund_etf_switch",
                "code": code,
                "name": name,
                "window": wname,
                "group": "A_纯红利死拿",
                "start": str(start.date()),
                "end": str(wrap_end.date()),
                "buy_rate": info["buy_rate"],
            }
            write_run(
                f"{code}_{wname}_A",
                res_a,
                meta_a,
                coverage,
                latest_signal={
                    **latest,
                    "current_position": "fund",
                    "target_next": "fund",
                },
                extra_config={"group": "A_纯红利死拿", "fund": info},
            )

            # B: 原版 ETF 轮动（初始空仓）
            res_b = run_backtest(panel_sub, x_sub, low, high, cfg, initial_position="cash")
            meta_b = {
                "suite": "experiment_fund_etf_switch",
                "code": code,
                "name": name,
                "window": wname,
                "group": "B_原版ETF轮动",
                "start": str(start.date()),
                "end": str(wrap_end.date()),
            }
            latest_b = _latest_etf_signal(panel_sub, x_sub, res_b, low, high)
            write_run(
                f"{code}_{wname}_B",
                res_b,
                meta_b,
                coverage,
                latest_signal=latest_b,
                extra_config={"group": "B_原版ETF轮动"},
            )

            # C: 红利基金一次性过渡到 ETF 轮动（T+1/T+2/T+3 开盘买入敏感性）
            for delay in DELAYS:
                res_c = run_fund_to_etf_transition(
                    fund_nav, info, panel, x, low, high, cfg,
                    start=start, end=wrap_end, delay=delay,
                )
                trade_c = res_c.trades.copy()
                penalty = bool(trade_c["penalty_7d"].fillna(False).astype(bool).any())
                first = trade_c.iloc[0] if len(trade_c) else None
                entry_price = (
                    float(panel.loc[res_c.meta["etf_entry_date"], "low_open"])
                    if res_c.meta.get("etf_entry_date") is not None else np.nan
                )
                meta_c = {
                    "suite": "experiment_fund_etf_switch",
                    "code": code,
                    "name": name,
                    "window": wname,
                    "group": f"C_过渡+ETF轮动_T+{delay}",
                    "delay": delay,
                    "start": str(start.date()),
                    "end": str(wrap_end.date()),
                    "trigger_date": str(res_c.meta["trigger_date"].date()),
                    "trigger_x": float(x.loc[res_c.meta["trigger_date"]]),
                    "redeem_date": str(res_c.meta["redeem_date"].date()),
                    "etf_entry_date": str(res_c.meta["etf_entry_date"].date()),
                    "etf_entry_open": entry_price,
                    "fund_buy_rate": info["buy_rate"],
                    "holding_days": int(first["holding_days"]),
                    "redeem_rate": float(first["redeem_rate"]),
                    "penalty_7d": penalty,
                }
                latest_c = _latest_etf_signal(
                    panel_sub, x_sub, res_c, low, high, initial="cash"
                )
                write_run(
                    f"{code}_{wname}_C_T{delay}",
                    res_c,
                    meta_c,
                    coverage,
                    latest_signal=latest_c,
                    extra_config={"group": f"C_过渡+ETF轮动_T+{delay}", "fund": info, "delay": delay},
                )
                if delay == 1:
                    first_trigger_rows.append(
                        {
                            "code": code,
                            "name": name,
                            "window": wname,
                            "start": str(start.date()),
                            "end": str(wrap_end.date()),
                            "trigger_date": str(res_c.meta["trigger_date"].date()),
                            "trigger_x": float(x.loc[res_c.meta["trigger_date"]]),
                            "redeem_date": str(res_c.meta["redeem_date"].date()),
                            "holding_days": int(first["holding_days"]),
                            "redeem_rate": float(first["redeem_rate"]),
                            "penalty_7d": bool(first["penalty_7d"]),
                            "etf_entry_date_T1": str(res_c.meta["etf_entry_date"].date()),
                        }
                    )
                for _, tr in trade_c.iterrows():
                    detail_rows.append(
                        {
                            "code": code,
                            "name": name,
                            "window": wname,
                            "delay": delay,
                            "date": str(pd.Timestamp(tr["date"]).date()),
                            "signal_date": str(pd.Timestamp(tr["signal_date"]).date()),
                            "from": tr["from"],
                            "to": tr["to"],
                            "price": tr["price"],
                            "x": tr["x"],
                            "holding_days": tr["holding_days"],
                            "redeem_rate": tr["redeem_rate"],
                            "penalty_7d": bool(tr["penalty_7d"]) if pd.notna(tr["penalty_7d"]) else False,
                            "cost_amount": tr["cost_amount"],
                            "cost_pct": tr["cost_pct"],
                        }
                    )

    runs = pd.DataFrame(all_rows)
    runs.to_csv(OUT_DIR / "all_runs.csv", index=False, float_format="%.8f")
    pd.DataFrame(first_trigger_rows).to_csv(
        OUT_DIR / "first_triggers.csv", index=False, float_format="%.8f"
    )
    pd.DataFrame(detail_rows).to_csv(
        OUT_DIR / "transition_trades.csv", index=False, float_format="%.8f"
    )

    # 相关系数：场外基金日收益率 vs H30269 / 创业板指 / 两只 ETF
    corr_rows = []
    idx_close = panel["num_close"]
    div_close = panel["den_close"]
    low_close = panel["low_close"]
    high_close = panel["high_close"]
    for code, name in FUNDS.items():
        fund_nav = load_fund_nav(code)["adj_nav"]
        aligned = fund_nav.reindex(panel.index).ffill()
        fund_ret = aligned.pct_change()
        for wname in ("全周期", "近3年"):
            start, wrap_end = window_bounds(fund_nav, panel.index, wname, end)
            for series_name, price in (
                ("H30269红利低波", div_close),
                ("399006创业板指", idx_close),
                ("159915创业板ETF", low_close),
                ("512890红利低波ETF", high_close),
            ):
                mret = price.pct_change().loc[start:wrap_end]
                fret = fund_ret.loc[start:wrap_end]
                both = pd.concat([fret, mret], axis=1).dropna()
                corr_rows.append(
                    {
                        "code": code,
                        "name": name,
                        "window": wname,
                        "series": series_name,
                        "corr": float(both.iloc[:, 0].corr(both.iloc[:, 1])),
                        "start": str(start.date()),
                        "end": str(wrap_end.date()),
                        "n_obs": len(both),
                    }
                )
    pd.DataFrame(corr_rows).to_csv(
        OUT_DIR / "correlations.csv", index=False, float_format="%.8f"
    )

    latest_date = panel.index[-1]
    latest_x = float(x.loc[latest_date])
    zone = "low" if latest_x < low else ("high" if latest_x > high else "middle")
    pd.DataFrame(
        [
            {
                "date": str(latest_date.date()),
                "x": latest_x,
                "low": low,
                "high": high,
                "zone": zone,
                "trigger_now": latest_x < low,
                "margin_to_low_pct": latest_x / low - 1.0,
            }
        ]
    ).to_csv(OUT_DIR / "latest_signal.csv", index=False, float_format="%.8f")

    print("output:", OUT_DIR)
    print(
        runs[
            [
                "code", "window", "group", "total_return", "cagr",
                "max_drawdown", "sharpe", "trades",
            ]
        ].to_string(index=False, float_format=lambda v: f"{v:.4f}")
    )
    print(f"\nlatest {latest_date.date()} x={latest_x:.8f} zone={zone}")


if __name__ == "__main__":
    main()
