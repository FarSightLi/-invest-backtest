"""生成 results/fund_etf_switch/summary.md。"""

from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "fund_etf_switch"

SHORT_GROUP = {
    "A_纯红利死拿": "A 纯红利死拿",
    "B_原版ETF轮动": "B 原版ETF轮动",
    "C_过渡+ETF轮动_T+1": "C 过渡→ETF（T+1开盘）",
    "C_过渡+ETF轮动_T+2": "C 过渡→ETF（T+2开盘）",
    "C_过渡+ETF轮动_T+3": "C 过渡→ETF（T+3开盘）",
}


def pct(v, digits=2, sign=False):
    if pd.isna(v):
        return "—"
    return f"{v * 100:+.{digits}f}%" if sign else f"{v * 100:.{digits}f}%"


def num(v, digits=2):
    return "—" if pd.isna(v) else f"{v:.{digits}f}"


def main():
    runs = pd.read_csv(OUT_DIR / "all_runs.csv", dtype={"code": str})
    corr = pd.read_csv(OUT_DIR / "correlations.csv", dtype={"code": str})
    triggers = pd.read_csv(OUT_DIR / "first_triggers.csv", dtype={"code": str})
    latest = pd.read_csv(OUT_DIR / "latest_signal.csv").iloc[0]

    lines = [
        "# 场外红利基金 → 场内 ETF 轮动回测（017960 / 012761 / 021561）",
        "",
        "## 一、口径与说明",
        "",
        "- **信号**：`x = 创业板指(399006) 不复权收盘 / 红利低波(H30269) 不复权收盘`；`x < 0.19` 低侧（`159915` 创业板ETF），`x > 0.34` 高侧（`512890` 红利低波ETF），中间保持。",
        "- **成交时序**：信号在 T 日收盘确定，场内 ETF 按 T+1 开盘价成交；ETF 收益用后复权收盘/开盘价（含分红再投）。",
        "- **场外基金费率**：申购费按基金合同原费率 **1 折**（银行渠道口径）：`017960` 原 1.50% → 0.15%，`012761` 原 1.20% → 0.12%，`021561` 原 0.60% → 0.06%；赎回费按持有自然日分档（见下表）。场外基金申赎按比例计费，**不是单笔固定 5 元**。",
        "- **场外基金计价**：分红再投复权单位净值；期初全仓买入扣上述 1 折申购费（外扣法）；C 组首次切换在 T+1 交易日按复权净值赎回，持有 <7 自然日强制 1.5% 惩罚性赎回费；A 组不计期末赎回费（继续持有），与本地回测死拿口径一致。",
        "- **在途现金**：C 组 T+1 赎回确认后、到 ETF 买入前视为现金、无收益；测试赎回款在 **T+1 / T+2 / T+3 开盘**买入 159915。其中 T+1 开盘为同日赎回净值/开盘价的乐观上限，实际场外赎回款到账通常不早于 T+2，建议以 T+2/T+3 为现实参考。",
        "- **ETF 费用**：5 元最低佣金仅适用于场内 ETF `159915`/`512890` 的交易（沿用本地配置 `commission_rate=0.0002354`、单笔最低 5 元、起始资金 20000 元），不适用于场外基金申赎；初始空仓的 B 组首次买入 ETF 也计一次切换。C 组总切换次数 = 首次场外→场内切换 1 次 + 后续 ETF 低/高侧切换次数，不含期初买入基金。",
        "- **场外基金费率明细**：",
        "",
        "| 代码 | 基金 | 原申购费率 | 银行 1 折后申购费率 | 赎回费率分档（持有自然日） |",
        "|---|---|---:|---:|---|",
        "| 017960 | 招商趋势领航混合A | 1.50% | 0.15% | <7天 1.5%；7~30天 0.75%；30~180天 0.5%；≥180天 0 |",
        "| 012761 | 华泰柏瑞上证红利ETF联接A | 1.20% | 0.12% | <7天 1.5%；7~30天 0.1%；≥30天 0 |",
        "| 021561 | 天弘中证央企红利50指数发起A | 0.60% | 0.06% | <7天 1.5%；7~30天 0.3%；≥30天 0.05% |",
        "",
        "- **区间**：数据截至 2026-12-25。全周期起点为各基金数据起点（`017960` 2023-03-21、`012761` 2021-11-15、`021561` 2024-07-02）；近 3 年为 `max(基金起点, 2023-12-25) ~ 2026-12-25`（`021561` 成立不足 3 年，近 3 年即全周期）。",
        "- **数据对齐**：场外净值对齐到 A 股交易日历，个别缺失日（部分新基金初期仅周更）沿用上一净值；`H30269` 最新交易日 2026-12-25 已通过中证指数官网补齐并追加到本地缓存。",
        "",
        "## 二、三组对照汇总表",
        "",
    ]

    for window in ("全周期", "近3年"):
        sub = runs[runs["window"] == window]
        lines += [
            f"### {window}",
            "",
            "| 代码 | 基金 | 组别 | 累计收益 | 年化收益 | 最大回撤 | 夏普 | 总切换次数 |",
            "|---|---|---|---:|---:|---:|---:|---:|",
        ]
        for _, r in sub.iterrows():
            lines.append(
                f"| {r['code']} | {r['name']} | {SHORT_GROUP[r['group']]} | "
                f"{pct(r['total_return'])} | {pct(r['cagr'])} | "
                f"{pct(r['max_drawdown'])} | {num(r['sharpe'])} | {int(r['switches'])} |"
            )
        lines.append("")

    lines += [
        "## 三、C 组“场外→场内”资金在途延迟敏感性",
        "",
        "| 代码 | 窗口 | 首次触发 T | 赎回日 T+1 | 持有天数 | 赎回费率 | 买入日 | 159915 开盘价 | 累计收益 | 年化 | 最大回撤 | 夏普 | 切换次数 | 较 T+1 累计差 |",
        "|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for window in ("全周期", "近3年"):
        for code in runs["code"].drop_duplicates():
            csub = runs[
                (runs["code"] == code)
                & (runs["window"] == window)
                & (runs["group"].str.startswith("C_"))
            ]
            base = csub[csub["group"].str.endswith("T+1")].iloc[0]
            for _, r in csub.iterrows():
                lines.append(
                    f"| {code} | {window} | {r['trigger_date']} | {r['redeem_date']} | "
                    f"{int(r['holding_days'])} | {pct(r['redeem_rate'])} | {r['etf_entry_date']} | "
                    f"{num(r['etf_entry_open'], 3)} | {pct(r['total_return'])} | {pct(r['cagr'])} | "
                    f"{pct(r['max_drawdown'])} | {num(r['sharpe'])} | {int(r['switches'])} | "
                    f"{pct(r['total_return'] - base['total_return'], 2, True)} |"
                )
    lines += [
        "",
        "说明：`021561` 在 2024-07-02（区间起点）当天就满足 x<0.19，T+1 赎回时持有仅 1 个自然日，触发 1.5% 惩罚性赎回费（约 305 元/2 万元），因此 C 组比 B 组少约 1.5pp；若为已持有超过 7 天的存量份额，该一次性罚没不适用。",
        "",
        "## 四、与 H30269 日收益率相关系数（判断能否用信号指挥）",
        "",
        "| 代码 | 基金 | 窗口 | vs H30269 红利低波 | vs 399006 创业板指 | vs 159915 | vs 512890 | 样本天数 |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for _, r in corr.iterrows():
        if r["series"] == "H30269红利低波":
            sub = corr[(corr["code"] == r["code"]) & (corr["window"] == r["window"])]
            vals = sub.set_index("series")["corr"]
            lines.append(
                f"| {r['code']} | {r['name']} | {r['window']} | "
                f"{num(vals.get('H30269红利低波'))} | {num(vals.get('399006创业板指'))} | "
                f"{num(vals.get('159915创业板ETF'))} | {num(vals.get('512890红利低波ETF'))} | "
                f"{int(r['n_obs'])} |"
            )
    lines += [
        "",
        "**017960 判断**：与 H30269 日收益相关系数仅 **0.15（全周期）/0.14（近3年）**，远低于 `012761` 的 0.91 与 `021561` 的 0.74；反而与创业板指（0.63）/159915（0.61）更接近。说明 `017960` 虽是红利主题命名，但主动混合持仓风格明显偏离红利低波，**不能把 H30269 当作它的有效代理，也不宜直接用“创业板/红利低波”的 x 信号来指挥它**；回测中 C 组相对 A 组的改善主要来自 2024 年后切入的 ETF 轮动本身，而非该信号对 017960 风格的精准刻画。",
        "",
        "## 五、最新 T 日 x 与明天（T+1）操作",
        "",
        f"- 最新交易日：**{latest['date']}**",
        f"- 当前 x = **{float(latest['x']):.6f}**（阈值 0.19 ~ 0.34）",
        f"- 所处区间：**{latest['zone']}**，仅比 0.19 高 {float(latest['margin_to_low_pct']) * 100:.2f}%",
        f"- 是否满足切换：**{'是' if bool(latest['trigger_now']) else '否'}**",
        "- **明天 T+1 应该做什么**：若你现在开启过渡策略并继续持有红利基金，明天**不需要赎回或切换**，继续持有现有场外红利基金并观察收盘 x；只有某个交易日 T 收盘 `x < 0.19` 才触发，随后 T+1 赎回场外基金，再按资金实际到账在 T+2/T+3 开盘买入 159915（T+1 开盘为乐观上限）。当前距离触发仅约 1.16%，需密切留意。",
        "",
        "## 六、主要结论",
        "",
        "1. **原版 ETF 轮动 B 的全周期年化在三只基金对照窗口中均最高**（`017960` 24.3%、`012761` 22.6%、`021561` 44.0%）；C 组因起点先持有场外基金，全周期收益介于 A 与 B 之间，但大幅优于死拿 A（例如 `012761` C T+1 累计 153.1% vs A 43.9%）。",
        "2. **C 组不是降波动方案**：切换后完全跟随 ETF 轮动，三只基金 C 组最大回撤均为 **-33.7%**，显著深于 A 组（`017960` -23.4%、`012761` -13.2%、`021561` -14.7%）；收益提升的同时波动/回撤也明显放大。",
        "3. **延迟敏感性**：本次两次历史触发后 159915 在 T+1~T+3 均走弱，因此样本内“晚买”反而收益更高（`017960` 全周期 T+1 累计 99.0% → T+3 105.9%；`012761` 153.1% → 161.8%；`021561` 143.6% → 146.3%），最大回撤不变；这是路径依赖的结果，若期间 ETF 上涨则延迟会反向拖累，不能据此认为“拖几天更好”，但说明资金到账延迟对结果影响可达 2~9pp 累计收益。",
        "4. **对 017960 的特别提示**：与 H30269 相关性仅 0.14~0.15，不建议用 H30269 信号直接指挥；`012761`（0.91）和 `021561`（0.74）与红利低波相关性较高，信号适用性更好。",
        "",
        "## 七、产物",
        "",
        "- `results/fund_etf_switch/all_runs.csv`：三组 × 两窗口 × 3 档延迟的全部指标",
        "- `results/fund_etf_switch/first_triggers.csv`：首次触发/赎回/切换日期与费率",
        "- `results/fund_etf_switch/transition_trades.csv`：C 组逐笔切换明细",
        "- `results/fund_etf_switch/correlations.csv`：日收益率相关系数",
        "- `results/fund_etf_switch/latest_signal.csv`：最新 T 日 x 与操作建议",
    ]
    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Wrote", OUT_DIR / "summary.md", "lines:", len(lines))


if __name__ == "__main__":
    main()
