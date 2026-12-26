"""场内 ETF 单策略运行：按统一输出契约写原始回测结果（不做文字结论分析）。"""

import os
from pathlib import Path
import warnings

import matplotlib

matplotlib.use("Agg")

import pandas as pd

from ..common.market_data import ROOT, load_panel
from ..common.metrics import compute_metrics
from ..common.output import write_run_output
from .benchmarks import build_benchmarks
from .config import load_config
from .engine import run_backtest
from .signals import compute_x, desired_positions


def execute_config(cfg, refresh=False):
    """加载数据并运行策略，返回 (panel, x, result, benchmarks, data_info)。"""
    panel, info = load_panel(cfg, refresh=refresh)
    x = compute_x(panel, cfg["x"])
    thresholds = cfg["thresholds"]
    result = run_backtest(
        panel, x, float(thresholds["low"]), float(thresholds["high"]), cfg
    )
    benchmarks = build_benchmarks(panel, cfg["execution"]["price"])
    return panel, x, result, benchmarks, info


def _latest_signal(panel, x, result, cfg):
    thresholds = cfg["thresholds"]
    low = float(thresholds["low"])
    high = float(thresholds["high"])
    initial = cfg["initial_position"]
    desired = desired_positions(x, low, high, initial)
    date = panel.index[-1]
    xv = float(x.loc[date])
    if xv < low:
        zone = "low"
    elif xv > high:
        zone = "high"
    else:
        zone = "middle"
    price_mode = cfg["execution"]["price"]
    return {
        "date": date,
        "x": xv,
        "low": low,
        "high": high,
        "zone": zone,
        "current_position": result.positions.iloc[-1],
        "target_next": desired.iloc[-1],
        "next_execution": f"next_trading_day_{price_mode}",
    }


def _initial_sensitivity_rows(panel, x, cfg):
    thresholds = cfg["thresholds"]
    rows = []
    for ip in ("cash", "low", "high"):
        res = run_backtest(
            panel,
            x,
            float(thresholds["low"]),
            float(thresholds["high"]),
            cfg,
            initial_position=ip,
        )
        metrics = compute_metrics(res.nav, res.trades, res.positions)
        rows.append({"initial_position": ip, **metrics})
    return pd.DataFrame(rows)


def _write_quantstats_html(outdir, name, result, benchmarks):
    try:
        import quantstats as qs
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] QuantStats 不可用：{exc}")
        return
    aligned = pd.concat(
        [
            result.returns.rename("strategy"),
            benchmarks["half_half"].pct_change().rename("benchmark"),
        ],
        axis=1,
    ).dropna()
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="set_ticklabels.*", category=UserWarning)
        qs.reports.html(
            aligned["strategy"],
            benchmark=aligned["benchmark"],
            output=str(outdir / "report.html"),
            title=f"{name} vs half-half",
        )


def run_command(config_path, refresh=False, html=False, output_dir=None):
    cfg = load_config(config_path)
    panel, x, result, benchmarks, info = execute_config(cfg, refresh=refresh)
    name = cfg["name"]
    outdir = Path(output_dir) if output_dir else ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)

    strategy_metrics = compute_metrics(result.nav, result.trades, result.positions)
    benchmark_metrics = {
        bname: compute_metrics(bnav) for bname, bnav in benchmarks.items()
    }

    write_run_output(
        outdir,
        result,
        strategy_metrics,
        benchmarks=benchmark_metrics,
        config=cfg,
        coverage=info,
        latest_signal=_latest_signal(panel, x, result, cfg),
        meta={
            "suite": "etf",
            "name": name,
            "start": info["start"],
            "end": info["end"],
            "rows": info["rows"],
        },
        nav_extra=benchmarks,
    )
    _initial_sensitivity_rows(panel, x, cfg).to_csv(
        outdir / "initial_sensitivity.csv", index=False, float_format="%.8f"
    )

    if html:
        try:
            _write_quantstats_html(outdir, name, result, benchmarks)
        except Exception as exc:  # noqa: BLE001 - 报告失败不丢核心回测结果
            if os.environ.get("BACKTEST_DEBUG"):
                raise
            print(f"[warn] QuantStats HTML 生成失败：{exc}")

    print(f"输出目录：{outdir}")
    print(f"策略 {name}：{strategy_metrics}")
    return 0
