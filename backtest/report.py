"""单策略运行：指标汇总、净值/交易明细、QuantStats HTML 报告。"""

import os
from pathlib import Path
import warnings

import matplotlib

matplotlib.use("Agg")

import numpy as np
import pandas as pd
import quantstats as qs

from .benchmarks import build_benchmarks
from .data import ROOT, load_panel
from .engine import run_backtest
from .metrics import compute_metrics
from .signals import compute_x


DISPLAY_COLUMNS = [
    ("total_return", "累计收益", "pct"),
    ("cagr", "年化收益", "pct"),
    ("max_drawdown", "最大回撤", "pct"),
    ("annual_volatility", "年化波动", "pct"),
    ("sharpe", "夏普", "num"),
    ("calmar", "Calmar", "num"),
    ("trades", "换仓次数", "int"),
    ("turnover", "累计换手", "num1"),
    ("time_in_market", "持仓时间", "pct"),
]


def _fmt(value, kind):
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "—"
    if kind == "pct":
        return f"{value:.2%}"
    if kind == "int":
        return f"{int(round(value))}"
    if kind == "num":
        return f"{value:.2f}"
    if kind == "num1":
        return f"{value:.1f}"
    return str(value)


def format_markdown_table(rows):
    """rows: [(label, metrics_dict), ...] -> markdown 表格字符串。"""
    header = "| 组合 | " + " | ".join(name for _, name, _ in DISPLAY_COLUMNS) + " |"
    sep = "|---|" + "|".join("---:" for _ in DISPLAY_COLUMNS) + "|"
    lines = [header, sep]
    for label, metrics in rows:
        cells = [_fmt(metrics.get(key), kind) for key, _, kind in DISPLAY_COLUMNS]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _initial_label(initial, assets):
    if initial == "cash":
        return "空仓"
    if initial == "low":
        return f"低侧ETF {assets['low']}"
    return f"高侧ETF {assets['high']}"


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


def run_command(config_path, refresh=False, no_html=False, output_dir=None):
    from .config import load_config

    cfg = load_config(config_path)
    panel, x, result, benchmarks, info = execute_config(cfg, refresh=refresh)
    name = cfg["name"]
    assets = cfg["assets"]
    initial = cfg["initial_position"]
    outdir = Path(output_dir) if output_dir else ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)

    # 初始仓位敏感性
    initial_rows = []
    for ip in ("cash", "low", "high"):
        res_ip = run_backtest(
            panel,
            x,
            float(cfg["thresholds"]["low"]),
            float(cfg["thresholds"]["high"]),
            cfg,
            initial_position=ip,
        )
        metrics_ip = compute_metrics(res_ip.nav, res_ip.trades, res_ip.positions)
        initial_rows.append((f"初始仓位={_initial_label(ip, assets)}", metrics_ip))
    initial_df = pd.DataFrame(
        {label: metrics for label, metrics in initial_rows}
    ).T
    initial_df.index.name = "initial_position"
    initial_df.to_csv(outdir / "initial_sensitivity.csv")

    # 主汇总：策略 + 基准
    strategy_metrics = compute_metrics(result.nav, result.trades, result.positions)
    summary_rows = [
        (f"策略(初始={_initial_label(initial, assets)})", strategy_metrics),
        (f"买入持有 {assets['low']}", compute_metrics(benchmarks["buy_low"])),
        (f"买入持有 {assets['high']}", compute_metrics(benchmarks["buy_high"])),
        ("50/50 日再平衡(无成本)", compute_metrics(benchmarks["half_half"])),
    ]
    summary_df = pd.DataFrame(
        {label: metrics for label, metrics in summary_rows}
    ).T
    summary_df.index.name = "portfolio"
    summary_df.to_csv(outdir / "summary.csv")

    # 净值与交易明细
    nav_df = pd.concat(
        [
            result.nav.rename("strategy"),
            benchmarks["buy_low"].rename("buy_low"),
            benchmarks["buy_high"].rename("buy_high"),
            benchmarks["half_half"].rename("half_half"),
        ],
        axis=1,
    )
    nav_df.index.name = "date"
    nav_df.to_csv(outdir / "nav.csv")
    result.trades.to_csv(outdir / "trades.csv", index=False)

    # QuantStats HTML（策略 vs 50/50 基准）
    html_path = outdir / "report.html"
    if not no_html:
        try:
            aligned = pd.concat(
                [result.returns.rename("strategy"), benchmarks["half_half"].pct_change().rename("benchmark")],
                axis=1,
            ).dropna()
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="set_ticklabels.*", category=UserWarning)
                qs.reports.html(
                    aligned["strategy"],
                    benchmark=aligned["benchmark"],
                    output=str(html_path),
                    title=f"{name} vs half-half",
                )
        except Exception as exc:  # noqa: BLE001 - 报告失败不丢核心回测结果
            if os.environ.get("BACKTEST_DEBUG"):
                raise
            print(f"[warn] QuantStats HTML 生成失败：{exc}")

    # 文本汇总
    series_lines = []
    names = {"num": "信号分子", "den": "信号分母", "low": "低侧ETF", "high": "高侧ETF"}
    for key in ("num", "den", "low", "high"):
        s = info["series"][key]
        series_lines.append(
            f"  {names[key]} {s['code']}({s['adjust']}): {s['start']} ~ {s['end']} ({s['rows']} 行)"
        )
    thresholds = cfg["thresholds"]
    execution = cfg["execution"]
    fees = cfg["fees"]
    initial_capital = cfg["initial_capital"]
    total_fees = float(result.trades["cost_amount"].sum()) if len(result.trades) else 0.0
    header_lines = [
        f"策略：{name}",
        f"数据区间：{info['start']} ~ {info['end']}，共 {info['rows']} 个交易日",
        *series_lines,
        (
            f"规则：x = {cfg['x']['numerator']}/{cfg['x']['denominator']}；"
            f"x<{thresholds['low']} 买 {assets['low']}，x>{thresholds['high']} 买 {assets['high']}，"
            f"中间保持；初始={_initial_label(initial, assets)}；"
            f"成交={execution['price']} lag={execution['lag']}；"
            f"起始资金={initial_capital:g}元；"
            f"佣金={fees['commission_rate'] * 10000:g}bps（单笔最低{fees['min_commission']:g}元）"
        ),
        f"累计手续费：{total_fees:.2f} 元（占初始资金 {total_fees / initial_capital:.2%}）",
        "",
        "## 策略与基准",
        "",
        format_markdown_table(summary_rows),
        "",
        "## 初始仓位敏感性",
        "",
        format_markdown_table(initial_rows),
        "",
    ]
    if not no_html and html_path.exists():
        header_lines.extend([f"报告文件：{html_path}", ""])

    text = "\n".join(header_lines)
    (outdir / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"输出目录：{outdir}")
    return 0
