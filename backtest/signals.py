"""信号计算：x = 分子指数 / 分母指数，以及阈值状态机。"""

import pandas as pd


def compute_x(panel, x_cfg):
    kind = x_cfg.get("kind", "ratio")
    if kind != "ratio":
        raise ValueError(f"暂不支持的 x.kind：{kind}（当前支持 ratio）")
    x = panel["num_close"] / panel["den_close"]
    return x.rename("x")


def desired_positions(x, low, high, initial_position):
    """x < low -> low；x > high -> high；其余保持上一仓位。"""
    prev = initial_position
    out = []
    for val in x:
        if pd.isna(val):
            out.append(prev)
            continue
        if val < low:
            prev = "low"
        elif val > high:
            prev = "high"
        out.append(prev)
    return pd.Series(out, index=x.index, name="desired", dtype="object")
