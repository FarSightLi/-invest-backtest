"""固定 x=创业板指/红利低波，比较不同 ETF 组合（含科创板等）。

所有组合统一使用 2020-11-16 ~ 2026-12-22 的共同样本，保证可比：
- 2023-01-01 前为样本内（IS），用于按分位数网格选阈值；
- 2023-01-01 后为样本外（OOS）；
- 同时给出固定阈值（该 x 在 IS 的 5%/95% 分位）下的结果，隔离 ETF 选择差异。
"""

from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.etf.benchmarks import build_benchmarks  # noqa: E402
from backtest.common.market_data import load_panel  # noqa: E402
from backtest.etf.engine import run_backtest  # noqa: E402
from backtest.common.metrics import compute_metrics, period_metrics  # noqa: E402
from backtest.etf.signals import compute_x  # noqa: E402


SPLIT = pd.Timestamp("2023-01-01")
START = "2020-11-16"
END = "2026-12-22"
LOW_QUANTILES = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]
HIGH_QUANTILES = [0.70, 0.75, 0.80, 0.85, 0.90, 0.95]
MIN_IS_TRADES = 2

LOW_ETFS = {
    "159915": "创业板ETF",
    "1.588000": "科创50ETF",
    "1.510300": "沪深300ETF",
    "1.510500": "中证500ETF",
    "1.512100": "中证1000ETF",
}
HIGH_ETFS = {
    "512890": "红利低波ETF",
    "1.515080": "中证红利ETF",
    "1.510880": "上证红利ETF",
}


def _cfg(low_asset, high_asset):
    return {
        "name": "etf_swap",
        "x": {"kind": "ratio", "numerator": "399006", "denominator": "H30269"},
        "assets": {"low": low_asset, "high": high_asset},
        "thresholds": {"low": 0.0, "high": 1.0},
        "initial_position": "cash",
        "initial_capital": 20000.0,
        "fees": {"commission_rate": 0.0002354, "min_commission": 5.0},
        "execution": {"price": "open", "lag": 1},
        "data": {"start": START, "end": END},
    }


def _metrics(res, start=None, end=None):
    m = period_metrics(res, start, end)
    return {
        "sharpe": m["sharpe"],
        "cagr": m["cagr"],
        "max_drawdown": m["max_drawdown"],
        "trades": m["trades"],
        "turnover": m["turnover"],
    }


def main():
    out_dir = ROOT / "experiments" / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for low_code, low_name in LOW_ETFS.items():
        for high_code, high_name in HIGH_ETFS.items():
            cfg = _cfg(low_code, high_code)
            panel, info = load_panel(cfg)
            x = compute_x(panel, cfg["x"])
            is_x = x.loc[x.index < SPLIT]
            low_map = {q: round(float(is_x.quantile(q)), 4) for q in LOW_QUANTILES}
            high_map = {q: round(float(is_x.quantile(q)), 4) for q in HIGH_QUANTILES}
            fixed_low = low_map[0.05]
            fixed_high = high_map[0.95]

            combo_rows = []
            for low_q in LOW_QUANTILES:
                for high_q in HIGH_QUANTILES:
                    low = low_map[low_q]
                    high = high_map[high_q]
                    if low >= high:
                        continue
                    res = run_backtest(panel, x, low, high, cfg)
                    is_m = _metrics(res, None, SPLIT - pd.Timedelta(days=1))
                    oos_m = _metrics(res, SPLIT, None)
                    full_m = compute_metrics(res.nav, res.trades, res.positions)
                    combo_rows.append(
                        {
                            "low_q": low_q,
                            "high_q": high_q,
                            "low": low,
                            "high": high,
                            "is_sharpe": is_m["sharpe"],
                            "is_cagr": is_m["cagr"],
                            "is_max_drawdown": is_m["max_drawdown"],
                            "is_trades": is_m["trades"],
                            "oos_sharpe": oos_m["sharpe"],
                            "oos_cagr": oos_m["cagr"],
                            "oos_max_drawdown": oos_m["max_drawdown"],
                            "oos_trades": oos_m["trades"],
                            "full_sharpe": full_m["sharpe"],
                            "full_cagr": full_m["cagr"],
                            "full_max_drawdown": full_m["max_drawdown"],
                            "full_trades": full_m["trades"],
                        }
                    )
            cdf = pd.DataFrame(combo_rows)
            cand = cdf[cdf["is_trades"] >= MIN_IS_TRADES]
            if cand.empty:
                cand = cdf
            best = cand.sort_values(["is_sharpe", "is_cagr"], ascending=[False, False]).iloc[0]

            fixed_res = run_backtest(panel, x, fixed_low, fixed_high, cfg)
            fixed_is = _metrics(fixed_res, None, SPLIT - pd.Timedelta(days=1))
            fixed_oos = _metrics(fixed_res, SPLIT, None)

            rows.append(
                {
                    "low_etf": low_code,
                    "low_name": low_name,
                    "high_etf": high_code,
                    "high_name": high_name,
                    "sample_start": info["start"],
                    "sample_end": info["end"],
                    "sample_rows": info["rows"],
                    "best_low_q": best["low_q"],
                    "best_high_q": best["high_q"],
                    "best_low": best["low"],
                    "best_high": best["high"],
                    "best_is_sharpe": best["is_sharpe"],
                    "best_is_cagr": best["is_cagr"],
                    "best_is_max_drawdown": best["is_max_drawdown"],
                    "best_is_trades": best["is_trades"],
                    "best_oos_sharpe": best["oos_sharpe"],
                    "best_oos_cagr": best["oos_cagr"],
                    "best_oos_max_drawdown": best["oos_max_drawdown"],
                    "best_oos_trades": best["oos_trades"],
                    "best_full_sharpe": best["full_sharpe"],
                    "best_full_cagr": best["full_cagr"],
                    "best_full_max_drawdown": best["full_max_drawdown"],
                    "best_full_trades": best["full_trades"],
                    "fixed_low": fixed_low,
                    "fixed_high": fixed_high,
                    "fixed_is_sharpe": fixed_is["sharpe"],
                    "fixed_is_cagr": fixed_is["cagr"],
                    "fixed_is_trades": fixed_is["trades"],
                    "fixed_oos_sharpe": fixed_oos["sharpe"],
                    "fixed_oos_cagr": fixed_oos["cagr"],
                    "fixed_oos_max_drawdown": fixed_oos["max_drawdown"],
                    "fixed_oos_trades": fixed_oos["trades"],
                }
            )
            print(
                f"{low_name}({low_code}) / {high_name}({high_code}): "
                f"IS-best q({best['low_q']:.2f},{best['high_q']:.2f}) "
                f"IS {best['is_sharpe']:.2f}/{best['is_cagr']:.1%} -> "
                f"OOS {best['oos_sharpe']:.2f}/{best['oos_cagr']:.1%} | "
                f"fixed q05/q95 OOS {fixed_oos['sharpe']:.2f}/{fixed_oos['cagr']:.1%}"
            )

    out = pd.DataFrame(rows)
    path = out_dir / "etf_swap.csv"
    out.to_csv(path, index=False)
    print(f"\n已保存：{path}")
    print(f"共同样本：{rows[0]['sample_start']} ~ {rows[0]['sample_end']}（{rows[0]['sample_rows']} 天）")
    print(f"固定阈值：low={out['fixed_low'].iloc[0]:.4f}, high={out['fixed_high'].iloc[0]:.4f}")

    print("\n按样本内选优后的样本外 Sharpe 排序：")
    cols = [
        "low_name", "high_name", "best_low_q", "best_high_q",
        "best_is_sharpe", "best_is_cagr", "best_oos_sharpe", "best_oos_cagr",
        "best_oos_max_drawdown", "best_oos_trades",
        "fixed_oos_sharpe", "fixed_oos_cagr", "fixed_oos_max_drawdown", "fixed_oos_trades",
    ]
    display = out.sort_values("best_oos_sharpe", ascending=False)[cols].copy()
    for col in cols:
        if "cagr" in col or "drawdown" in col:
            display[col] = display[col].map(lambda v: f"{v:.1%}")
        elif "sharpe" in col:
            display[col] = display[col].map(lambda v: f"{v:.2f}")
        elif "trades" in col:
            display[col] = display[col].map(lambda v: f"{v:.0f}")
        elif col.endswith("_q"):
            display[col] = display[col].map(lambda v: f"{v:.2f}")
    print(display.to_string(index=False))


if __name__ == "__main__":
    main()
