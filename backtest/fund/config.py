"""场外基金批量回测 YAML 配置校验。"""

from pathlib import Path

import yaml

from .signals import SIGNAL_KINDS


INITIAL_POSITIONS = ("fund", "cash")


def load_fund_config(path):
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    if not isinstance(cfg, dict):
        raise ValueError(f"配置文件格式错误：{path}")
    for section in ("name", "funds", "strategies"):
        if not cfg.get(section):
            raise ValueError(f"配置缺少必填项：{section}")

    funds = [str(code).strip() for code in cfg["funds"]]
    if not funds:
        raise ValueError("funds 不能为空")
    cfg["funds"] = funds

    strategies = []
    for i, raw in enumerate(cfg["strategies"]):
        if not isinstance(raw, dict):
            raise ValueError(f"strategies[{i}] 必须是映射")
        kind = raw.get("kind")
        if kind not in SIGNAL_KINDS:
            raise ValueError(f"strategies[{i}].kind 未知：{kind}（支持 {SIGNAL_KINDS}）")
        params = dict(raw.get("params") or {})
        sid = str(raw.get("id") or f"S{i + 1}")
        strategies.append(
            {
                **raw,
                "id": sid,
                "kind": kind,
                "params": params,
            }
        )
    cfg["strategies"] = strategies

    initial = cfg.setdefault("initial_position", "fund")
    if initial not in INITIAL_POSITIONS:
        raise ValueError(f"initial_position 只能是 {INITIAL_POSITIONS}，当前：{initial}")

    fees = cfg.setdefault("fees", {})
    cash_annual = float(fees.setdefault("cash_annual", 0.015))
    if cash_annual < 0:
        raise ValueError("fees.cash_annual 不能为负数")
    fees["cash_annual"] = cash_annual
    discount = fees.get("subscription_discount")
    if discount is not None:
        discount = float(discount)
        if discount < 0:
            raise ValueError("fees.subscription_discount 不能为负数")
        fees["subscription_discount"] = discount

    execution = cfg.setdefault("execution", {})
    lag = int(execution.setdefault("lag", 1))
    if lag != 1:
        raise ValueError("场外基金引擎当前只支持 execution.lag=1（T 日收盘信号，T+1 净值成交）")
    execution["lag"] = lag

    windows = cfg.get("windows")
    if not windows:
        windows = [{"label": "全周期", "start": None, "end": None}]
    normalized = []
    for i, raw in enumerate(windows):
        if not isinstance(raw, dict):
            raise ValueError(f"windows[{i}] 必须是映射")
        label = str(raw.get("label") or f"window_{i + 1}")
        normalized.append(
            {
                "label": label,
                "start": raw.get("start"),
                "end": raw.get("end"),
            }
        )
    cfg["windows"] = normalized

    peer = cfg.get("peer")
    if peer is not None:
        peer = str(peer).strip()
        if not peer:
            raise ValueError("peer 不能为空字符串")
        cfg["peer"] = peer
    if any(s["kind"] == "rel_percentile" for s in strategies) and not peer:
        raise ValueError("策略包含 rel_percentile 时必须配置 peer（对比基金代码）")

    return cfg
