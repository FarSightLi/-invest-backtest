"""策略审计：参数网格稳定性、Sharpe 显著性、过拟合概率与块自助法置信区间。"""

import json
import math
from itertools import combinations
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

from ..common.market_data import ROOT, load_panel
from ..common.constants import TRADING_DAYS
from ..common.metrics import compute_metrics, period_metrics
from .config import load_config
from .engine import run_backtest
from .signals import compute_x


EULER_GAMMA = 0.5772156649015329


def _norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p):
    return NormalDist().inv_cdf(p)


def _sharpe_unannualized(returns):
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    if len(r) < 2:
        return float("nan")
    std = np.std(r, ddof=1)
    if std <= 0:
        return float("nan")
    return float(np.mean(r) / std)


def probabilistic_sharpe_ratio(returns, benchmark_sr=0.0):
    """PSR：收益率序列的真实每期 Sharpe > benchmark_sr 的概率。"""
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    n = len(r)
    if n < 3:
        return float("nan")
    sr = _sharpe_unannualized(r)
    if math.isnan(sr):
        return float("nan")
    std = np.std(r, ddof=1)
    centered = (r - np.mean(r)) / std
    skew = float(np.mean(centered ** 3))
    kurt = float(np.mean(centered ** 4))
    denom_sq = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    if denom_sq <= 0:
        return float("nan")
    z = (sr - benchmark_sr) * math.sqrt(n - 1) / math.sqrt(denom_sq)
    return float(_norm_cdf(z))


def deflated_sharpe_ratio(returns, trial_sharpes):
    """DSR：扣除 N 次参数尝试带来的最大 Sharpe 偏差后的显著性概率。"""
    trial_srs = np.asarray(trial_sharpes, dtype=float)
    trial_srs = trial_srs[~np.isnan(trial_srs)]
    n_trials = len(trial_srs)
    if n_trials < 2:
        return float("nan"), float("nan")
    var = float(np.var(trial_srs, ddof=1))
    if var <= 0:
        return probabilistic_sharpe_ratio(returns, 0.0), 0.0
    z1 = _norm_ppf(1.0 - 1.0 / n_trials)
    z2 = _norm_ppf(1.0 - 1.0 / (n_trials * math.e))
    sr0 = math.sqrt(var) * ((1.0 - EULER_GAMMA) * z1 + EULER_GAMMA * z2)
    return probabilistic_sharpe_ratio(returns, sr0), float(sr0)


def pbo_cscv(returns_df, blocks=10):
    """PBO：组合对称交叉验证下，样本内最优参数在样本外落到中位数以下的概率。"""
    arr = np.asarray(returns_df, dtype=float)
    if arr.ndim != 2:
        raise ValueError("returns_df 必须是二维日收益矩阵")
    t_len, n_strat = arr.shape
    blocks = min(blocks, t_len // 20)
    if blocks % 2 == 1:
        blocks -= 1
    if blocks < 4:
        return {"pbo": float("nan"), "splits": 0, "blocks": blocks}
    arr = arr[~np.isnan(arr).any(axis=1)]
    idx_blocks = np.array_split(np.arange(len(arr)), blocks)
    half = blocks // 2
    logits = []
    for chosen_blocks in combinations(range(blocks), half):
        chosen_set = set(chosen_blocks)
        is_idx = np.concatenate([idx_blocks[b] for b in chosen_blocks])
        oos_idx = np.concatenate([idx_blocks[b] for b in range(blocks) if b not in chosen_set])
        is_sr = np.apply_along_axis(_sharpe_unannualized, 0, arr[is_idx])
        oos_sr = np.apply_along_axis(_sharpe_unannualized, 0, arr[oos_idx])
        valid = ~np.isnan(is_sr) & ~np.isnan(oos_sr)
        if valid.sum() < 2:
            continue
        is_valid = np.where(valid, is_sr, -np.inf)
        best = int(np.argmax(is_valid))
        chosen = oos_sr[best]
        if math.isnan(chosen):
            continue
        oos_valid = oos_sr[valid]
        less = float(np.sum(oos_valid < chosen))
        equal = float(np.sum(oos_valid == chosen))
        rank = less + (equal + 1.0) / 2.0
        omega = rank / (len(oos_valid) + 1.0)
        logits.append(math.log(omega / (1.0 - omega)))
    if not logits:
        return {"pbo": float("nan"), "splits": 0, "blocks": blocks}
    logits_arr = np.asarray(logits)
    return {
        "pbo": float(np.mean(logits_arr <= 0)),
        "splits": int(len(logits_arr)),
        "blocks": int(blocks),
        "logit_median": float(np.median(logits_arr)),
    }


def block_bootstrap(returns, block_size=20, n_boot=1000, seed=42):
    """循环块自助法：保留短期自相关，给出年化、Sharpe、回撤的经验区间。"""
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    t_len = len(r)
    if t_len < block_size * 2:
        block_size = max(1, t_len // 4)
    n_blocks = math.ceil(t_len / block_size)
    rng = np.random.default_rng(seed)
    cagr_list = []
    sharpe_list = []
    mdd_list = []
    for _ in range(n_boot):
        starts = rng.integers(0, t_len, size=n_blocks)
        parts = [np.take(r, np.arange(s, s + block_size), mode="wrap") for s in starts]
        sample = np.concatenate(parts)[:t_len]
        total = float(np.prod(1.0 + sample) - 1.0)
        cagr_list.append((1.0 + total) ** (252.0 / t_len) - 1.0)
        sharpe_list.append(_sharpe_unannualized(sample) * math.sqrt(252.0))
        nav = np.cumprod(1.0 + sample)
        mdd_list.append(float(np.min(nav / np.maximum.accumulate(nav) - 1.0)))
    cagr_arr = np.asarray(cagr_list)
    sharpe_arr = np.asarray(sharpe_list)
    mdd_arr = np.asarray(mdd_list)
    q = lambda a, p: float(np.nanquantile(a, p))
    return {
        "n_boot": int(n_boot),
        "block_size": int(block_size),
        "cagr_ci95": [q(cagr_arr, 0.025), q(cagr_arr, 0.975)],
        "sharpe_ci95": [q(sharpe_arr, 0.025), q(sharpe_arr, 0.975)],
        "max_drawdown_ci95": [q(mdd_arr, 0.025), q(mdd_arr, 0.975)],
        "prob_sharpe_le_zero": float(np.mean(sharpe_arr <= 0)),
    }


def _independent_nav(panel, x, low, high, cfg):
    """独立的事件/区间复现：按持仓区间计算净值，不调用 engine.run_backtest。"""
    execution = cfg.get("execution") or {}
    price_mode = execution.get("price", "open")
    lag = int(execution.get("lag", 1))
    initial_capital = float(cfg.get("initial_capital", 20000.0))
    fees = cfg.get("fees") or {}
    rate = float(fees.get("commission_rate", 0.0002354))
    min_fee = float(fees.get("min_commission", 5.0))
    cash_annual = float(fees.get("cash_annual", 0.0))
    rf_daily = (1.0 + cash_annual) ** (1.0 / TRADING_DAYS) - 1.0 if cash_annual > 0 else 0.0
    initial = cfg.get("initial_position", "cash")

    dates = panel.index
    n = len(panel)
    low_o = panel["low_open"].to_numpy(dtype=float)
    low_c = panel["low_close"].to_numpy(dtype=float)
    high_o = panel["high_open"].to_numpy(dtype=float)
    high_c = panel["high_close"].to_numpy(dtype=float)

    states = []
    state = initial
    for xv in x.to_numpy(dtype=float):
        if not math.isnan(xv):
            if xv < low:
                state = "low"
            elif xv > high:
                state = "high"
        states.append(state)
    targets = [
        states[i - lag] if i - lag >= 0 else initial
        for i in range(n)
    ]

    def asset_price(asset, idx, mode):
        if asset == "low":
            return low_o[idx] if mode == "open" else low_c[idx]
        return high_o[idx] if mode == "open" else high_c[idx]

    def commission(amount):
        return max(min_fee, amount * rate)

    equity_path = np.empty(n, dtype=float)
    holding = initial
    equity_start = initial_capital
    entry_price = None
    if holding != "cash":
        entry_price = asset_price(holding, 0, price_mode)
    start = 0

    def fill_segment(seg_start, seg_end_excl, h, eq_start, entry):
        if seg_start >= seg_end_excl:
            return
        if h == "cash":
            steps = np.arange(seg_end_excl - seg_start, dtype=float)
            equity_path[seg_start:seg_end_excl] = eq_start * (1.0 + rf_daily) ** steps
            return
        close = low_c if h == "low" else high_c
        equity_path[seg_start:seg_end_excl] = eq_start * close[seg_start:seg_end_excl] / entry

    for i in range(1, n):
        target = targets[i]
        if target == holding:
            continue
        fill_segment(start, i, holding, equity_start, entry_price)
        price_i = asset_price(holding, i, price_mode) if holding != "cash" else None
        equity_at_switch = equity_start
        if holding != "cash":
            equity_at_switch = equity_start * price_i / entry_price
            equity_at_switch -= commission(equity_at_switch)
        else:
            # 现金在切换日也会先计当日利息（与主引擎顺序一致）
            equity_at_switch = equity_start * (1.0 + rf_daily) ** (i - start)
        if target != "cash":
            equity_at_switch -= commission(equity_at_switch)
            entry_price = asset_price(target, i, price_mode)
        else:
            entry_price = None
        holding = target
        equity_start = equity_at_switch
        start = i
    fill_segment(start, n, holding, equity_start, entry_price)

    nav_values = [1.0] + list(equity_path / initial_capital)
    nav_index = pd.DatetimeIndex([dates[0] - pd.Timedelta(days=1), *dates])
    return pd.Series(nav_values, index=nav_index, name="nav")


def _grid_configs(cfg):
    scan_cfg = cfg.get("scan") or {}
    if "low" not in scan_cfg or "high" not in scan_cfg:
        raise ValueError("审计需要配置 scan.low / scan.high 参数网格")
    low_grid = [round(float(v), 6) for v in scan_cfg["low"]]
    high_grid = [round(float(v), 6) for v in scan_cfg["high"]]
    combos = [(lo, hi) for lo in low_grid for hi in high_grid if lo < hi]
    if not combos:
        raise ValueError("scan 网格没有满足 low < high 的组合")
    return combos


def run_audit(cfg, panel, x):
    thresholds = cfg["thresholds"]
    base_low = float(thresholds["low"])
    base_high = float(thresholds["high"])
    result = run_backtest(panel, x, base_low, base_high, cfg)
    base_metrics = compute_metrics(result.nav, result.trades, result.positions)
    split_raw = (cfg.get("scan") or {}).get("oos_split")
    if not split_raw:
        raise ValueError("审计需要配置 scan.oos_split")
    split_ts = pd.Timestamp(split_raw)

    rows = []
    return_cols = {}
    trial_sharpes = []
    for lo, hi in _grid_configs(cfg):
        res = run_backtest(panel, x, lo, hi, cfg)
        m = compute_metrics(res.nav, res.trades, res.positions)
        is_m = period_metrics(res, start=None, end=split_ts - pd.Timedelta(days=1))
        oos_m = period_metrics(res, start=split_ts, end=None)
        row = {"low": lo, "high": hi, **m}
        row.update({f"is_{k}": v for k, v in is_m.items()})
        row.update({f"oos_{k}": v for k, v in oos_m.items()})
        rows.append(row)
        ret = res.returns.rename(f"{lo:.4f}/{hi:.4f}")
        return_cols[ret.name] = ret
        trial_sharpes.append(_sharpe_unannualized(res.returns))
    grid = pd.DataFrame(rows)
    returns_df = pd.concat(return_cols.values(), axis=1)
    returns_df = returns_df.dropna(how="any")

    psr = probabilistic_sharpe_ratio(result.returns, 0.0)
    dsr, sr0 = deflated_sharpe_ratio(result.returns, trial_sharpes)
    pbo = pbo_cscv(returns_df, blocks=10)
    boot = block_bootstrap(result.returns)

    base_mask = np.isclose(grid["low"], base_low) & np.isclose(grid["high"], base_high)
    base_rank = int((grid["sharpe"] > base_metrics["sharpe"]).sum()) + 1
    is_rank = int((grid["is_sharpe"] > grid.loc[base_mask, "is_sharpe"].iloc[0]).sum()) + 1 if base_mask.any() else None
    independent_nav = _independent_nav(panel, x, base_low, base_high, cfg)
    independent_diff = float((independent_nav - result.nav).abs().max())

    top_full = grid.sort_values("sharpe", ascending=False).head(5)
    top_is = grid.sort_values("is_sharpe", ascending=False).head(5)
    top_oos = grid.sort_values("oos_sharpe", ascending=False).head(5)

    return {
        "base_metrics": base_metrics,
        "n_trials": len(trial_sharpes),
        "psr": psr,
        "dsr": dsr,
        "dsr_sr0_daily": sr0,
        "pbo": pbo,
        "bootstrap": boot,
        "independent_replicated": independent_diff < 1e-9,
        "independent_nav_max_abs_diff": independent_diff,
        "baseline_rank_full": base_rank,
        "baseline_rank_is": is_rank,
        "top_full": top_full.to_dict(orient="records"),
        "top_is": top_is.to_dict(orient="records"),
        "top_oos": top_oos.to_dict(orient="records"),
        "grid": rows,
    }


def audit_command(config_path, refresh=False, output_dir=None):
    cfg = load_config(config_path)
    panel, info = load_panel(cfg, refresh=refresh)
    x = compute_x(panel, cfg["x"])
    audit = run_audit(cfg, panel, x)
    name = cfg["name"]
    outdir = Path(output_dir) if output_dir else ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)
    grid = audit.pop("grid")
    json_path = outdir / "audit.json"
    grid_path = outdir / "audit_grid.csv"
    pd.DataFrame(grid).to_csv(grid_path, index=False)
    json_path.write_text(
        json.dumps(
            audit,
            ensure_ascii=False,
            indent=2,
            default=lambda obj: obj.item() if hasattr(obj, "item") else str(obj),
        ),
        encoding="utf-8",
    )
    print(f"审计输出：{json_path}、{grid_path}")
    return 0
