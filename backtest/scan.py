"""阈值网格扫描：全样本、样本内外拆分、指标热力图。"""

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .config import load_config
from .data import ROOT, load_panel
from .engine import run_backtest
from .metrics import compute_metrics, period_metrics
from .signals import compute_x


def _eval_combo(panel, x, low, high, cfg, split_ts):
    res = run_backtest(panel, x, low, high, cfg)
    full = compute_metrics(res.nav, res.trades, res.positions)
    row = {"low": low, "high": high, **{k: v for k, v in full.items()}}
    if split_ts is not None:
        is_end = split_ts - pd.Timedelta(days=1)
        is_m = period_metrics(res, start=None, end=is_end)
        oos_m = period_metrics(res, start=split_ts, end=None)
        for key, value in is_m.items():
            row[f"is_{key}"] = value
        for key, value in oos_m.items():
            row[f"oos_{key}"] = value
    return row


def _plot_heatmap(df, metric, title, path):
    mat = df.pivot(index="low", columns="high", values=metric)
    mat = mat.sort_index(axis=0).sort_index(axis=1)
    values = mat.to_numpy(dtype=float)
    if np.all(np.isnan(values)):
        return
    vmin = float(np.nanmin(values))
    vmax = float(np.nanmax(values))
    if vmin == vmax:
        vmin, vmax = vmin - 1e-9, vmax + 1e-9

    fig, ax = plt.subplots(figsize=(max(8.0, 0.55 * mat.shape[1] + 2), max(5.0, 0.42 * mat.shape[0] + 1.5)))
    im = ax.imshow(values, aspect="auto", origin="lower", cmap="RdYlGn", vmin=vmin, vmax=vmax)
    ax.set_xticks(range(mat.shape[1]), [f"{c:.2f}" for c in mat.columns], rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(mat.shape[0]), [f"{r:.2f}" for r in mat.index], fontsize=8)
    ax.set_xlabel("high threshold (x > high -> high asset)")
    ax.set_ylabel("low threshold (x < low -> low asset)")
    ax.set_title(title)
    is_pct = "max_drawdown" in metric or "cagr" in metric or "return" in metric
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            v = values[i, j]
            if np.isnan(v):
                continue
            text = f"{v:.1%}" if is_pct else f"{v:.2f}"
            ax.text(j, i, text, ha="center", va="center", fontsize=7,
                    color="black" if (v - vmin) / (vmax - vmin) > 0.35 else "white")
    fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)


def _display_scan_table(df, columns):
    show = df[columns].copy()
    for col in columns:
        if col in ("low", "high"):
            show[col] = show[col].map(lambda v: f"{v:.2f}")
        elif any(
            key in col
            for key in ("cagr", "max_drawdown", "total_return", "volatility", "time_in_market")
        ):
            show[col] = show[col].map(lambda v: f"{v:.2%}")
        elif any(key in col for key in ("sharpe", "calmar", "turnover")):
            show[col] = show[col].map(lambda v: f"{v:.2f}")
        elif col.endswith("trades") or col == "trades":
            show[col] = show[col].map(lambda v: f"{v:.0f}")
    return show.to_string(index=False)


def scan_command(config_path, refresh=False, no_plots=False, output_dir=None):
    cfg = load_config(config_path)
    scan_cfg = cfg.get("scan")
    if not scan_cfg or "low" not in scan_cfg or "high" not in scan_cfg:
        raise ValueError("配置缺少 scan.low / scan.high 网格")
    low_grid = [round(float(v), 6) for v in scan_cfg["low"]]
    high_grid = [round(float(v), 6) for v in scan_cfg["high"]]
    split_raw = scan_cfg.get("oos_split")
    split_ts = pd.Timestamp(split_raw) if split_raw else None

    panel, info = load_panel(cfg, refresh=refresh)
    x = compute_x(panel, cfg["x"])

    rows = []
    for low in low_grid:
        for high in high_grid:
            if low >= high:
                continue
            rows.append(_eval_combo(panel, x, low, high, cfg, split_ts))
    if not rows:
        raise ValueError("阈值网格中没有满足 low < high 的组合")
    df = pd.DataFrame(rows)

    name = cfg["name"]
    outdir = Path(output_dir) if output_dir else ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)
    csv_path = outdir / "scan.csv"
    df.to_csv(csv_path, index=False)

    base_low = float(cfg["thresholds"]["low"])
    base_high = float(cfg["thresholds"]["high"])
    base_mask = np.isclose(df["low"], base_low) & np.isclose(df["high"], base_high)
    if base_mask.any():
        base_row = df.loc[base_mask].iloc[0].to_dict()
    else:
        base_row = _eval_combo(panel, x, base_low, base_high, cfg, split_ts)

    has_split = split_ts is not None
    sort_metric = "is_sharpe" if has_split else "sharpe"
    ranked = df.sort_values(sort_metric, ascending=False).reset_index(drop=True)

    print(f"策略：{name}  数据：{info['start']} ~ {info['end']}（{info['rows']} 个交易日）")
    print(f"阈值网格：low {len(low_grid)} 档 × high {len(high_grid)} 档，有效组合 {len(df)} 组")
    print(f"基线阈值 low={base_low} high={base_high}：")
    base_view = pd.DataFrame([base_row])
    if has_split:
        cols = ["low", "high", "sharpe", "cagr", "max_drawdown", "is_sharpe", "is_cagr",
                "oos_sharpe", "oos_cagr", "oos_max_drawdown", "trades"]
    else:
        cols = ["low", "high", "sharpe", "cagr", "max_drawdown", "calmar", "trades"]
    print(_display_scan_table(base_view, cols))
    if has_split:
        # 基线在扫描表中的排名
        print(
            f"基线排名：全样本夏普 {int((df['sharpe'] > base_row['sharpe']).sum()) + 1}/{len(df)}，"
            f"样本内夏普 {int((df['is_sharpe'] > base_row['is_sharpe']).sum()) + 1}/{len(df)}，"
            f"样本外夏普 {int((df['oos_sharpe'] > base_row['oos_sharpe']).sum()) + 1}/{len(df)}"
        )

    print(f"\n按{'样本内夏普' if has_split else '全样本夏普'}排序 Top 10：")
    if has_split:
        top_cols = ["low", "high", "is_cagr", "is_max_drawdown", "is_sharpe",
                    "oos_cagr", "oos_max_drawdown", "oos_sharpe", "oos_trades"]
    else:
        top_cols = ["low", "high", "cagr", "max_drawdown", "sharpe", "calmar", "trades"]
    print(_display_scan_table(ranked.head(10), top_cols))

    if has_split:
        print(
            "\n注意：按样本内夏普挑出的最优参数，只看样本外表现确认是否延续；"
            "参数平台区比单点最高更可靠，不要按全样本最高直接定阈值。"
        )

    if not no_plots:
        heat_dir = outdir / "heatmaps"
        specs = [
            ("cagr", "CAGR - full sample"),
            ("sharpe", "Sharpe - full sample"),
            ("max_drawdown", "Max drawdown - full sample"),
        ]
        if has_split:
            specs.extend(
                [
                    ("is_sharpe", "Sharpe - in-sample"),
                    ("oos_sharpe", "Sharpe - out-of-sample"),
                    ("oos_cagr", "CAGR - out-of-sample"),
                    ("oos_max_drawdown", "Max drawdown - out-of-sample"),
                ]
            )
        try:
            for metric, title in specs:
                _plot_heatmap(df, metric, title, heat_dir / f"{metric}.png")
            print(f"\n热力图目录：{heat_dir}")
        except Exception as exc:  # noqa: BLE001 - 绘图失败不影响扫描结果
            if os.environ.get("BACKTEST_DEBUG"):
                raise
            print(f"[warn] 热力图生成失败：{exc}")

    print(f"扫描明细：{csv_path}")
    return 0
