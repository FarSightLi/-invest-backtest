"""统一回测输出契约：metrics.json / nav.csv / trades.csv / positions.csv / config.yaml / data_coverage.json / latest_signal.csv。

程序只写机器可读结果，不生成主观结论或中文操作建议；分析交给 AI 或人工。
"""

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .result import normalize_trades


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        value = float(value)
        return None if (math.isnan(value) or math.isinf(value)) else value
    if pd.isna(value):
        return None
    return value


def _write_json(path, payload):
    path.write_text(
        json.dumps(_jsonable(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_run_output(
    out_dir,
    result,
    metrics,
    *,
    benchmarks=None,
    config=None,
    coverage=None,
    latest_signal=None,
    meta=None,
    nav_extra=None,
):
    """写出单次回测的标准文件集合。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # nav / return / drawdown / position（及基准净值）
    nav = result.nav.astype(float).rename("nav")
    nav_df = pd.DataFrame({"nav": nav})
    nav_df["return"] = nav.pct_change()
    nav_df["drawdown"] = nav / nav.cummax() - 1.0
    nav_df["position"] = result.positions.reindex(nav_df.index)
    if nav_extra:
        for name, series in nav_extra.items():
            nav_df[name] = pd.Series(series).astype(float).reindex(nav_df.index)
    nav_df.index.name = "date"
    nav_df.to_csv(out / "nav.csv", float_format="%.8f")

    positions = result.positions.rename("position")
    positions.index.name = "date"
    positions.to_frame().to_csv(out / "positions.csv")

    trades = normalize_trades(result.trades)
    trades.to_csv(out / "trades.csv", index=False, float_format="%.8f")

    _write_json(
        out / "metrics.json",
        {
            "meta": meta or {},
            "metrics": metrics,
            "benchmarks": benchmarks or {},
        },
    )

    if config is not None:
        (out / "config.yaml").write_text(
            yaml.safe_dump(_jsonable(config), allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    if coverage is not None:
        _write_json(out / "data_coverage.json", coverage)

    if latest_signal is not None:
        if isinstance(latest_signal, dict):
            latest_df = pd.DataFrame([latest_signal])
        else:
            latest_df = pd.DataFrame(latest_signal)
        latest_df.to_csv(out / "latest_signal.csv", index=False, float_format="%.8f")

    return out


def flatten_run_row(meta, metrics, benchmarks=None):
    """把一次运行的元信息、指标、基准指标展平成 batch runs.csv 的一行。"""
    row = {}
    for key, value in (meta or {}).items():
        if isinstance(value, (dict, list, tuple)):
            row[key] = json.dumps(_jsonable(value), ensure_ascii=False)
        else:
            row[key] = value
    row.update(metrics or {})
    for name, m in (benchmarks or {}).items():
        for key, value in (m or {}).items():
            row[f"benchmark_{name}_{key}"] = value
    return row


def write_config_snapshot(path, config):
    Path(path).write_text(
        yaml.safe_dump(_jsonable(config), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
