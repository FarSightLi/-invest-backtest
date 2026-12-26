"""场外基金四套二元信号的批量回测与对比分析。

运行：.venv/bin/python -m experiments.fund_signals
输出：results/fund_signals/
"""

from pathlib import Path

import numpy as np
import pandas as pd

from backtest.funds import (
    compute_fund_metrics,
    compute_signal,
    buy_hold_nav,
    load_fund_info,
    load_fund_nav,
    run_fund_backtest,
    signal_state,
)


ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "fund_signals"

GROUPS = {
    "B-红利防御": ["017960", "012761", "021561"],
    "D-强周期主题": ["014414", "001475", "011020", "007817"],
    "E-主动成长": ["001164", "166005", "001664", "011369"],
    "C-跨市场QDII": ["004877", "968075"],
    "A-纯债固收": ["021151", "009689", "018736"],
    "待核对补充": ["017964", "003026", "019364"],
}

STRATEGIES = [
    ("S1", "ma_dev", {"N": 20}),
    ("S1", "ma_dev", {"N": 40}),
    ("S1", "ma_dev", {"N": 60}),
    ("S2", "trailing_stop", {"M": 60}),
    ("S2", "trailing_stop", {"M": 120}),
    ("S3", "ma_ratio", {"short": 10, "long": 30}),
    ("S3", "ma_ratio", {"short": 20, "long": 60}),
    ("S4", "bond_circuit", {"window": 20, "sell": -0.015}),
    ("S4", "bond_circuit", {"window": 20, "sell": -0.02}),
]

WINDOWS = [("全周期", None, None), ("2026-05-01至今", "2026-05-01", None), ("2026-06-01至今", "2026-06-01", None)]

# 策略四仅用于纯债/固收；其余基金使用 S1/S2/S3（各组“重点跑”的策略见报告）
ALLOWED = {g: ("S4",) if g == "A-纯债固收" else ("S1", "S2", "S3") for g in GROUPS}
ALLOWED_CODES = {"019364": ("S4",)}


def param_label(sid, kind, params):
    if kind == "ma_dev":
        return f"S1 均线偏离 N={params['N']}"
    if kind == "trailing_stop":
        return f"S2 滚动止盈 M={params['M']}"
    if kind == "ma_ratio":
        return f"S3 双均线 ({params['short']},{params['long']})"
    return f"S4 固收熔断 {params['sell']:.3f}"


def action_label(action, current_pos):
    if action == "buy":
        return "全仓持有"
    if action == "sell":
        return "全仓卖出"
    return f"观望保持（当前{'满仓' if current_pos == 'fund' else '空仓'}）"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_runs = []
    infos = []
    latest_rows = []

    for group, codes in GROUPS.items():
        for code in codes:
            nav_df = load_fund_nav(code)
            nav = nav_df["adj_nav"]
            info = load_fund_info(code)
            infos.append(
                {
                    "group": group,
                    "code": code,
                    "name": info["name"],
                    "fund_type": info["fund_type"],
                    "buy_rate": info["buy_rate"],
                    "buy_rate_raw": info["buy_rate_raw"],
                    "redeem_tiers": str(info["redeem_tiers"]),
                    "start": str(nav.index.min().date()),
                    "end": str(nav.index.max().date()),
                    "rows": len(nav),
                    "div_events": int((nav_df["dividend"] > 1e-6).sum()),
                    "source": f"eastmoney_pingzhong+sina" if len(nav) > 0 else "",
                }
            )
            allowed = ALLOWED_CODES.get(code, ALLOWED[group])
            for sid, kind, params in STRATEGIES:
                if sid not in allowed:
                    continue
                sig = compute_signal(nav, kind, **params)
                x, buy_above, sell_below, label = sig[:4]
                extra_buy = sig[4] if len(sig) > 4 else None
                target_all, action_all = signal_state(
                    x, buy_above, sell_below, initial="fund", extra_buy=extra_buy
                )
                for wname, start, end in WINDOWS:
                    res = run_fund_backtest(
                        nav, x, buy_above, sell_below, info,
                        initial="fund", extra_buy=extra_buy, start=start, end=end,
                    )
                    bh = buy_hold_nav(nav, start=start, end=end)
                    m = compute_fund_metrics(res, bh)
                    bm = compute_fund_metrics(
                        type("B", (), {
                            "nav": bh,
                            "returns": bh.pct_change().dropna(),
                            "position": pd.Series("fund", index=bh.index[1:]),
                            "trades": pd.DataFrame(
                                columns=["date", "signal_date", "from", "to", "holding_days",
                                         "redeem_rate", "buy_rate", "fee_pct", "penalty_7d"]
                            ),
                            "action": pd.Series("hold", index=bh.index[1:]),
                        })()
                    )
                    row = {
                        "group": group,
                        "code": code,
                        "name": info["name"],
                        "strategy_id": sid,
                        "strategy": label,
                        "params": str(params),
                        "window": wname,
                        "start": m["start"],
                        "end": m["end"],
                        "years": m["years"],
                        "strat_total_return": m["total_return"],
                        "strat_cagr": m["cagr"],
                        "strat_max_drawdown": m["max_drawdown"],
                        "strat_sharpe": m["sharpe"],
                        "strat_annual_volatility": m["annual_volatility"],
                        "strat_calmar": m["calmar"],
                        "strat_trades": m["trades"],
                        "strat_annual_trades": m["annual_trades"],
                        "strat_penalty_trades": m["penalty_trades"],
                        "strat_time_in_market": m["time_in_market"],
                        "strat_daily_win_rate": m["daily_win_rate"],
                        "strat_trade_win_rate": m["trade_win_rate"],
                        "strat_daily_win_vs_bh": m["daily_win_vs_bh"],
                        "bh_total_return": bm["total_return"],
                        "bh_cagr": bm["cagr"],
                        "bh_max_drawdown": bm["max_drawdown"],
                        "bh_sharpe": bm["sharpe"],
                        "bh_daily_win_rate": bm["daily_win_rate"],
                        "excess_cagr": m["cagr"] - bm["cagr"],
                        "excess_total_return": m["total_return"] - bm["total_return"],
                        "mdd_improvement": m["max_drawdown"] - bm["max_drawdown"],
                        "sharpe_improvement": m["sharpe"] - bm["sharpe"],
                        "buy_above": buy_above,
                        "sell_below": sell_below,
                        "latest_x": float(x.iloc[-1]),
                        "latest_action": action_label(action_all.iloc[-1], res.position.iloc[-1]),
                        "current_position": res.position.iloc[-1],
                        "latest_target": target_all.iloc[-1],
                        "latest_prev_target": target_all.iloc[-2] if len(target_all) > 1 else target_all.iloc[-1],
                    }
                    # 综合评分：超额年化 + 回撤改善 + 夏普改善 - 换手/7天罚没惩罚
                    row["score"] = (
                        row["excess_cagr"]
                        + 0.25 * row["mdd_improvement"]
                        + 0.15 * row["sharpe_improvement"]
                        - 0.015 * max(0.0, row["strat_annual_trades"] - 4.0)
                        - 0.04 * min(2, row["strat_penalty_trades"])
                    )
                    # 严格版评分：重罚 7 天惩罚性赎回与高换手，用于筛出可实盘方案
                    row["score_clean"] = (
                        row["excess_cagr"]
                        + 0.20 * row["mdd_improvement"]
                        + 0.10 * row["sharpe_improvement"]
                        - 0.02 * max(0.0, row["strat_annual_trades"] - 4.0)
                        - 0.25 * row["strat_penalty_trades"]
                        - (0.02 if row["strat_annual_trades"] > 6.0 else 0.0)
                    )
                    all_runs.append(row)
                    if wname == "全周期":
                        latest_rows.append(row)

    runs_df = pd.DataFrame(all_runs)
    runs_df.to_csv(OUT_DIR / "all_runs.csv", index=False, float_format="%.6f")
    info_df = pd.DataFrame(infos)
    info_df.to_csv(OUT_DIR / "fund_info.csv", index=False)
    pd.DataFrame(latest_rows).to_csv(
        OUT_DIR / "latest_signals.csv", index=False, float_format="%.6f"
    )

    # 每只基金全周期最优（综合评分，且要求至少 2 次交易以避免“不交易”凑数）
    full = runs_df[runs_df["window"] == "全周期"].copy()
    may = runs_df[runs_df["window"] == "2026-05-01至今"].set_index(["code", "strategy_id", "params"])
    jun = runs_df[runs_df["window"] == "2026-06-01至今"].set_index(["code", "strategy_id", "params"])
    overview = []
    for code, grp in full.groupby("code", sort=False):
        traded = grp[grp["strat_trades"] >= 2]
        clean = traded[(traded["strat_penalty_trades"] == 0) & (traded["strat_annual_trades"] <= 6.0)]
        pool = clean if len(clean) else (traded if len(traded) else grp)
        best = pool.sort_values("score_clean", ascending=False).iloc[0]
        key = (code, best["strategy_id"], best["params"])
        mrow = may.loc[key]
        jrow = jun.loc[key]
        overview.append(
            {
                "group": best["group"],
                "code": code,
                "name": best["name"],
                "best_strategy": best["strategy"],
                "score": best["score_clean"],
                "full_cagr": best["strat_cagr"],
                "full_bh_cagr": best["bh_cagr"],
                "full_excess_cagr": best["excess_cagr"],
                "full_mdd": best["strat_max_drawdown"],
                "full_bh_mdd": best["bh_max_drawdown"],
                "full_sharpe": best["strat_sharpe"],
                "full_bh_sharpe": best["bh_sharpe"],
                "full_trade_win": best["strat_trade_win_rate"],
                "full_daily_win": best["strat_daily_win_rate"],
                "annual_trades": best["strat_annual_trades"],
                "penalty_trades": best["strat_penalty_trades"],
                "may_total": mrow["strat_total_return"],
                "may_bh_total": mrow["bh_total_return"],
                "may_excess": mrow["excess_total_return"],
                "may_mdd": mrow["strat_max_drawdown"],
                "may_bh_mdd": mrow["bh_max_drawdown"],
                "may_annual_trades": mrow["strat_annual_trades"],
                "jun_total": jrow["strat_total_return"],
                "jun_bh_total": jrow["bh_total_return"],
                "jun_excess": jrow["excess_total_return"],
                "latest_x": best["latest_x"],
                "buy_above": best["buy_above"],
                "sell_below": best["sell_below"],
                "latest_action": best["latest_action"],
                "current_position": best["current_position"],
                "latest_target": best["latest_target"],
                "latest_signal_date": best["end"],
            }
        )
    ov = pd.DataFrame(overview)
    ov.to_csv(OUT_DIR / "overview.csv", index=False, float_format="%.6f")
    print(OUT_DIR)
    print("runs:", len(runs_df), "funds:", len(infos))
    pd.set_option("display.width", 220, "display.max_columns", 40)
    print(
        ov[["group", "code", "name", "best_strategy", "full_excess_cagr", "full_mdd",
            "full_bh_mdd", "annual_trades", "may_excess", "latest_x", "latest_action"]]
        .to_string(index=False, float_format=lambda v: f"{v:.3f}")
    )


if __name__ == "__main__":
    main()
