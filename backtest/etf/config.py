"""场内 ETF 策略 YAML 配置校验。"""

from pathlib import Path

import yaml

from ..common.constants import (
    DEFAULT_COMMISSION_RATE,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_MIN_COMMISSION,
)


INITIAL_POSITIONS = ("cash", "low", "high")
PRICE_MODES = ("open", "close")


def load_config(path):
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    if not isinstance(cfg, dict):
        raise ValueError(f"配置文件格式错误：{path}")
    for section in ("name", "x", "thresholds", "assets"):
        if section not in cfg:
            raise ValueError(f"配置缺少必填项：{section}")

    x_cfg = cfg["x"]
    kind = x_cfg.get("kind", "ratio")
    if kind != "ratio":
        raise ValueError(f"暂不支持的 x.kind：{kind}（当前支持 ratio）")
    for key in ("numerator", "denominator"):
        if not x_cfg.get(key):
            raise ValueError(f"x.{key} 不能为空")

    thresholds = cfg["thresholds"]
    low = float(thresholds["low"])
    high = float(thresholds["high"])
    if low >= high:
        raise ValueError(f"阈值必须满足 low < high，当前 low={low} high={high}")
    thresholds["low"] = low
    thresholds["high"] = high

    assets = cfg["assets"]
    for key in ("low", "high"):
        if not assets.get(key):
            raise ValueError(f"assets.{key} 不能为空")

    initial = cfg.setdefault("initial_position", "cash")
    if initial not in INITIAL_POSITIONS:
        raise ValueError(f"initial_position 只能是 {INITIAL_POSITIONS}，当前：{initial}")

    capital = float(cfg.setdefault("initial_capital", DEFAULT_INITIAL_CAPITAL))
    if capital <= 0:
        raise ValueError("initial_capital 必须大于 0")
    cfg["initial_capital"] = capital

    fees = cfg.setdefault("fees", {})
    commission_rate = float(fees.setdefault("commission_rate", DEFAULT_COMMISSION_RATE))
    min_commission = float(fees.setdefault("min_commission", DEFAULT_MIN_COMMISSION))
    cash_annual = float(fees.setdefault("cash_annual", 0.0))
    if commission_rate < 0:
        raise ValueError("fees.commission_rate 不能为负数")
    if min_commission < 0:
        raise ValueError("fees.min_commission 不能为负数")
    if cash_annual < 0:
        raise ValueError("fees.cash_annual 不能为负数")
    fees["commission_rate"] = commission_rate
    fees["min_commission"] = min_commission
    fees["cash_annual"] = cash_annual

    execution = cfg.setdefault("execution", {})
    execution.setdefault("price", "open")
    execution.setdefault("lag", 1)
    execution["lag"] = int(execution["lag"])
    if "cost_bps" in execution:
        raise ValueError("execution.cost_bps 已移除，请改用 fees.commission_rate / fees.min_commission")
    if execution["price"] not in PRICE_MODES:
        raise ValueError(f"execution.price 只能是 {PRICE_MODES}，当前：{execution['price']}")
    if execution["lag"] < 0:
        raise ValueError("execution.lag 不能为负数")
    if execution["price"] == "open" and execution["lag"] < 1:
        raise ValueError("开盘成交模式下 execution.lag 至少为 1（收盘算信号，最早次日开盘成交）")

    return cfg
