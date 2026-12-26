"""黄金相关比价轮动研究：黄金/白银、黄金/原油、标普500/黄金。

数据说明：Yahoo Finance 与 FRED 在当前网络不可达（Yahoo 403，FRED SP500 仅有近 10 年），
统一使用东方财富全球行情：
- 黄金期货连续：101.GC00Y（对应 GC=F，1990 起）
- 白银期货连续：101.SI00Y（对应 SI=F，仅 2011-07 起）
- 黄金/白银现货：122.XAU / 122.XAG（1992 起，与期货走势几乎一致，用于 GSR 长历史样本）
- WTI 原油连续：102.CL00Y（对应 CL=F，1990 起）
- 标普500：100.SPX（对应 FRED SP500，1990 起）

口径：T 日收盘算信号，次日开盘成交（lag=1），不计交易成本（纯信号比较），
初始空仓；10 年滚动分位按过去 3650 个自然日的日频比值计算。
"""

from concurrent.futures import ProcessPoolExecutor
import os
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.etf.benchmarks import build_benchmarks  # noqa: E402
from backtest.common.market_data import load_series  # noqa: E402
from backtest.etf.engine import run_backtest  # noqa: E402
from backtest.common.metrics import compute_metrics, period_metrics, sub_period_nav  # noqa: E402

OUT_DIR = ROOT / "experiments" / "output" / "gold_ratios"
END = "2026-12-23"
SPLIT = pd.Timestamp("2017-01-01")
ROLL_DAYS = 3650
ROLL_MIN_PERIODS = 2000
BASE_CFG = {
    "initial_position": "cash",
    "initial_capital": 20000.0,
    "fees": {"commission_rate": 0.0, "min_commission": 0.0},
    "execution": {"price": "open", "lag": 1},
}

GOLD = "101.GC00Y"
SILVER = "101.SI00Y"
GOLD_SPOT = "122.XAU"
SILVER_SPOT = "122.XAG"
OIL = "102.CL00Y"
SPX = "100.SPX"

DATASETS = {
    "gsr_spot": {
        "title": "黄金/白银（现货代理）",
        "num": GOLD_SPOT,
        "den": SILVER_SPOT,
        "low_code": GOLD_SPOT,
        "high_code": SILVER_SPOT,
        "low_label": "黄金",
        "high_label": "白银",
        "eval_start": "2002-06-03",
    },
    "gsr_futures": {
        "title": "黄金/白银（GC/SI 期货）",
        "num": GOLD,
        "den": SILVER,
        "low_code": GOLD,
        "high_code": SILVER,
        "low_label": "黄金",
        "high_label": "白银",
        "eval_start": "2012-01-03",
    },
    "gold_oil": {
        "title": "黄金/原油（GC/CL 期货）",
        "num": GOLD,
        "den": OIL,
        "low_code": GOLD,
        "high_code": OIL,
        "low_label": "黄金",
        "high_label": "原油",
        "eval_start": "2002-06-03",
    },
    "spx_gold": {
        "title": "标普500/黄金（SPX/GC）",
        "num": SPX,
        "den": GOLD,
        "low_code": SPX,
        "high_code": GOLD,
        "low_label": "标普500",
        "high_label": "黄金",
        "eval_start": "2002-06-03",
    },
}


def build_panel(key):
    spec = DATASETS[key]
    codes = sorted({spec["num"], spec["den"], spec["low_code"], spec["high_code"]})
    frames = {c: load_series(c, adjust="none") for c in codes}
    parts = {
        "num_close": frames[spec["num"]]["close"],
        "den_close": frames[spec["den"]]["close"],
        "low_open": frames[spec["low_code"]]["open"],
        "low_close": frames[spec["low_code"]]["close"],
        "high_open": frames[spec["high_code"]]["open"],
        "high_close": frames[spec["high_code"]]["close"],
    }
    panel = pd.concat(parts, axis=1, join="inner").dropna()
    panel = panel.loc[:END]
    panel.index.name = "date"
    x = (panel["num_close"] / panel["den_close"]).rename("x")
    return panel, x


def _rolling_quantile_task(args):
    x, q = args
    return q, x.rolling(f"{ROLL_DAYS}D", min_periods=ROLL_MIN_PERIODS).quantile(q)


def rolling_quantile_series(x, quantiles, workers=4):
    tasks = [(x, q) for q in quantiles]
    with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as ex:
        results = list(ex.map(_rolling_quantile_task, tasks))
    return dict(results)


def _row_from_result(res, split):
    m = compute_metrics(res.nav, res.trades, res.positions)
    row = {f"full_{k}": v for k, v in m.items()}
    if split is not None:
        is_m = period_metrics(res, start=None, end=split - pd.Timedelta(days=1))
        oos_m = period_metrics(res, start=split, end=None)
        row.update({f"is_{k}": v for k, v in is_m.items()})
        row.update({f"oos_{k}": v for k, v in oos_m.items()})
    return row


def eval_combo(panel_eval, x_eval, low, high, split):
    res = run_backtest(panel_eval, x_eval, low, high, BASE_CFG)
    row = _row_from_result(res, split)
    if isinstance(low, pd.Series) or isinstance(high, pd.Series):
        low_arr = low if isinstance(low, pd.Series) else pd.Series(low, index=panel_eval.index)
        high_arr = high if isinstance(high, pd.Series) else pd.Series(high, index=panel_eval.index)
        row["low_mean"] = float(low_arr.mean())
        row["high_mean"] = float(high_arr.mean())
        row["low_last"] = float(low_arr.iloc[-1])
        row["high_last"] = float(high_arr.iloc[-1])
    return row


def scan_fixed(key, low_grid, high_grid, panel_eval, x_eval, split):
    rows = []
    for low in low_grid:
        for high in high_grid:
            if low >= high:
                continue
            row = {"strategy": key, "mode": "fixed", "low": low, "high": high}
            row.update(eval_combo(panel_eval, x_eval, low, high, split))
            rows.append(row)
    return pd.DataFrame(rows)


def benchmark_rows(key, panel_eval, split):
    benches = build_benchmarks(panel_eval, "open")
    spec = DATASETS[key]
    names = {
        "buy_low": f"买入持有 {spec['low_label']}",
        "buy_high": f"买入持有 {spec['high_label']}",
        "half_half": "50/50 日再平衡",
    }
    rows = []
    for bkey, nav in benches.items():
        m = compute_metrics(nav)
        row = {"strategy": key, "benchmark": bkey, "name": names[bkey]}
        row.update({f"full_{k}": v for k, v in m.items()})
        if split is not None:
            is_m = compute_metrics(sub_period_nav(nav, None, split - pd.Timedelta(days=1)))
            oos_m = compute_metrics(sub_period_nav(nav, split, None))
            row.update({f"is_{k}": v for k, v in is_m.items()})
            row.update({f"oos_{k}": v for k, v in oos_m.items()})
        rows.append(row)
    return pd.DataFrame(rows)


def add_rank_flags(df):
    df = df.copy()
    df["is_valid"] = (df["is_trades"] >= 2) & (df["oos_trades"] >= 1)
    return df


def fmt_scan(df, cols):
    show = df[cols].copy()
    for c in cols:
        if c in ("low", "high", "q_low", "q_high", "low_mean", "high_mean", "low_last", "high_last"):
            show[c] = show[c].map(lambda v: f"{v:.3f}" if abs(v) < 10 else f"{v:.1f}")
        elif "cagr" in c or "max_drawdown" in c or "total_return" in c or "volatility" in c or "time_in_market" in c:
            show[c] = show[c].map(lambda v: f"{v:.1%}")
        elif "sharpe" in c or "calmar" in c or "turnover" in c:
            show[c] = show[c].map(lambda v: f"{v:.2f}")
        elif c.endswith("trades"):
            show[c] = show[c].map(lambda v: f"{v:.0f}")
    return show.to_string(index=False)


def print_scan_candidates(name, df, split):
    print(f"\n========== {name} 扫描结果（{len(df)} 组） ==========")
    cols_full = ["low", "high", "full_sharpe", "full_cagr", "full_max_drawdown", "full_trades"]
    cols_is = ["low", "high", "is_sharpe", "is_cagr", "is_max_drawdown", "is_trades",
               "oos_sharpe", "oos_cagr", "oos_max_drawdown", "oos_trades"]
    if "q_low" in df.columns:
        cols_full = ["q_low", "q_high"] + cols_full[2:]
        cols_is = ["q_low", "q_high"] + cols_is[2:]
    df = add_rank_flags(df) if split is not None else df
    print("\n-- Top 10 全样本 Sharpe --")
    print(fmt_scan(df.sort_values("full_sharpe", ascending=False).head(10), cols_full))
    if split is not None:
        valid = df[df["is_valid"]] if df["is_valid"].any() else df
        print(f"\n-- Top 10 样本内 Sharpe（IS 换仓≥2，OOS 换仓≥1；有效 {len(valid)} 组） --")
        print(fmt_scan(valid.sort_values(["is_sharpe", "is_cagr"], ascending=False).head(10), cols_is))
        print("\n-- Top 10 样本外 Sharpe（仅参考，不用于选参） --")
        print(fmt_scan(df.sort_values("oos_sharpe", ascending=False).head(10), cols_is))


def build_key_results(baselines, scans):
    rows = []
    for _, row in baselines.iterrows():
        record = row.to_dict()
        record["selection"] = "user_candidate"
        rows.append(record)
    for (_, _), df in scans.items():
        if len(df) == 0:
            continue
        best_full = df.sort_values("full_sharpe", ascending=False).iloc[0].to_dict()
        best_full["selection"] = "best_full"
        rows.append(best_full)
        valid = df[(df["is_trades"] >= 2) & (df["oos_trades"] >= 1)]
        if len(valid):
            best_is = valid.sort_values(["is_sharpe", "is_cagr"], ascending=False).iloc[0].to_dict()
            best_is["selection"] = "best_is"
            rows.append(best_is)
    out = pd.DataFrame(rows)
    out["title"] = out["strategy"].map(lambda k: DATASETS[k]["title"])
    out["eval_start"] = out["strategy"].map(lambda k: DATASETS[k]["eval_start"])
    out["eval_end"] = END
    out["split"] = SPLIT.strftime("%Y-%m-%d")
    leading = ["strategy", "title", "mode", "selection", "eval_start", "eval_end", "split"]
    middle = ["low", "high", "q_low", "q_high"]
    rest = [c for c in out.columns if c not in leading + middle]
    return out[leading + middle + rest]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(8, os.cpu_count() or 4))
    print(f"CPU workers: {workers}")

    scans = {}
    all_baselines = []
    all_benchmarks = []

    gsr_low = sorted(set(list(range(35, 81, 5)) + list(range(50, 76))))
    gsr_high = sorted(set(list(range(70, 131, 5)) + list(range(85, 106))))
    fixed_grids = {
        "gsr_spot": (gsr_low, gsr_high),
        "gsr_futures": (gsr_low, gsr_high),
        "gold_oil": (
            list(range(10, 26)),
            list(range(24, 56)),
        ),
        "spx_gold": (
            [round(0.3 + 0.1 * i, 1) for i in range(23)],
            [round(1.0 + 0.2 * i, 1) for i in range(22)],
        ),
    }
    q_low_grid = [round(0.05 * i, 2) for i in range(1, 10)]
    q_high_grid = [round(0.05 * i, 2) for i in range(11, 20)]

    baseline_specs = {
        "gsr_spot": {
            "fixed": [(60, 90), (60, 95), (65, 90), (65, 95)],
            "dynamic": [(0.2, 0.8)],
        },
        "gsr_futures": {
            "fixed": [(60, 90), (60, 95), (65, 90), (65, 95)],
            "dynamic": [(0.2, 0.8)],
        },
        "gold_oil": {
            "fixed": [(15, 30), (15, 35), (18, 30), (18, 35)],
            "dynamic": [(0.2, 0.8)],
        },
        "spx_gold": {
            "fixed": [],
            "dynamic": [(0.2, 0.8), (0.1, 0.8), (0.2, 0.9), (0.1, 0.9)],
        },
    }

    for key in ("gsr_spot", "gold_oil", "spx_gold", "gsr_futures"):
        spec = DATASETS[key]
        panel_full, x_full = build_panel(key)
        panel = panel_full.loc[spec["eval_start"]:]
        x = x_full.loc[panel.index]
        split = SPLIT if key != "gsr_futures" else pd.Timestamp("2017-01-01")
        print(f"\n[{key}] {spec['title']} | 数据 {panel_full.index.min().date()}~{panel_full.index.max().date()}"
              f" | 评估 {panel.index.min().date()}~{panel.index.max().date()} ({len(panel)} 天)")

        all_benchmarks.append(benchmark_rows(key, panel, split))

        # fixed scan
        low_grid, high_grid = fixed_grids[key]
        fdf = scan_fixed(key, low_grid, high_grid, panel, x, split)
        scans[(key, "fixed")] = fdf
        print_scan_candidates(f"{key} / fixed", fdf, split)

        # dynamic scan only where 10y lookback is valid before eval start
        if key != "gsr_futures":
            qdict = rolling_quantile_series(x_full, sorted(set(q_low_grid) | set(q_high_grid)), workers=workers)
            rows = []
            for ql in q_low_grid:
                low = qdict[ql].reindex(panel.index)
                for qh in q_high_grid:
                    if ql >= qh:
                        continue
                    high = qdict[qh].reindex(panel.index)
                    row = {"strategy": key, "mode": "dynamic", "q_low": ql, "q_high": qh}
                    row.update(eval_combo(panel, x, low, high, split))
                    rows.append(row)
            ddf = pd.DataFrame(rows)
            scans[(key, "dynamic")] = ddf
            print_scan_candidates(f"{key} / dynamic", ddf, split)
        else:
            qdict = None

        # baselines
        for low, high in baseline_specs[key]["fixed"]:
            row = {"strategy": key, "mode": "fixed", "low": low, "high": high}
            row.update(eval_combo(panel, x, low, high, split))
            all_baselines.append(row)
        if qdict is not None:
            for ql, qh in baseline_specs[key]["dynamic"]:
                low = qdict[ql].reindex(panel.index)
                high = qdict[qh].reindex(panel.index)
                row = {"strategy": key, "mode": "dynamic", "q_low": ql, "q_high": qh}
                row.update(eval_combo(panel, x, low, high, split))
                all_baselines.append(row)

    # save scans
    for (key, mode), df in scans.items():
        df.to_csv(OUT_DIR / f"scan_{key}_{mode}.csv", index=False)
    baselines = pd.DataFrame(all_baselines)
    baselines.to_csv(OUT_DIR / "baselines.csv", index=False)
    benchmarks = pd.concat(all_benchmarks, ignore_index=True)
    benchmarks.to_csv(OUT_DIR / "benchmarks.csv", index=False)
    key_results = build_key_results(baselines, scans)
    key_results.to_csv(OUT_DIR / "key_results.csv", index=False)

    # print benchmarks + baselines overview
    print("\n\n================ 基准表现 ================")
    for key in ("gsr_spot", "gold_oil", "spx_gold", "gsr_futures"):
        b = benchmarks[benchmarks["strategy"] == key]
        print(f"\n[{key}] {DATASETS[key]['title']}")
        show = b[["name", "full_cagr", "full_sharpe", "full_max_drawdown",
                  "is_cagr", "is_sharpe", "oos_cagr", "oos_sharpe", "oos_max_drawdown"]].copy()
        for c in show.columns:
            if c != "name":
                show[c] = show[c].map(lambda v: f"{v:.1%}" if "cagr" in c or "drawdown" in c else f"{v:.2f}")
        print(show.to_string(index=False))

    print("\n\n================ 基线阈值表现 ================")
    show_cols = ["strategy", "mode", "low", "high", "q_low", "q_high",
                 "full_sharpe", "full_cagr", "full_max_drawdown", "full_trades",
                 "is_sharpe", "is_cagr", "is_max_drawdown", "is_trades",
                 "oos_sharpe", "oos_cagr", "oos_max_drawdown", "oos_trades"]
    print(fmt_scan(baselines, show_cols))
    print(f"\n输出目录：{OUT_DIR}")


if __name__ == "__main__":
    main()
