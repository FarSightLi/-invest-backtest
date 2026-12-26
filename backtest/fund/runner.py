"""场外基金批量回测运行器：读取 YAML，输出统一原始结果，不做分析/选优/文字结论。"""

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..common.fund_data import load_fund_info, load_fund_nav
from ..common.output import flatten_run_row, write_config_snapshot, write_run_output
from ..common.valuation_data import load_cn_10y_yield, load_csi300_pe
from .config import load_fund_config
from .engine import buy_hold_result, buy_hold_nav, run_fund_backtest
from .fees import with_subscription_discount
from .metrics import compute_fund_metrics
from .signals import compute_signal, compute_valuation_signal, signal_state


ROOT = Path(__file__).resolve().parents[2]


def _safe_id(text):
    return re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(text))


def _last_value(value, end_ts):
    if isinstance(value, pd.Series):
        series = value.loc[:end_ts].dropna()
        return float(series.iloc[-1]) if len(series) else np.nan
    return float(value) if value is not None else np.nan


def _fund_meta(code, info, nav):
    return {
        "code": code,
        "name": info.get("name", ""),
        "fund_type": info.get("fund_type", ""),
        "buy_rate": info.get("buy_rate"),
        "buy_rate_raw": info.get("buy_rate_raw"),
        "start": str(nav.index.min().date()),
        "end": str(nav.index.max().date()),
        "rows": len(nav),
    }


def run_fund_command(config_path, refresh=False, output_dir=None):
    cfg = load_fund_config(config_path)
    name = cfg["name"]
    outdir = Path(output_dir) if output_dir else ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(outdir / "config.yaml", cfg)

    initial = cfg["initial_position"]
    cash_annual = float(cfg["fees"]["cash_annual"])
    discount = cfg["fees"].get("subscription_discount")
    peer_code = cfg.get("peer")
    needs_peer = bool(peer_code) and any(
        s["kind"] == "rel_percentile" for s in cfg["strategies"]
    )
    uses_pe = any(
        s["kind"] in ("pe_percentile", "erp_percentile")
        for s in cfg["strategies"]
    )
    uses_erp = any(s["kind"] == "erp_percentile" for s in cfg["strategies"])
    pe_df = load_csi300_pe(refresh=refresh) if uses_pe else None
    yield_df = load_cn_10y_yield(refresh=refresh) if uses_erp else None

    peer_nav = None
    peer_info = None
    if needs_peer:
        peer_df = load_fund_nav(peer_code, refresh=refresh)
        peer_nav = peer_df["adj_nav"]
        peer_info = with_subscription_discount(
            load_fund_info(peer_code, refresh=refresh), discount
        )

    run_rows = []
    latest_rows = []
    funds_meta = []

    for code in cfg["funds"]:
        nav_df = load_fund_nav(code, refresh=refresh)
        nav_full = nav_df["adj_nav"]
        info = with_subscription_discount(load_fund_info(code, refresh=refresh), discount)
        funds_meta.append(_fund_meta(code, info, nav_full))

        for strat in cfg["strategies"]:
            sid = strat["id"]
            kind = strat["kind"]
            params = strat["params"]
            label = strat.get("label") or f"{kind} {params}"
            use_peer = needs_peer and kind == "rel_percentile"
            uses_valuation = kind in ("pe_percentile", "erp_percentile")
            if needs_peer and not uses_valuation:
                # 沿用原口径：配置 peer 时同批次非估值策略截取与 peer 的共同区间
                common = nav_full.index.intersection(peer_nav.index)
                nav = nav_full.loc[common]
                peer = peer_nav.loc[common]
            else:
                # 估值/ERP 策略不依赖 peer，保留基金完整历史
                nav = nav_full
                peer = None
            coverage = {
                "fund": {
                    "code": code,
                    "start": str(nav.index.min().date()),
                    "end": str(nav.index.max().date()),
                    "rows": len(nav),
                }
            }
            if peer is not None:
                coverage["peer"] = {
                    "code": peer_code,
                    "start": str(peer.index.min().date()),
                    "end": str(peer.index.max().date()),
                    "rows": len(peer),
                }
            pe_series = (
                pe_df["pe_ttm"].reindex(nav.index, method="ffill")
                if pe_df is not None
                else None
            )
            yield_series = (
                yield_df["yield_10y_pct"].reindex(nav.index, method="ffill")
                if yield_df is not None
                else None
            )
            if kind in ("pe_percentile", "erp_percentile"):
                coverage["csi300_pe_ttm"] = {
                    "code": "000300",
                    "metric": "pe_ttm",
                    "source": "csindex",
                    "start": str(pe_series.first_valid_index().date())
                    if pe_series.first_valid_index() is not None
                    else "",
                    "end": str(pe_series.last_valid_index().date())
                    if pe_series.last_valid_index() is not None
                    else "",
                    "rows": int(pe_series.notna().sum()),
                }
            if kind == "erp_percentile":
                coverage["cn_10y_yield"] = {
                    "source": "eastmoney_datacenter",
                    "metric": "yield_10y_pct",
                    "start": str(yield_series.first_valid_index().date())
                    if yield_series.first_valid_index() is not None
                    else "",
                    "end": str(yield_series.last_valid_index().date())
                    if yield_series.last_valid_index() is not None
                    else "",
                    "rows": int(yield_series.notna().sum()),
                }
            # S7 相对红利分位：对 fund/peer 净值比求滚动分位（其余信号直接基于本基金净值）
            signal_nav = nav / peer if use_peer else nav
            if kind in ("pe_percentile", "erp_percentile"):
                sig = compute_valuation_signal(
                    kind,
                    pe_series,
                    bond_yield=yield_series if kind == "erp_percentile" else None,
                    **params,
                )
                x, buy_above, sell_below = sig[:3]
                extra_buy = None
                label = strat.get("label") or sig[3]
            else:
                sig = compute_signal(signal_nav, kind, **params)
                x, buy_above, sell_below = sig[:3]
                extra_buy = sig[4] if len(sig) > 4 else None
            target_all, action_all = signal_state(
                x, buy_above, sell_below, initial=initial, extra_buy=extra_buy
            )
            display_target_all = (
                target_all.replace({"cash": "peer"}) if use_peer else target_all
            )

            for win in cfg["windows"]:
                wlabel = win["label"]
                start, end = win["start"], win["end"]
                if isinstance(start, str) and start.strip().lower() == "auto":
                    valid_idx = x.dropna().index
                    if len(valid_idx) == 0:
                        raise ValueError(f"{code} {label} 没有有效信号，无法使用 start=auto")
                    start = valid_idx[0]
                res = run_fund_backtest(
                    nav,
                    x,
                    buy_above,
                    sell_below,
                    info,
                    initial=initial,
                    cash_annual=cash_annual,
                    extra_buy=extra_buy,
                    start=start,
                    end=end,
                    alt_nav=peer if use_peer else None,
                    alt_info=peer_info if use_peer else None,
                )
                bh = buy_hold_nav(nav, start=start, end=end)
                bh_res = buy_hold_result(nav, start=start, end=end)
                metrics = compute_fund_metrics(res, bh)
                benchmark_metrics = compute_fund_metrics(bh_res)

                latest_date = res.positions.index[-1]
                x_latest = _last_value(x, latest_date)
                buy_latest = _last_value(buy_above, latest_date)
                sell_latest = _last_value(sell_below, latest_date)
                latest_signal = {
                    "date": latest_date,
                    "x": x_latest,
                    "current_position": res.positions.iloc[-1],
                    "target_next": display_target_all.loc[:latest_date].iloc[-1],
                    "rule_state": action_all.loc[:latest_date].iloc[-1],
                    "next_execution": "next_trading_day_nav",
                    "buy_above": buy_latest,
                    "sell_below": sell_latest,
                    "peer": peer_code if use_peer else "",
                }
                meta = {
                    "suite": "fund",
                    "code": code,
                    "name": info.get("name", ""),
                    "fund_type": info.get("fund_type", ""),
                    "window": wlabel,
                    "strategy_id": sid,
                    "strategy": label,
                    "params": params,
                    "start": metrics["start"],
                    "end": metrics["end"],
                    "years": metrics["years"],
                }
                run_id = _safe_id(f"{code}_{sid}_{wlabel}")
                run_dir = outdir / "runs" / run_id
                write_run_output(
                    run_dir,
                    res,
                    metrics,
                    benchmarks={"buy_hold": benchmark_metrics},
                    config={**cfg, "run": {"code": code, "strategy_id": sid, "window": wlabel}},
                    coverage=coverage,
                    latest_signal=latest_signal,
                    meta=meta,
                    nav_extra={"benchmark_buy_hold": bh},
                )
                run_rows.append(
                    flatten_run_row(meta, metrics, {"buy_hold": benchmark_metrics})
                )
                latest_rows.append(
                    {
                        "code": code,
                        "name": info.get("name", ""),
                        "strategy_id": sid,
                        "strategy": label,
                        "window": wlabel,
                        **latest_signal,
                    }
                )

    runs_df = pd.DataFrame(run_rows)
    runs_df.to_csv(outdir / "runs.csv", index=False, float_format="%.8f")
    latest_df = pd.DataFrame(latest_rows)
    latest_df.to_csv(outdir / "latest_signals.csv", index=False, float_format="%.8f")
    pd.DataFrame(funds_meta).to_csv(outdir / "funds.csv", index=False, float_format="%.8f")
    info = {
        "name": name,
        "funds": len(cfg["funds"]),
        "strategies": len(cfg["strategies"]),
        "windows": len(cfg["windows"]),
        "runs": len(runs_df),
    }
    (outdir / "run_meta.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"输出目录：{outdir}  运行组合：{len(runs_df)}")
    return 0
