from pathlib import Path

import yaml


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

    execution = cfg.setdefault("execution", {})
    execution.setdefault("price", "open")
    execution.setdefault("lag", 1)
    execution.setdefault("cost_bps", 5.0)
    execution["lag"] = int(execution["lag"])
    execution["cost_bps"] = float(execution["cost_bps"])
    if execution["price"] not in PRICE_MODES:
        raise ValueError(f"execution.price 只能是 {PRICE_MODES}，当前：{execution['price']}")
    if execution["lag"] < 0:
        raise ValueError("execution.lag 不能为负数")
    if execution["price"] == "open" and execution["lag"] < 1:
        raise ValueError("开盘成交模式下 execution.lag 至少为 1（收盘算信号，最早次日开盘成交）")
    if execution["cost_bps"] < 0:
        raise ValueError("execution.cost_bps 不能为负数")

    return cfg
