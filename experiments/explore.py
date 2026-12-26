"""探索不同指数比值 x 与对应 ETF 的轮动策略。

固定口径：2023-01-01 之前为样本内（IS），之后为样本外（OOS）；阈值网格按样本内
x 分位数生成，避免用未来分布定阈值；统一次日开盘、起始资金 2 万、佣金万分之 2.354
（单笔最低 5 元）、初始空仓。
"""

from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.etf.benchmarks import build_benchmarks  # noqa: E402
from backtest.common.market_data import load_panel  # noqa: E402
from backtest.etf.engine import run_backtest  # noqa: E402
from backtest.common.metrics import compute_metrics, period_metrics, sub_period_nav  # noqa: E402
from backtest.etf.signals import compute_x  # noqa: E402


SPLIT = pd.Timestamp("2023-01-01")
END = "2026-12-22"
LOW_QUANTILES = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]
HIGH_QUANTILES = [0.70, 0.75, 0.80, 0.85, 0.90, 0.95]
MIN_IS_TRADES = 2

PAIRS = [
    ("baseline_cyb_hldb", "创业板/红利低波", "399006", "H30269", "159915", "512890"),
    ("cyb_hs300", "创业板/沪深300", "399006", "1.000300", "159915", "1.510300"),
    ("cyb_zzdiv", "创业板/中证红利", "399006", "1.000922", "159915", "1.515080"),
    ("cyb_szzl", "创业板/上证红利", "399006", "1.000015", "159915", "1.510880"),
    ("star_hldb", "科创50/红利低波", "1.000688", "H30269", "1.588000", "512890"),
    ("star_hs300", "科创50/沪深300", "1.000688", "1.000300", "1.588000", "1.510300"),
    ("star_zzdiv", "科创50/中证红利", "1.000688", "1.000922", "1.588000", "1.515080"),
    ("star_zz500", "科创50/中证500", "1.000688", "1.000905", "1.588000", "1.510500"),
    ("star_cyb", "科创50/创业板", "1.000688", "399006", "1.588000", "159915"),
    ("zz500_hs300", "中证500/沪深300", "1.000905", "1.000300", "1.510500", "1.510300"),
    ("zz500_hldb", "中证500/红利低波", "1.000905", "H30269", "1.510500", "512890"),
    ("zz500_zzdiv", "中证500/中证红利", "1.000905", "1.000922", "1.510500", "1.515080"),
    ("zz1000_hs300", "中证1000/沪深300", "1.000852", "1.000300", "1.512100", "1.510300"),
    ("zz1000_zzdiv", "中证1000/中证红利", "1.000852", "1.000922", "1.512100", "1.515080"),
    ("cyb_zz500", "创业板/中证500", "399006", "1.000905", "159915", "1.510500"),
    ("hs300_hldb", "沪深300/红利低波", "1.000300", "H30269", "1.510300", "512890"),
]


def _base_cfg(pair):
    key, _, num, den, low_asset, high_asset = pair
    return {
        "name": key,
        "x": {"kind": "ratio", "numerator": num, "denominator": den},
        "assets": {"low": low_asset, "high": high_asset},
        "thresholds": {"low": 0.0, "high": 1.0},
        "initial_position": "cash",
        "initial_capital": 20000.0,
        "fees": {"commission_rate": 0.0002354, "min_commission": 5.0},
        "execution": {"price": "open", "lag": 1},
        "data": {"start": None, "end": END},
    }


def explore():
    out_dir = ROOT / "experiments" / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    all_rows = []
    pair_rows = []

    for pair in PAIRS:
        key, label, num, den, low_asset, high_asset = pair
        cfg = _base_cfg(pair)
        print(f"[{key}] {label}: {num}/{den} | low={low_asset} high={high_asset}")
        panel, info = load_panel(cfg)
        x = compute_x(panel, cfg["x"])
        is_x = x.loc[x.index < SPLIT]
        if len(is_x) < 60:
            print(f"  跳过：样本内仅 {len(is_x)} 天")
            continue

        low_values = sorted({round(float(is_x.quantile(q)), 4) for q in LOW_QUANTILES})
        high_values = sorted({round(float(is_x.quantile(q)), 4) for q in HIGH_QUANTILES})
        low_value_map = {q: round(float(is_x.quantile(q)), 4) for q in LOW_QUANTILES}
        high_value_map = {q: round(float(is_x.quantile(q)), 4) for q in HIGH_QUANTILES}

        benchmarks = build_benchmarks(panel, "open")
        bench_oos = {}
        for bname, bnav in benchmarks.items():
            bm = compute_metrics(sub_period_nav(bnav, SPLIT, None))
            bench_oos[f"bench_{bname}_sharpe"] = bm["sharpe"]
            bench_oos[f"bench_{bname}_cagr"] = bm["cagr"]
            bench_oos[f"bench_{bname}_max_drawdown"] = bm["max_drawdown"]

        rows = []
        for low_q in LOW_QUANTILES:
            low = low_value_map[low_q]
            for high_q in HIGH_QUANTILES:
                high = high_value_map[high_q]
                if low >= high:
                    continue
                res = run_backtest(panel, x, low, high, cfg)
                full_m = compute_metrics(res.nav, res.trades, res.positions)
                is_m = period_metrics(res, None, SPLIT - pd.Timedelta(days=1))
                oos_m = period_metrics(res, SPLIT, None)
                row = {
                    "pair": key,
                    "label": label,
                    "low_q": low_q,
                    "high_q": high_q,
                    "low": low,
                    "high": high,
                    "sample_start": info["start"],
                    "sample_end": info["end"],
                    "sample_rows": info["rows"],
                    **{f"full_{k}": v for k, v in full_m.items()},
                    **{f"is_{k}": v for k, v in is_m.items()},
                    **{f"oos_{k}": v for k, v in oos_m.items()},
                    **bench_oos,
                }
                rows.append(row)
        all_rows.extend(rows)
        pdf = pd.DataFrame(rows)

        # 样本内选优：要求样本内至少换仓 MIN_IS_TRADES 次
        candidates = pdf[pdf["is_trades"] >= MIN_IS_TRADES]
        if candidates.empty:
            candidates = pdf
        best = candidates.sort_values(
            ["is_sharpe", "is_cagr"], ascending=[False, False]
        ).iloc[0]
        top5 = candidates.sort_values("is_sharpe", ascending=False).head(5)

        pair_rows.append(
            {
                "pair": key,
                "label": label,
                "sample_start": info["start"],
                "sample_end": info["end"],
                "sample_rows": info["rows"],
                "low_q": best["low_q"],
                "high_q": best["high_q"],
                "low": best["low"],
                "high": best["high"],
                "is_sharpe": best["is_sharpe"],
                "is_cagr": best["is_cagr"],
                "is_max_drawdown": best["is_max_drawdown"],
                "is_trades": best["is_trades"],
                "oos_sharpe": best["oos_sharpe"],
                "oos_cagr": best["oos_cagr"],
                "oos_max_drawdown": best["oos_max_drawdown"],
                "oos_trades": best["oos_trades"],
                "full_sharpe": best["full_sharpe"],
                "full_cagr": best["full_cagr"],
                "full_max_drawdown": best["full_max_drawdown"],
                "full_trades": best["full_trades"],
                "top5_oos_sharpe_median": float(top5["oos_sharpe"].median()),
                "top5_oos_sharpe_min": float(top5["oos_sharpe"].min()),
                "top5_oos_cagr_median": float(top5["oos_cagr"].median()),
                "edge_param": bool(
                    best["low_q"] == min(LOW_QUANTILES)
                    or best["high_q"] == max(HIGH_QUANTILES)
                ),
                **bench_oos,
            }
        )
        print(
            f"  样本 {info['start']}~{info['end']} ({info['rows']} 天) | "
            f"IS最优 q({best['low_q']:.2f},{best['high_q']:.2f}) "
            f"阈值({best['low']:.4f},{best['high']:.4f}) "
            f"IS Sharpe={best['is_sharpe']:.2f} CAGR={best['is_cagr']:.1%} trades={best['is_trades']:.0f} | "
            f"OOS Sharpe={best['oos_sharpe']:.2f} CAGR={best['oos_cagr']:.1%} trades={best['oos_trades']:.0f}"
        )

    scan_path = out_dir / "scan_all.csv"
    summary_path = out_dir / "pair_summary.csv"
    pd.DataFrame(all_rows).to_csv(scan_path, index=False)
    summary = pd.DataFrame(pair_rows).sort_values("is_sharpe", ascending=False)
    summary.to_csv(summary_path, index=False)

    print(f"\n全部组合：{scan_path} ({len(all_rows)} 行)")
    print(f"每对汇总：{summary_path}")
    print("\n按样本内 Sharpe 排序（样本内选优参数在样本外的表现）：")
    show_cols = [
        "pair", "label", "sample_start", "low_q", "high_q", "low", "high",
        "is_sharpe", "is_cagr", "is_max_drawdown", "is_trades",
        "oos_sharpe", "oos_cagr", "oos_max_drawdown", "oos_trades",
        "top5_oos_sharpe_median", "edge_param", "bench_half_half_sharpe",
    ]
    display = summary[show_cols].copy()
    for col in show_cols:
        if "cagr" in col or "drawdown" in col:
            display[col] = display[col].map(lambda v: f"{v:.1%}")
        elif "sharpe" in col:
            display[col] = display[col].map(lambda v: f"{v:.2f}")
        elif col.endswith("trades"):
            display[col] = display[col].map(lambda v: f"{v:.0f}")
        elif col in ("low", "high"):
            display[col] = display[col].map(lambda v: f"{v:.4f}")
        elif col.endswith("_q"):
            display[col] = display[col].map(lambda v: f"{v:.2f}")
    print(display.to_string(index=False))


if __name__ == "__main__":
    explore()
