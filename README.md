# 指数比值轮动策略回测

独立于 `~/MyPrivate/invest` 的监控脚本，只做**离线研究回测**，不发邮件、不交易、不改监控脚本的任何文件。

核心规则：

```
x = 信号分子指数收盘 / 信号分母指数收盘
x < low   -> 全仓 assets.low 对应的 ETF
x > high  -> 全仓 assets.high 对应的 ETF
low ~ high 之间 -> 保持上一仓位不变
```

换指数、换 ETF、调阈值只改 `strategies/*.yaml`，不用改代码。

完整的数据拉取、缓存、回测计算口径与新增策略流程见 [`docs/DATA_AND_BACKTEST.md`](docs/DATA_AND_BACKTEST.md)。

## 安装

```bash
cd ~/MyPrivate/invest/invest-backtest
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 使用

### 1. 单策略回测（当前规则 + 基准对比）

```bash
.venv/bin/python -m backtest run strategies/cyb_dividend.yaml
```

输出到 `results/cyb_dividend/`：

| 文件 | 内容 |
|---|---|
| `summary.md` | 数据覆盖、规则说明、策略 vs 基准指标表、初始仓位敏感性 |
| `summary.csv` | 同上指标（原始数值） |
| `initial_sensitivity.csv` | 初始仓位 cash / low / high 三种情况的指标 |
| `nav.csv` | 策略与三个基准的每日净值 |
| `trades.csv` | 每次换仓的日期、信号日、方向、换手、手续费金额与占比 |
| `report.html` | QuantStats HTML 报告（策略 vs 50/50 日再平衡） |

常用参数：

```bash
.venv/bin/python -m backtest run strategies/cyb_dividend.yaml --no-html
.venv/bin/python -m backtest run strategies/cyb_dividend.yaml --refresh   # 强制重新下载行情
```

### 2. 阈值网格扫描

```bash
.venv/bin/python -m backtest scan strategies/cyb_dividend.yaml
```

输出到 `results/cyb_dividend/`：

- `scan.csv`：所有 `low × high` 组合的全样本指标；配置了 `scan.oos_split` 时还有 `is_*`（样本内）和 `oos_*`（样本外）指标。
- `heatmaps/*.png`：全样本/样本内/样本外的年化收益、夏普、最大回撤热力图。
- 终端打印基线阈值表现，以及按样本内夏普排序的 Top 10（含对应样本外表现）。

> 选参数时不要只看全样本最高点：先看热力图是否有连续的参数平台区，再看按样本内选出的参数在样本外是否仍然有效。

### 3. 策略审计（独立复现 + 统计检验）

```bash
.venv/bin/python -m backtest audit strategies/cyb_dividend.yaml
```

输出到 `results/cyb_dividend/`：

- `audit.md` / `audit.json`：独立区间复现误差、PSR、DSR、PBO（CSCV）、块自助法 95% 置信区间、参数网格前列与基线排名。
- 当前策略审计结论见 [`docs/STRATEGY_AUDIT.md`](docs/STRATEGY_AUDIT.md)。

## 配置说明（`strategies/*.yaml`）

```yaml
name: cyb_dividend              # 输出目录名
x:
  kind: ratio                   # 当前支持 ratio：分子/分母
  numerator: "399006"           # 信号分子指数代码（不复权）
  denominator: "H30269"         # 信号分母指数代码（不复权）
thresholds:
  low: 0.19
  high: 0.34
assets:
  low: "159915"                 # x < low 时全仓持有
  high: "512890"                # x > high 时全仓持有
initial_position: cash         # cash | low | high
initial_capital: 20000         # 起始资金（元）
fees:
  commission_rate: 0.0002354   # 佣金率：万分之 2.354
  min_commission: 5            # 单笔最低佣金（元）
execution:
  price: open                   # open 次日开盘成交 | close 次日收盘成交
  lag: 1                        # 收盘出信号后第几个交易日执行
data:
  start: null                   # 可选 YYYY-MM-DD
  end: null
scan:
  low: [0.15, ..., 0.23]
  high: [0.28, ..., 0.40]
  oos_split: "2023-01-01"       # 样本外起点；null 则不做拆分
```

### 关键口径

- **信号与收益分开取数**：信号分子/分母指数用不复权价（`fqt=0`）；持有 ETF 收益用**后复权价**（`fqt=2`，含分红再投口径），避免低估红利低波的实际收益。
- **成交时序**：T 日收盘算 x，`lag=1` 表示 T+1 交易日执行；`price: open` 按次日开盘价换仓，`price: close` 按次日收盘价换仓。两者都按“先算旧持仓到成交时点的收益，再调仓扣成本”的顺序计算。
- **观望区间**：`low <= x <= high` 时保持上一仓位；`initial_position` 决定第一个信号前持有什么，`run` 会同时输出三种初始仓位的敏感性。
- **手续费**：按成交金额 × `fees.commission_rate` 与 `fees.min_commission` 取大值，买卖每条腿分别收取。低侧↔高侧切换是卖出 + 买入两条腿（`turnover=2`，各扣一次最低佣金），现金↔ETF 是单条腿（`turnover=1`）。起始资金 `initial_capital=20000` 时，2 万 × 万分之 2.354 = 4.708 元 < 5 元，因此初期按最低 5 元收；资金增长到约 21240 元以上才按费率收。调大/调小 `initial_capital` 会改变最低佣金占净值比例（不影响按费率计算时的比例成本）。
- **数据来源**：优先东方财富日线接口（`push2his.eastmoney.com`），东财失败时沪深代码回退腾讯日线接口、`2.` 市场不复权指数（如 `H30269`）回退中证指数官网接口（仅追加缓存中缺失的新交易日）；缓存在 `data/cache/`，当天有效，`--refresh` 强制重抓；`data/cache/secids.json` 记录纯代码到 secid 的解析，带市场前缀的代码（如 `1.000688`）直接使用。
- **样本区间**：取所有信号指数和 ETF 共同有数据的交易日。当前示例受高侧 ETF `512890` 上市时间限制，样本为 **2019-01-18 ~ 2026-12-23（1921 个交易日）**；`data.start` 早于共同起点会直接报错并列出各标的覆盖范围。若想回测更长历史，换更早上市的 ETF 或另加指数代理。
- **未计入**：滑点、印花税（ETF 无）、现金收益、最小交易单位/整手限制、ETF 折溢价、大额资金冲击、佣金按分取整。

## 换研究标的

例如改成“沪深300 / 中证500”：

1. 复制一份 `strategies/cyb_dividend.yaml` 改名。
2. 修改 `name`、`x.numerator`、`x.denominator`、`assets.low`、`assets.high`、阈值和 `scan` 网格。
3. 运行 `run` 和 `scan`，输出会写到 `results/<新 name>/`。

## 探索实验

- `experiments/explore.py`：16 组指数比值 × 对应 ETF 的样本内/样本外扫描
- `experiments/etf_swap.py`：固定 x，比较不同低侧/高侧 ETF（含科创板）
- `experiments/gold_ratios.py`：黄金/白银、黄金/原油、标普500/黄金的固定阈值与 10 年滚动分位阈值扫描
- `experiments/fund_etf_switch.py`：场外红利基金一次性过渡到场内 ETF 轮动（含 T+1/T+2/T+3 资金在途延迟敏感性）
- `experiments/FINDINGS.md`：指数/ETF 探索结论与结果表
- `experiments/GOLD_RATIOS.md`：黄金比价轮动研究结论与结果表
- 输出在 `experiments/output/` 与 `results/`

```bash
.venv/bin/python -m experiments.explore
.venv/bin/python -m experiments.etf_swap
.venv/bin/python -m experiments.gold_ratios
.venv/bin/python -m experiments.fund_etf_switch
.venv/bin/python -m experiments.fund_etf_switch_report
```

代码结构：

```
backtest/
├── data.py         # 东方财富日线抓取 + 缓存 + 面板对齐
├── signals.py      # x 计算与阈值状态机
├── engine.py       # 日频调仓、成交时序、成本
├── transition.py   # 场外基金 -> 场内 ETF 一次性过渡混合回测
├── benchmarks.py   # 买入持有 / 50/50 基准
├── metrics.py      # 指标与区间切片
├── report.py       # run 命令与 QuantStats 报告
├── scan.py         # 阈值网格、样本内外、热力图
├── audit.py        # 独立区间复现、PSR/DSR/PBO、块自助法审计
├── config.py       # 配置校验
└── cli.py          # 命令行入口
tests/              # 合成行情单测（状态机、成交时序、成本、审计）
strategies/         # 策略 YAML
```

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```
