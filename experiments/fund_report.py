"""根据 results/fund_signals/*.csv 生成可读的 Markdown 回测报告。"""

from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "fund_signals"


def pct(v, digits=1, sign=False):
    if pd.isna(v):
        return "—"
    fmt = f"{v * 100:+.{digits}f}%" if sign else f"{v * 100:.{digits}f}%"
    return fmt


def num(v, digits=2):
    return "—" if pd.isna(v) else f"{v:.{digits}f}"


def main():
    runs = pd.read_csv(OUT_DIR / "all_runs.csv", dtype={"code": str})
    ov = pd.read_csv(OUT_DIR / "overview.csv", dtype={"code": str})
    info = pd.read_csv(OUT_DIR / "fund_info.csv", dtype={"code": str})
    full = runs[runs["window"] == "全周期"]
    may = runs[runs["window"] == "2026-05-01至今"]

    lines = [
        "# 场外基金二元信号回测与对比分析",
        "",
        "## 一、数据与方法口径",
        "",
        "- **复权净值**：天天基金单位净值 + 累计净值差额（每份现金分红）重建分红再投复权单位净值；与 `equityReturn` 逐日核验一致（误差 ≤ 0.01%），并用新浪财经补齐最新 T 日净值；`968075` 为累积份额，单位净值即复权净值。",
        "- **成交时序**：T 日收盘计算信号，T+1 交易日净值成交（旧持仓先计 T+1 当日收益，再于 T+1 收盘换仓，无未来函数）。起始默认满仓基金，与买入并持有同起点同日期。",
        "- **费用**：按天天基金实际优惠申购费率（外扣法 `金额×费率/(1+费率)`）与分档赎回费扣除；持有 <7 自然日强制 1.5% 惩罚性赎回费。空仓按年化 1.5% 货币基金日复利计息。",
        "- **指标**：年化/累计收益、最大回撤、夏普（日收益均值/标准差×√252，无风险利率按 0，现金收益已计入净值）、胜率（波段胜率 = 完整买卖波段正收益占比；日胜率 = 日收益为正占比）、年均交易次数（每次买入或卖出各计 1 次）、7 天罚没次数。",
        "- **策略筛选**：全周期 7（债券 2）套参数中，优先选「0 次 7 天罚没 + 年均交易 ≤ 6 次 + 至少 2 次交易」中综合评分最高者；评分 = 超额年化 + 0.2×回撤改善 + 0.1×夏普改善 − 换手/罚没惩罚。",
        "- **双时间窗**：全周期（各基金可用历史）与 2026-05-01 至今 / 2026-06-01 至今；指标计算均用全历史预热均线，避免窗口起点指标缺失。",
        "",
        "## 二、待核对补充代码的名称与股债属性",
        "",
        "| 代码 | 名称 | 基金类型 | 归入类别 | 数据区间 |",
        "|---|---|---|---|---|",
    ]
    mapping = {
        "017964": "E组（主动偏股）",
        "003026": "E组（灵活配置，低波）",
        "019364": "A组（纯债/固收，定开债）",
    }
    for code in ["017964", "003026", "019364"]:
        row = info[info["code"] == code].iloc[0]
        lines.append(
            f"| {code} | {row['name']} | {row['fund_type']} | {mapping[code]} | {row['start']} ~ {row['end']} |"
        )
    lines += [
        "",
        "## 三、总览汇总表（每只基金最优无罚没方案 vs 买入并持有）",
        "",
        "| 组 | 代码 | 名称 | 最优信号及参数 | 全周期年化(策略/死拿) | 全周期最大回撤(策略/死拿) | 夏普(策略/死拿) | 波段胜率/日胜率 | 年均交易 | 7天罚没 | 2026-05至今累计(策略/死拿) | 2026-06至今累计(策略/死拿) |",
        "|---|---|---|---|---|---|---|---|---:|---:|---|---|",
    ]
    for _, r in ov.iterrows():
        lines.append(
            f"| {r['group'].split('-')[0]} | {r['code']} | {r['name']} | {r['best_strategy']} | "
            f"{pct(r['full_cagr'], 1, True)} / {pct(r['full_bh_cagr'], 1, True)} | "
            f"{pct(r['full_mdd'], 1)} / {pct(r['full_bh_mdd'], 1)} | "
            f"{num(r['full_sharpe'])} / {num(r['full_bh_sharpe'])} | "
            f"{pct(r['full_trade_win'], 0)} / {pct(r['full_daily_win'], 0)} | "
            f"{num(r['annual_trades'], 1)} | {int(r['penalty_trades'])} | "
            f"{pct(r['may_total'], 1, True)} / {pct(r['may_bh_total'], 1, True)} ({pct(r['may_excess'], 1, True)}) | "
            f"{pct(r['jun_total'], 1, True)} / {pct(r['jun_bh_total'], 1, True)} ({pct(r['jun_excess'], 1, True)}) |"
        )

    lines += [
        "",
        "## 四、当前最新交易日（T 日）信号状态与指令",
        "",
        "T 日 = 各基金最新已公布净值日（多数 2026-12-24，QDII 为 2026-12-23，019364 为 2026-12-18）。"
        "「当前仓位」指 T 日收盘实际仓位；指令在 T+1 交易日净值执行。",
        "",
        "| 组 | 代码 | 名称 | 参考信号 | T日 x | 阈值(买/卖) | 指令 | T日实际仓位 | T+1目标 |",
        "|---|---|---|---|---:|---|---|---|---|",
    ]
    for _, r in ov.iterrows():
        lines.append(
            f"| {r['group'].split('-')[0]} | {r['code']} | {r['name']} | 推荐：{r['best_strategy']} | "
            f"{r['latest_x']:+.4f} | {r['buy_above']:+.3f} / {r['sell_below']:+.3f} | {r['latest_action']} | "
            f"{'满仓' if r['current_position'] == 'fund' else '空仓'} | "
            f"{'满仓' if r['latest_target'] == 'fund' else '空仓'} |"
        )

    # 017960 重点策略 S2 与 D/E/C 组 S1 参数对照
    lines += ["", "### 重点策略当前信号明细（B组 S2；D/E/C组 S1 与 S3）", "",
              "| 代码 | 名称 | 策略 | T日 x | 买入阈值 | 卖出阈值 | 指令 | 当前仓位 |",
              "|---|---|---|---:|---:|---:|---|---|"]
    focus_codes = ["017960", "012761", "021561", "014414", "001475", "011020", "007817",
                   "001164", "016605", "001664", "011369", "004877", "968075"]
    for _, r in full[full["code"].isin(focus_codes)].iterrows():
        if r["strategy_id"] not in {"S1", "S2"}:
            continue
        cur = "满仓" if r["current_position"] == "fund" else "空仓"
        lines.append(
            f"| {r['code']} | {r['name']} | {r['strategy']} | {r['latest_x']:+.4f} | "
            f"{r['buy_above']:+.3f} | {r['sell_below']:+.3f} | {r['latest_action']} | {cur} |"
        )

    lines += ["", "## 五、全参数明细（全周期 vs 2026-05-01 至今）", "",
              "| 组 | 代码 | 策略 | 全周期超额年化 | 全周期最大回撤(策略/死拿) | 年均交易 | 7天罚没 | 2026-05超额 | 2026-05罚没 |",
              "|---|---|---|---:|---|---:|---:|---:|---:|"]
    m_idx = may.set_index(["code", "strategy"])
    for _, r in full.iterrows():
        mr = m_idx.loc[(r["code"], r["strategy"])]
        lines.append(
            f"| {r['group'].split('-')[0]} | {r['code']} | {r['strategy']} | "
            f"{pct(r['excess_cagr'], 1, True)} | {pct(r['strat_max_drawdown'], 1)} / {pct(r['bh_max_drawdown'], 1)} | "
            f"{num(r['strat_annual_trades'], 1)} | {int(r['strat_penalty_trades'])} | "
            f"{pct(mr['excess_total_return'], 1, True)} | {int(mr['strat_penalty_trades'])} |"
        )

    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Wrote", OUT_DIR / "summary.md", "lines:", len(lines))


if __name__ == "__main__":
    main()
