"""生成 results/fund_signals_v2/summary.md（S5~S8 新信号对比报告）。"""

from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "fund_signals_v2"


def pct(v, digits=1, sign=False):
    if pd.isna(v):
        return "—"
    return f"{v * 100:+.{digits}f}%" if sign else f"{v * 100:.{digits}f}%"


def num(v, digits=2):
    return "—" if pd.isna(v) else f"{v:.{digits}f}"


def main():
    r = pd.read_csv(OUT_DIR / "all_runs.csv", dtype={"code": str})
    ov = pd.read_csv(OUT_DIR / "overview.csv", dtype={"code": str})
    full = r[r["window"] == "全周期"].copy()
    may = r[r["window"] == "2026-05-01至今"].set_index(["code", "strategy"])
    jun = r[r["window"] == "2026-06-01至今"].set_index(["code", "strategy"])

    lines = [
        "# 场外基金新信号 S5~S8 回测与对比（8 只重点基金）",
        "",
        "## 一、口径（与上一轮完全一致）",
        "",
        "- **数据/时序**：分红再投复权单位净值；T 日收盘出信号 → T+1 交易日净值成交（旧持仓先计 T+1 当日收益）；空仓按年化 1.5% 货币基金日复利计息；期初满仓与死拿同起点。",
        "- **费用**：按天天基金优惠申购费率（外扣法）与分档赎回费扣除，持有 <7 自然日强制 1.5% 罚没；S7 切换至 `012761` 时双边申赎费按各自费率扣，持有期间计 `012761` 净值收益（不计货基利息）。",
        "- **过滤**：仅接受「0 次 7 天罚没 且 年均交易 ≤6 次 且 至少 2 次交易」的方案；评分沿用上一轮 `score_clean`。",
        "- **共同区间**：为让 S7（需 `012761` 净值）与所有策略/死拿严格同区间对比，8 只基金全部统一截取 `max(基金起始日, 2021-11-15)` ~ `min(基金截止日, 012761 截止日)`；`004877` 截止 2026-12-24，其余 2026-12-25。",
        "- **指标**：夏普按无风险利率 0（现金收益已计入净值）；波段胜率 = 完整买卖波段正收益占比；日胜率 = 策略日收益为正占比。",
        "",
        "### 四套新信号定义（完全按题设公式实现）",
        "",
        "| 编号 | 公式 / 指标 x | 参数 | 买入（全仓持有） | 卖出（切现金） | 中间 |",
        "|---|---|---|---|---|---|",
        "| S5 波动率自适应 Z-Score | `x = (复权净值 - MA_N) / STD_N(复权净值)` | N=60, 120 | `x > +0.8` | `x < -0.8` | 保持不动 |",
        "| S6 风险调整动量 | `x = (净值_t / 净值_{t-N} - 1) / STD(过去N日日收益率)` | N=40, 60 | `x > +0.3` | `x < -0.3` | 保持不动 |",
        "| S7 相对红利分位轮动 | `ratio = 本基金复权净值 / 012761复权净值`；`p = ratio` 过去 250 交易日滚动分位 | 250日 | `p < 0.2` 持有本基金 | `p > 0.8` 全仓切 `012761` | 保持不动 |",
        "| S8 唐奇安突破 | `H = 过去 N_in 日最高净值`、`L = 过去 N_out 日最低净值`（均不含 T 日）；表内 x 为通道位置 `(净值-L)/(H-L)` | (40,20), (60,30) | `净值 > H`（x>1） | `净值 < L`（x<0） | 保持不动 |",
        "",
        "> 说明：S5 的 `STD_N` 按题设为复权净值水平的标准差，S6 的分母为日收益率标准差（未乘 `√N`），因此二者在 ±0.8 / ±0.3 阈值下触发频繁，多数方案会被「年均 ≤6 次、0 罚没」过滤；下表仍完整列出其原始结果。",
        "",
        "## 二、核心回答：上一轮全跑输的 4 只，新信号有没有救活？",
        "",
        "| 代码 | 名称 | 结论 | 死拿全周期年化 / 夏普 | 上一轮最优超额年化 | 新信号最优（合格） | 全周期超额 / 回撤改善 | 2026-05至今超额 | 年均交易 / 罚没 |",
        "|---|---|---|---|---|---|---|---|---:|",
    ]
    verdict = {
        "166005": "**接近救活/基本打平**：S7 红利轮动全周期 +6.5% vs 死拿 +6.6%（-0.1pp，基本持平），较上一轮最优 -8.1pp 大幅修复；回撤 -22.8% vs -31.4%，2026-05 至今 +8.7pp 超额。严格说仍未跑赢死拿。",
        "001475": "**救活（勉强）**：S5 Z-Score N=120 全周期超额由负转正（+3.3pp），回撤 -38.0% vs -54.4%，2026-05 至今 +10.3pp；S7 近两月 +16.6pp 但全周期仍 -2.3pp。",
        "004877": "**救活**：S7 红利轮动是首个全周期跑赢死拿的方案（+7.8% vs -0.4%，超额 +8.2pp），夏普 0.57 vs 0.04；最大回撤仍 -34.7%（早期深跌发生在首次轮动前）。",
        "017964": "**没救活**：7 套新信号全周期 0/7 跑赢死拿（最好 S7 -7.0pp，上一轮最优 -6.7pp，死拿 +16.6%/夏普 1.00）；S7 仅在 2026-05 至今 +11.6pp，无法弥补早期离场。",
    }
    for code in ["166005", "001475", "004877", "017964"]:
        o = ov[ov["code"] == code].iloc[0]
        lines.append(
            f"| {code} | {o['name']} | {verdict[code]} | "
            f"{pct(o['full_bh_cagr'], 1, True)} / {num(o['full_bh_sharpe'])} | "
            f"{pct(o['prev_excess_cagr'], 1, True)} | {o['best_new_strategy']} | "
            f"{pct(o['full_excess_cagr'], 1, True)} / {pct(o['full_mdd'] - o['full_bh_mdd'], 1, True)} | "
            f"{pct(o['may_excess'], 1, True)} | {num(o['annual_trades'], 1)} / {int(o['penalty_trades'])} |"
        )
    lines += [
        "",
        "**小结**：按「全周期严格跑赢死拿」口径，4 只里 **2 只救活（001475、004877）**，`166005` **基本打平死拿（-0.1pp，半救活）**，`017964` **没救活**；若口径放宽为「不再显著跑输 + 回撤改善 + 2026 年中后能避险」，则 `166005` 可算救活。",
        "- 救活路径不同：`001475` 靠慢速 Z-Score（S5 N=120，1.4 次/年）低位止损/高位回归；`004877`、`166005` 靠相对红利强弱轮动（S7，1.6~2.7 次/年）在本基金弱于红利时换入红利。",
        "- `017964` 死拿本身趋势强、夏普高（+16.6%/夏普 1.00），任何离场信号都会踏空主升段；`166005` 死拿年化仅 +6.6%，S7 能把上一轮 -8.1pp 的跑输修复到打平并显著降回撤，已具备实盘替代价值。",
        "",
        "## 三、总览汇总表（8 只基金：新信号最优合格方案 vs 上一轮最优 vs 死拿）",
        "",
        "|组|代码|名称|新信号最优(合格)|全周期年化(新/死拿)|全周期最大回撤(新/死拿)|夏普(新/死拿)|波段/日胜率|年均交易|7天罚没|2026-05至今累计(新/死拿，超额)|2026-06至今累计(新/死拿，超额)|上一轮最优(全周期超额/2026-05超额)|",
        "|---|---|---|---|---|---|---|---|---:|---:|---|---|---|",
    ]
    for _, o in ov.iterrows():
        lines.append(
            f"|{'跑输' if o['bucket']=='上一轮跑输' else '有效'}| {o['code']} | {o['name']} | {o['best_new_strategy']} | "
            f"{pct(o['full_cagr'], 1, True)} / {pct(o['full_bh_cagr'], 1, True)} | "
            f"{pct(o['full_mdd'], 1)} / {pct(o['full_bh_mdd'], 1)} | "
            f"{num(o['full_sharpe'])} / {num(o['full_bh_sharpe'])} | "
            f"{pct(o['full_trade_win'], 0)} / {pct(o['full_daily_win'], 0)} | "
            f"{num(o['annual_trades'], 1)} | {int(o['penalty_trades'])} | "
            f"{pct(o['may_total'], 1, True)} / {pct(o['may_bh_total'], 1, True)} ({pct(o['may_excess'], 1, True)}) | "
            f"{pct(o['jun_total'], 1, True)} / {pct(o['jun_bh_total'], 1, True)} ({pct(o['jun_excess'], 1, True)}) | "
            f"{o['prev_strategy']}（{pct(o['prev_excess_cagr'], 1, True)} / {pct(o['prev_may_excess'], 1, True)}） |"
        )

    lines += [
        "",
        "## 四、最新 T 日信号 x 与指令（新信号最优 vs 上一轮最优）",
        "",
        "T 日＝共同区间最新交易日（多数 2026-12-25，`004877` 为 12-24）。x 含义：S5 为 Z-Score，S6 为风险调整动量，S7 为分位数 p，S8 为通道位置 `(净值-L)/(H-L)`；指令于 T+1 净值执行。",
        "",
        "| 代码 | 名称 | 参考信号 | T日 x | 买/卖阈值 | 指令 | T日实际仓位 |",
        "|---|---|---|---:|---|---|---|",
    ]
    for _, o in ov.iterrows():
        pos = {"fund": "满仓", "peer": "红利012761", "cash": "空仓"}.get(o["current_position"], o["current_position"])
        lines.append(
            f"| {o['code']} | {o['name']} | 新最优：{o['best_new_strategy']} | {o['latest_x']:+.4f} | "
            f"{o['buy_above']:+.3f} / {o['sell_below']:+.3f} | {o['latest_action']} | {pos} |"
        )
    for _, o in ov.iterrows():
        pr = full[(full["code"] == o["code"]) & (full["strategy_id"] == "PREV")].iloc[0]
        pos = {"fund": "满仓", "peer": "红利012761", "cash": "空仓"}.get(pr["current_position"], pr["current_position"])
        lines.append(
            f"| {o['code']} | {o['name']} | {pr['strategy']} | {pr['latest_x']:+.4f} | "
            f"{pr['buy_above']:+.3f} / {pr['sell_below']:+.3f} | {pr['latest_action']} | {pos} |"
        )

    lines += [
        "",
        "## 五、全参数明细（全周期；2026-05 至今超额与 7 天罚没）",
        "",
        "|组|代码|策略|全周期年化(策略/死拿)|全周期最大回撤(策略/死拿)|夏普(策略/死拿)|超额年化|2026-05超额|年均交易|7天罚没|合格|T日x|T日指令|",
        "|---|---|---|---|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for _, row in full.iterrows():
        mr = may.loc[(row["code"], row["strategy"])]
        lines.append(
            f"|{'跑输' if row['bucket']=='上一轮跑输' else '有效'}| {row['code']} | {row['strategy']} | "
            f"{pct(row['strat_cagr'], 1, True)} / {pct(row['bh_cagr'], 1, True)} | "
            f"{pct(row['strat_max_drawdown'], 1)} / {pct(row['bh_max_drawdown'], 1)} | "
            f"{num(row['strat_sharpe'])} / {num(row['bh_sharpe'])} | "
            f"{pct(row['excess_cagr'], 1, True)} | {pct(mr['excess_total_return'], 1, True)} | "
            f"{num(row['strat_annual_trades'], 1)} | {int(row['strat_penalty_trades'])} | "
            f"{'是' if row['eligible'] else '否'} | {row['latest_x']:+.4f} | {row['latest_action']} |"
        )

    lines += [
        "",
        "## 六、四套新信号总体评价",
        "",
        "- **S8 唐奇安突破（最实用）**：在上一轮有效的高波基上表现最好，`011369` S8(40,20) 全周期年化 +21.3% vs 死拿 +5.6%（超额 +15.6pp，MDD -28.5% vs -65.4%，2026-05 至今 +73.6pp，4.5 次/年、0 罚没），超过上一轮最优；`007817` S8(60,30) 2026-05 至今 +59.8pp（高于上一轮 +45.0pp），但全周期超额 +3.7pp 略逊上一轮。对 `166005` 回撤改善有限（-30.3% vs -31.4%），收益仍 -7.1pp。",
        "- **S5 Z-Score（慢速版可用，快速版换手过高）**：N=120 在 `001475` 上救活（+3.3pp 超额，1.4 次/年）并在 `011369`（+8.7pp）、`014414`（+1.5pp）跑赢；N=60 在 `011369`/`007817`/`001664` 均跑赢，但 `011369`、`014414`、`166005` 的 N=60 各触发 1 次 7 天罚没而被排除。",
        "- **S7 红利相对分位轮动（近两年避险最稳）**：2026-05/06 至今对 4 只上一轮跑输基金**全部给出正超额**（+2.8pp~+16.6pp），并在 `004877` 上实现全周期救活（+8.2pp）、在 `166005` 上从 -8.1pp 修复到 -0.1pp 基本打平；年均仅 0.4~2.7 次、几乎无 7 天罚没。但它是均值回归/相对强弱逻辑，对趋势最强的 `011369`（全周期 -13.4pp）、`007817`（-7.8pp）会过早换出，不宜作为主升段标的的长期择时。",
        "- **S6 夏普动量（按题设口径基本不可用）**：分母为日收益率标准差、未做 `√N` 缩放，数值普遍在 ±5 以上，阈值 ±0.3 几乎每天处于买卖区；8 只基金全部触发 8~21 次 7 天罚没、年均 7~17 次交易，**无一套通过过滤**。即便不设过滤，全周期也多数跑输死拿，仅 `011369` N=60 超额 +4.9pp（含 13 次罚没）。",
        "",
        "### 与上一轮最优的综合取舍",
        "",
        "| 代码 | 建议沿用 | 理由 |",
        "|---|---|---|",
        "| 011369 | **S8 唐奇安(40,20)**（新） | 全周期 +14.8pp、2026-05 +71.3pp、回撤 -28.5%，全面优于上一轮 S3(10,30) |",
        "| 007817 | 上一轮 **S1 均线偏离 N=60**（主）+ S8(60,30)（年中避险） | 上一轮全周期 +7.4pp 仍最高；S8 在 2026-05 至今多赚 17pp |",
        "| 001664 | 上一轮 **S3 双均线(20,60)** | 全周期 +6.9pp / 1.4 次每年最优；S5 N=60 近两月 +28.3pp 可作辅助 |",
        "| 014414 | 上一轮 **S2 滚动止盈 M=120** | 全周期 +8.3pp、2026-05 +12.8pp，新信号未超过 |",
        "| 001475 | **S5 Z-Score N=120**（新） | 全周期超额由 -6.1pp 转 +3.3pp，2026-05 +10.3pp，1.4 次/年 0 罚没 |",
        "| 004877 | **S7 红利相对分位 250日**（新） | 全周期 +8.2pp 首次跑赢死拿，2026-05 +2.8pp，2.7 次/年 |",
        "| 166005 | **S7 红利相对分位 250日**（新） | 全周期从 -8.1pp 修复到 -0.1pp 基本打平，回撤 -22.8% vs -31.4%，2026-05 +8.7pp，1.6 次/年 |",
        "| 017964 | 死拿 | 7 套新信号全周期 0/7 跑赢，死拿 +16.6%/夏普 1.00 最优 |",
        "",
        "## 七、产物与复现",
        "",
        "- `results/fund_signals_v2/summary.md`：本报告",
        "- `results/fund_signals_v2/{all_runs,overview,latest_signals}.csv`：192 条回测明细与汇总",
        "- 复现：`.venv/bin/python -m experiments.fund_signals_v2 && .venv/bin/python -m experiments.fund_report_v2`；单测 `.venv/bin/python -m unittest discover -s tests -v`",
    ]
    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Wrote", OUT_DIR / "summary.md", "lines:", len(lines))


if __name__ == "__main__":
    main()
