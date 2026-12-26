"""8 只重点基金的新信号 S5~S8 批量回测，与死拿、上一轮最优对比。

运行：.venv/bin/python -m experiments.fund_signals_v2
输出：results/fund_signals_v2/
"""

import ast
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
OUT_DIR = ROOT / "results" / "fund_signals_v2"
PREV_DIR = ROOT / "results" / "fund_signals"
PEER_CODE = "012761"

FUNDS = {
    "166005": "上一轮跑输",
    "001475": "上一轮跑输",
    "004877": "上一轮跑输",
    "017964": "上一轮跑输",
    "011369": "上一轮有效",
    "007817": "上一轮有效",
    "001664": "上一轮有效",
    "014414": "上一轮有效",
}

NEW_STRATEGIES = [
    ("S5", "zscore", {"N": 60}),
    ("S5", "zscore", {"N": 120}),
    ("S6", "sharpe_momentum", {"N": 40}),
    ("S6", "sharpe_momentum", {"N": 60}),
    ("S7", "rel_percentile", {"window": 250}),
    ("S8", "donchian", {"N_in": 40, "N_out": 20}),
    ("S8", "donchian", {"N_in": 60, "N_out": 30}),
]

WINDOWS = [
    ("全周期", None, None),
    ("2026-05-01至今", "2026-05-01", None),
    ("2026-06-01至今", "2026-06-01", None),
]

KIND_OF_SID = {"S1": "ma_dev", "S2": "trailing_stop", "S3": "ma_ratio", "S4": "bond_circuit"}


def param_label(sid, kind, params):
    if kind == "zscore":
        return f"S5 Z-Score N={params['N']}"
    if kind == "sharpe_momentum":
        return f"S6 夏普动量 N={params['N']}"
    if kind == "rel_percentile":
        return f"S7 红利相对分位 {params['window']}日"
    if kind == "donchian":
        return f"S8 唐奇安({params['N_in']},{params['N_out']})"
    if kind == "ma_dev":
        return f"S1 均线偏离 N={params['N']}"
    if kind == "trailing_stop":
        return f"S2 滚动止盈 M={params['M']}"
    if kind == "ma_ratio":
        return f"S3 双均线 ({params['short']},{params['long']})"
    return f"S4 固收熔断 {params['sell']:.3f}"


def action_label(action, current_pos, sid):
    pos_name = {"fund": "满仓", "peer": "红利", "cash": "空仓"}.get(current_pos, current_pos)
    if action == "buy":
        return "全仓持有"
    if action == "sell":
        return "全仓切换至红利012761" if sid == "S7" else "全仓卖出"
    return f"观望保持（当前{pos_name}）"


def bh_result(nav, start=None, end=None):
    """死拿基准伪结果，用于统一 compute_fund_metrics。"""
    bh = buy_hold_nav(nav, start=start, end=end)
    return type("B", (), {
        "nav": bh,
        "returns": bh.pct_change().dropna(),
        "position": pd.Series("fund", index=bh.index[1:]),
        "trades": pd.DataFrame(columns=[
            "date", "signal_date", "from", "to", "holding_days",
            "redeem_rate", "buy_rate", "fee_pct", "penalty_7d",
        ]),
        "action": pd.Series("hold", index=bh.index[1:]),
    })()


def score_clean(row):
    return (
        row["excess_cagr"]
        + 0.20 * row["mdd_improvement"]
        + 0.10 * row["sharpe_improvement"]
        - 0.02 * max(0.0, row["strat_annual_trades"] - 4.0)
        - 0.25 * row["strat_penalty_trades"]
        - (0.02 if row["strat_annual_trades"] > 6.0 else 0.0)
    )


def load_prev_best():
    ov = pd.read_csv(PREV_DIR / "overview.csv", dtype={"code": str})
    runs = pd.read_csv(PREV_DIR / "all_runs.csv", dtype={"code": str})
    out = {}
    for _, r in ov[ov["code"].isin(FUNDS)].iterrows():
        hit = runs[(runs["code"] == r["code"]) & (runs["window"] == "全周期")
                   & (runs["strategy"] == r["best_strategy"])]
        assert len(hit) == 1, (r["code"], r["best_strategy"])
        h = hit.iloc[0]
        out[r["code"]] = {
            "strategy_id": h["strategy_id"],
            "kind": KIND_OF_SID[h["strategy_id"]],
            "params": ast.literal_eval(h["params"]),
            "label": f"上一轮：{h['strategy']}",
        }
    return out


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prev_best = load_prev_best()
    peer_nav = load_fund_nav(PEER_CODE)["adj_nav"]
    peer_info = load_fund_info(PEER_CODE)
    all_runs = []
    latest_rows = []

    for code, bucket in FUNDS.items():
        nav_full = load_fund_nav(code)["adj_nav"]
        info = load_fund_info(code)
        # S7 需要基金与红利基金的共同交易日；所有策略/基准统一在该共同区间对比，避免窗口错位
        common = nav_full.index.intersection(peer_nav.index)
        nav = nav_full.loc[common]
        peer = peer_nav.loc[common]
        strategies = NEW_STRATEGIES + [
            ("PREV", prev_best[code]["kind"], prev_best[code]["params"])
        ]

        for sid, kind, params in strategies:
            if sid == "PREV":
                pb = prev_best[code]
                sid_src, label = "PREV", pb["label"]
                x, buy_above, sell_below = compute_signal(nav, pb["kind"], **pb["params"])[:3]
                disp_x, disp_buy, disp_sell = x, buy_above, sell_below
                extra_buy = None
                run_alt = False
            else:
                sid_src, label = sid, param_label(sid, kind, params)
                sig = compute_signal(nav, kind, **params)
                x, buy_above, sell_below = sig[:3]
                extra_buy = sig[4] if len(sig) > 4 else None
                run_alt = (sid == "S7")
                if sid == "S7":
                    # 展示分位数 p（越小越应持有本基金；>0.8 切红利）
                    disp_x, disp_buy, disp_sell = 1.0 - x, 0.2, 0.8
                elif sid == "S8":
                    # 展示通道位置 (净值-L)/(H-L)：>1 突破上轨买，<0 跌破下轨卖
                    disp_x = x / buy_above.replace(0, np.nan)
                    disp_buy, disp_sell = 1.0, 0.0
                else:
                    disp_x, disp_buy, disp_sell = x, buy_above, sell_below

            target_all, action_all = signal_state(
                x, buy_above, sell_below, initial="fund", extra_buy=extra_buy
            )
            for wname, start, end in WINDOWS:
                res = run_fund_backtest(
                    nav, x, buy_above, sell_below, info,
                    initial="fund", extra_buy=extra_buy, start=start, end=end,
                    alt_nav=peer if run_alt else None,
                    alt_info=peer_info if run_alt else None,
                )
                bh = buy_hold_nav(nav, start=start, end=end)
                m = compute_fund_metrics(res, bh)
                bm = compute_fund_metrics(bh_result(nav, start=start, end=end))
                row = {
                    "bucket": bucket,
                    "code": code,
                    "name": info["name"],
                    "strategy_id": sid_src,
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
                    "strat_trades": m["trades"],
                    "strat_annual_trades": m["annual_trades"],
                    "strat_penalty_trades": m["penalty_trades"],
                    "strat_trade_win_rate": m["trade_win_rate"],
                    "strat_daily_win_rate": m["daily_win_rate"],
                    "strat_time_in_market": m["time_in_market"],
                    "bh_total_return": bm["total_return"],
                    "bh_cagr": bm["cagr"],
                    "bh_max_drawdown": bm["max_drawdown"],
                    "bh_sharpe": bm["sharpe"],
                    "excess_cagr": m["cagr"] - bm["cagr"],
                    "excess_total_return": m["total_return"] - bm["total_return"],
                    "mdd_improvement": m["max_drawdown"] - bm["max_drawdown"],
                    "sharpe_improvement": m["sharpe"] - bm["sharpe"],
                    "buy_above": disp_buy,
                    "sell_below": disp_sell,
                    "latest_x": float(disp_x.iloc[-1]),
                    "latest_action": action_label(action_all.iloc[-1], res.position.iloc[-1], sid_src),
                    "current_position": res.position.iloc[-1],
                    "latest_target": target_all.iloc[-1],
                    "latest_signal_date": m["end"],
                }
                row["score_clean"] = score_clean(row) if wname == "全周期" else np.nan
                if sid != "PREV":
                    row["eligible"] = (
                        (row["strat_penalty_trades"] == 0)
                        and (row["strat_annual_trades"] <= 6.0)
                        and (row["strat_trades"] >= 2)
                    )
                else:
                    row["eligible"] = True
                all_runs.append(row)
                if wname == "全周期":
                    latest_rows.append(row)

    runs_df = pd.DataFrame(all_runs)
    runs_df.to_csv(OUT_DIR / "all_runs.csv", index=False, float_format="%.6f")
    pd.DataFrame(latest_rows).to_csv(OUT_DIR / "latest_signals.csv", index=False, float_format="%.6f")

    # 每只基金：全周期「合格新信号」最优 vs 上一轮最优 vs 死拿
    full = runs_df[runs_df["window"] == "全周期"].copy()
    may = runs_df[runs_df["window"] == "2026-05-01至今"].set_index(["code", "strategy"])
    jun = runs_df[runs_df["window"] == "2026-06-01至今"].set_index(["code", "strategy"])
    overview = []
    for code, grp in full.groupby("code", sort=False):
        prev = grp[grp["strategy_id"] == "PREV"].iloc[0]
        new = grp[grp["strategy_id"] != "PREV"].copy()
        elig = new[new["eligible"]]
        pool = elig if len(elig) else new
        best = pool.sort_values("score_clean", ascending=False).iloc[0]
        # 新信号中全周期超额最高的合格方案（便于看“是否能跑赢死拿”）
        best_excess = elig.sort_values("excess_cagr", ascending=False).iloc[0] if len(elig) else best
        m, j = may.loc[(code, best["strategy"])], jun.loc[(code, best["strategy"])]
        pm = may.loc[(code, prev["strategy"])]
        overview.append({
            "bucket": best["bucket"],
            "code": code,
            "name": best["name"],
            "prev_strategy": prev["strategy"],
            "prev_cagr": prev["strat_cagr"],
            "prev_bh_cagr": prev["bh_cagr"],
            "prev_excess_cagr": prev["excess_cagr"],
            "prev_mdd": prev["strat_max_drawdown"],
            "prev_bh_mdd": prev["bh_max_drawdown"],
            "prev_sharpe": prev["strat_sharpe"],
            "prev_bh_sharpe": prev["bh_sharpe"],
            "prev_annual_trades": prev["strat_annual_trades"],
            "prev_penalty_trades": prev["strat_penalty_trades"],
            "prev_may_excess": pm["excess_total_return"],
            "best_new_strategy": best["strategy"],
            "best_new_eligible": bool(best["eligible"]),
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
            "may_total": m["strat_total_return"],
            "may_bh_total": m["bh_total_return"],
            "may_excess": m["excess_total_return"],
            "may_mdd": m["strat_max_drawdown"],
            "may_bh_mdd": m["bh_max_drawdown"],
            "jun_total": j["strat_total_return"],
            "jun_bh_total": j["bh_total_return"],
            "jun_excess": j["excess_total_return"],
            "max_eligible_excess_cagr": best_excess["excess_cagr"],
            "max_eligible_strategy": best_excess["strategy"],
            "latest_x": best["latest_x"],
            "buy_above": best["buy_above"],
            "sell_below": best["sell_below"],
            "latest_action": best["latest_action"],
            "current_position": best["current_position"],
            "latest_target": best["latest_target"],
            "latest_signal_date": best["end"],
        })
    ov = pd.DataFrame(overview)
    ov.to_csv(OUT_DIR / "overview.csv", index=False, float_format="%.6f")
    print(OUT_DIR, "runs:", len(runs_df), "funds:", len(ov))
    pd.set_option("display.width", 250, "display.max_columns", 40)
    print(ov[["bucket", "code", "prev_strategy", "prev_excess_cagr", "best_new_strategy",
              "full_excess_cagr", "full_mdd", "full_bh_mdd", "annual_trades", "penalty_trades",
              "may_excess", "latest_x", "latest_action"]]
          .to_string(index=False, float_format=lambda v: f"{v:.3f}"))


if __name__ == "__main__":
    main()
