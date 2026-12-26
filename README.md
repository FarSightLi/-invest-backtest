# 回测程序：场内 ETF / 场外基金两套并列套件

独立于 `~/MyPrivate/invest` 的离线研究回测程序。程序只负责拉取数据、执行回测并输出机器可读的原始结果（CSV / JSON / YAML），不生成策略结论、评分、选优或操作建议；分析和结论由 AI 或人工读取结果文件后完成。

两套并列套件共享公共基础设施：

```
backtest/
├── common/
│   ├── market_data.py   # 指数/ETF 行情抓取、缓存、面板对齐
│   ├── fund_data.py     # 场外基金复权净值、F10 费率抓取与缓存
│   ├── valuation_data.py# 沪深300 PE-TTM / 10年期国债收益率抓取与缓存
│   ├── calendar.py      # 交易日历与场外净值对齐（ffill）
│   ├── metrics.py       # 通用指标与区间切片
│   ├── result.py        # 统一 BacktestResult 与交易明细列
│   ├── output.py        # 统一输出契约
│   └── constants.py     # 通用常量
├── etf/                 # 场内 ETF 回测套件
│   ├── config.py        # ETF 策略 YAML 校验
│   ├── signals.py       # x = 分子/分母 与阈值状态机
│   ├── engine.py        # T 日收盘信号，T+lag 开盘/收盘调仓
│   ├── benchmarks.py    # 买入持有与 50/50 日再平衡基准
│   ├── runner.py        # etf run
│   ├── scan.py          # 阈值网格扫描与热力图
│   └── audit.py         # 独立复现、PSR/DSR/PBO、块自助法
├── fund/                # 场外基金回测套件
│   ├── config.py        # 基金批量 YAML 校验
│   ├── signals.py       # S1~S8 净值时间序列信号与状态机
│   ├── fees.py          # 申购折扣与分档赎回费
│   ├── engine.py        # T 日信号，T+1 净值成交
│   ├── metrics.py       # 基金交易/胜率指标
│   └── runner.py        # fund run 批量回测
└── cli.py               # 统一命令行入口
strategies/etf/          # ETF 策略 YAML
strategies/fund/         # 场外基金批量回测 YAML
experiments/             # 跨套件实验与探索脚本（只输出原始结果）
tests/                   # 合成行情单测
```

## 安装

```bash
cd ~/MyPrivate/invest/invest-backtest
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 使用

### 1. 场内 ETF 套件

```bash
# 单策略回测（输出标准原始结果）
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml

# 阈值网格扫描（全样本 + IS/OOS + 热力图）
.venv/bin/python -m backtest etf scan strategies/etf/cyb_dividend.yaml

# 参数稳定性与统计审计
.venv/bin/python -m backtest etf audit strategies/etf/cyb_dividend.yaml
```

旧入口 `python -m backtest run/scan/audit ...` 保留兼容，等价于 `etf` 套件。

常用参数：

```bash
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --no-html
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --refresh
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --output-dir results/custom
```

ETF 口径：

- 信号指数用不复权价（`fqt=0`），ETF 收益用后复权价（`fqt=2`）。
- T 日收盘算信号，`lag=1` 最早 T+1 执行；`price: open` 次日开盘成交，`price: close` 次日收盘成交。
- 佣金按成交金额 × `fees.commission_rate` 与 `fees.min_commission` 取大值，买卖每条腿分别收取；现金收益由 `fees.cash_annual` 控制（默认 0）。
- `low <= x <= high` 保持上一仓位。

配置示例：`strategies/etf/cyb_dividend.yaml`。

### 2. 场外基金套件

```bash
# 按 YAML 批量回测（多基金 × 多信号 × 多窗口）
.venv/bin/python -m backtest fund run strategies/fund/fund_signals_v2.yaml
.venv/bin/python -m backtest fund run strategies/fund/dividend_funds.yaml
.venv/bin/python -m backtest fund run strategies/fund/csi300_valuation.yaml
```

YAML 配置示例：

```yaml
name: fund_signals_v2
funds: ["166005", "001475", "004877", "017964"]
peer: "012761"                 # S7 相对红利分位使用的 peer 基金
initial_position: fund         # fund | cash
fees:
  cash_annual: 0.015           # 空仓现金年化收益
  subscription_discount: 0.1   # 可选：按原费率 1 折（银行渠道）；不填沿用 F10 优惠费率
execution:
  lag: 1                       # 当前只支持 1（T 日收盘信号，T+1 净值成交）
strategies:
  - id: S5
    kind: zscore
    label: "S5 Z-Score N=60"
    params: {N: 60}
  - id: S7
    kind: rel_percentile
    label: "S7 红利相对分位 250日"
    params: {window: 250}
windows:
  - {label: 全周期, start: null, end: null}
  - {label: 信号有效起, start: auto, end: null}
```

支持的信号类型：`ma_dev`、`trailing_stop`、`ma_ratio`、`bond_circuit`、`zscore`、`sharpe_momentum`、`rel_percentile`、`donchian`、`pe_percentile`、`erp_percentile`。所有信号只使用 T 日及之前数据；T 日收盘出信号，T+1 交易日按复权净值成交（旧持仓先计 T+1 当日收益）。

- `pe_percentile`：沪深300 PE-TTM 滚动分位，`v<0.25` 买、`v>0.75` 卖、中间保持（官网 PE-TTM 数据自 2011-06-28 起）。
- `erp_percentile`：`ERP = 1/PE-TTM - 10年期国债收益率` 的滚动分位，`q>0.8` 买、`q<0.2` 卖、中间保持。
- `windows.start: auto` 表示每次运行从该策略第一个有效信号点开始；配置 `peer` 时非估值策略截取与 peer 的共同区间，`pe_percentile` / `erp_percentile` 估值策略保留基金完整历史。

基金费用口径：

- 净值使用分红再投的复权单位净值；缺失交易日按交易日历沿用上一净值（ffill）。
- 申购费按外扣法：费用 = 金额 × 费率 / (1 + 费率)；`subscription_discount: 0.1` 表示按基金合同原申购费率 1 折。
- 赎回费按持有自然日分档；持有 `<7` 自然日强制 1.5% 惩罚性赎回费。
- 5 元最低佣金只适用于场内 ETF，不适用于场外基金申赎。

### 3. 统一输出契约

单次 ETF 回测、基金批量回测中的每一次运行，都使用相同输出文件：

| 文件 | 内容 |
|---|---|
| `metrics.json` | `meta`、策略指标、`benchmarks` 指标 |
| `nav.csv` | 逐日 `nav`、`return`、`drawdown`、`position`，以及基准净值列 |
| `positions.csv` | 逐日 `position` |
| `trades.csv` | 统一交易列：`date/signal_date/from/to/price/x/turnover/cost_amount/cost_pct/holding_days/redeem_rate/penalty_7d/buy_rate`，可含额外列 |
| `config.yaml` | 本次运行配置快照 |
| `data_coverage.json` | 数据覆盖区间与来源信息 |
| `latest_signal.csv` | 最新交易日信号、当前仓位与下一交易日目标 |

批量运行额外输出：

| 文件 | 内容 |
|---|---|
| `runs/<run_id>/` | 每次运行按上述契约保存完整结果 |
| `runs.csv` | 所有运行元信息、策略指标、基准指标展平明细 |
| `latest_signals.csv` | 所有运行的最新信号汇总 |
| `funds.csv` | 参与回测基金的基础信息 |
| `config.yaml` / `run_meta.json` | 批次配置快照与计数 |

ETF 的 `etf scan` 另输出 `scan.csv`、`heatmaps/*.png`；`etf audit` 输出 `audit.json` 与 `audit_grid.csv`。

### 4. 跨套件实验

实验脚本只产出原始 CSV / JSON 与每次运行的标准目录，不做硬编码结论：

- `experiments/explore.py`：多指数比值 × ETF 样本内/样本外探索
- `experiments/etf_swap.py`：固定 x 下不同 ETF 对照
- `experiments/gold_ratios.py`：黄金相关比价轮动研究
- `experiments/fund_etf_switch.py`：场外红利基金一次性过渡到场内 ETF 轮动（含 T+1/T+2/T+3 资金在途延迟敏感性）

```bash
.venv/bin/python -m experiments.explore
.venv/bin/python -m experiments.etf_swap
.venv/bin/python -m experiments.gold_ratios
.venv/bin/python -m experiments.fund_etf_switch
```

`experiments/fund_etf_switch.py` 输出到 `results/fund_etf_switch/`：`all_runs.csv`、`first_triggers.csv`、`transition_trades.csv`、`correlations.csv`、`latest_signal.csv`，以及 `runs/<run_id>/` 标准结果目录。

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 文档

- [`docs/DATA_AND_BACKTEST.md`](docs/DATA_AND_BACKTEST.md)：数据拉取、缓存、两套回测口径与输出契约
- [`docs/STRATEGY_AUDIT.md`](docs/STRATEGY_AUDIT.md)：ETF 策略审计记录
