"""场外红利基金 -> 场内创业板/红利低波 ETF 轮动策略回测。

对 3 只场外红利基金分别比较：
- A：纯红利基金死拿（场外复权净值，期初扣申购费）
- B：原版 159915 / 512890 轮动（初始空仓，T 日收盘信号，T+1 开盘成交）
- C：起点持有场外红利基金，首次 x<0.19 时 T+1 赎回并切入 ETF 轮动（T+1/T+2/T+3 开盘买入敏感性）

运行：.venv/bin/python -m experiments.fund_etf_switch
输出：results/fund_etf_switch/
"""

from pathlib import Path

import numpy as np
import pandas as pd

from backtest.config import load_config
from backtest.data import load_panel
from backtest.engine import run_backtest
from backtest.funds import load_fund_info, load_fund_nav, redemption_rate
from backtest.metrics import compute_metrics
from backtest.signals import compute_x
from backtest.transition import run_fund_buy_hold, run_fund_to_etf_transition


ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "fund_etf_switch"
STRATEGY_CFG = ROOT / "strategies" / "cyb_dividend.yaml"

FUNDS = {
    "017960": "招商趋势领航混合A",
    "012761": "华泰柏瑞上证红利ETF联接A",
    "021561": "天弘中证央企红利50指数发起A",
}
LOW, HIGH = 0.19, 0.34
DELAYS = (1, 2, 3)
BANK_SUBSCRIPTION_DISCOUNT = 0.1  # 银行渠道申购费 1 折


def with_bank_discount(info):
    """按用户银行渠道口径：申购费 = 原申购费率 × 1 折。"""
    out = dict(info)
    raw = out.get("buy_rate_raw")
    if raw is not None:
        out["buy_rate"] = float(raw) * BANK_SUBSCRIPTION_DISCOUNT
    return out


def window_bounds(fund_nav, panel_index, label, end):
    if label == "全周期":
        start = max(fund_nav.index.min(), panel_index.min())
    elif label == "近3年":
        start = max(fund_nav.index.min(), panel_index.min(), end - pd.DateOffset(years=3))
    else:
        raise ValueError(label)
    start = panel_index[panel_index >= start][0]
    return start, end


def metric_row(nav, returns, positions, trades, code, name, window, group, start, end, **extra):
    m = compute_metrics(nav, trades=trades, positions=positions)
    row = {
        "code": code,
        "name": name,
        "window": window,
        "start": str(start.date()),
        "end": str(end.date()),
        "group": group,
        "total_return": m["total_return"],
        "cagr": m["cagr"],
        "max_drawdown": m["max_drawdown"],
        "annual_volatility": m["annual_volatility"],
        "sharpe": m["sharpe"],
        "calmar": m["calmar"],
        "switches": int(m["trades"]) if pd.notna(m["trades"]) else 0,
        "turnover": m["turnover"] if pd.notna(m["turnover"]) else 0.0,
        "time_in_market": m["time_in_market"],
    }
    row.update(extra)
    return row


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config(STRATEGY_CFG)
    panel, coverage = load_panel(cfg)
    x = compute_x(panel, cfg["x"])
    end = panel.index.max()

    all_rows = []
    detail_rows = []
    first_trigger_rows = []

    for code, name in FUNDS.items():
        nav_df = load_fund_nav(code)
        fund_nav = nav_df["adj_nav"]
        info = with_bank_discount(load_fund_info(code))
        for wname in ("全周期", "近3年"):
            start, wrap_end = window_bounds(fund_nav, panel.index, wname, end)
            panel_sub = panel.loc[start:wrap_end]
            x_sub = x.loc[panel_sub.index]

            # A: 场外基金死拿（期初扣申购费）
            res_a = run_fund_buy_hold(fund_nav, info, panel.index, start=start, end=wrap_end)
            all_rows.append(
                metric_row(
                    res_a.nav, res_a.returns, res_a.positions, res_a.trades,
                    code, name, wname, "A_纯红利死拿", start, wrap_end,
                    buy_rate=info["buy_rate"],
                )
            )

            # B: 原版 ETF 轮动（初始空仓）
            res_b = run_backtest(
                panel_sub, x_sub, LOW, HIGH, cfg, initial_position="cash"
            )
            all_rows.append(
                metric_row(
                    res_b.nav, res_b.returns, res_b.positions, res_b.trades,
                    code, name, wname, "B_原版ETF轮动", start, wrap_end,
                )
            )

            # C: 红利基金一次性过渡到 ETF 轮动（T+1/T+2/T+3 开盘买入敏感性）
            for delay in DELAYS:
                res_c = run_fund_to_etf_transition(
                    fund_nav, info, panel, x, LOW, HIGH, cfg,
                    start=start, end=wrap_end, delay=delay,
                )
                trade_c = res_c.trades.copy()
                penalty = bool(trade_c["penalty_7d"].fillna(False).astype(bool).any())
                first = trade_c.iloc[0] if len(trade_c) else None
                entry_price = (
                    float(panel.loc[res_c.etf_entry_date, "low_open"])
                    if res_c.etf_entry_date is not None else np.nan
                )
                all_rows.append(
                    metric_row(
                        res_c.nav, res_c.returns, res_c.positions, res_c.trades,
                        code, name, wname, f"C_过渡+ETF轮动_T+{delay}", start, wrap_end,
                        trigger_date=str(res_c.trigger_date.date()) if res_c.trigger_date is not None else "",
                        trigger_x=float(x.loc[res_c.trigger_date]) if res_c.trigger_date is not None else np.nan,
                        redeem_date=str(res_c.redeem_date.date()) if res_c.redeem_date is not None else "",
                        etf_entry_date=str(res_c.etf_entry_date.date()) if res_c.etf_entry_date is not None else "",
                        etf_entry_open=entry_price,
                        fund_buy_rate=info["buy_rate"],
                        holding_days=int(first["holding_days"]) if first is not None and pd.notna(first["holding_days"]) else np.nan,
                        redeem_rate=float(first["redeem_rate"]) if first is not None and pd.notna(first["redeem_rate"]) else np.nan,
                        penalty_7d=penalty,
                    )
                )
                if delay == 1:
                    first_trigger_rows.append(
                        {
                            "code": code,
                            "name": name,
                            "window": wname,
                            "start": str(start.date()),
                            "end": str(wrap_end.date()),
                            "trigger_date": str(res_c.trigger_date.date()),
                            "trigger_x": float(x.loc[res_c.trigger_date]),
                            "redeem_date": str(res_c.redeem_date.date()),
                            "holding_days": int(first["holding_days"]),
                            "redeem_rate": float(first["redeem_rate"]),
                            "penalty_7d": bool(first["penalty_7d"]),
                            "etf_entry_date_T1": str(res_c.etf_entry_date.date()),
                        }
                    )
                # 保存 C 的关键切换明细（首笔 + 后续 ETF 轮动）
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
    runs.to_csv(OUT_DIR / "all_runs.csv", index=False, float_format="%.6f")
    pd.DataFrame(first_trigger_rows).to_csv(
        OUT_DIR / "first_triggers.csv", index=False, float_format="%.6f"
    )
    pd.DataFrame(detail_rows).to_csv(
        OUT_DIR / "transition_trades.csv", index=False, float_format="%.6f"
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
                corr = float(both.iloc[:, 0].corr(both.iloc[:, 1]))
                corr_rows.append(
                    {
                        "code": code,
                        "name": name,
                        "window": wname,
                        "series": series_name,
                        "corr": corr,
                        "start": str(start.date()),
                        "end": str(wrap_end.date()),
                        "n_obs": len(both),
                    }
                )
    corr_df = pd.DataFrame(corr_rows)
    corr_df.to_csv(OUT_DIR / "correlations.csv", index=False, float_format="%.6f")

    latest_date = panel.index[-1]
    latest_x = float(x.loc[latest_date])
    pd.DataFrame(
        [
            {
                "date": str(latest_date.date()),
                "x": latest_x,
                "low": LOW,
                "high": HIGH,
                "zone": "观望带（0.19≤x≤0.34）" if LOW <= latest_x <= HIGH else "",
                "trigger_now": latest_x < LOW,
                "action": "继续持有红利基金，等待 x<0.19" if latest_x >= LOW else "满足切换条件",
                "margin_to_low_pct": latest_x / LOW - 1.0,
            }
        ]
    ).to_csv(OUT_DIR / "latest_signal.csv", index=False, float_format="%.6f")

    # 控制台摘要
    pd.set_option("display.width", 260, "display.max_columns", 40)
    cols = [
        "code", "window", "group", "total_return", "cagr", "max_drawdown",
        "sharpe", "switches", "trigger_date", "redeem_date", "etf_entry_date",
        "holding_days", "redeem_rate", "penalty_7d",
    ]
    print("output:", OUT_DIR)
    print(runs[cols].to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print("\ncorrelations:")
    print(corr_df.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nlatest {latest_date.date()} x={latest_x:.6f}")


if __name__ == "__main__":
    main()
