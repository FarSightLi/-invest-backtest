# 数据拉取与回测计算说明

面向后续新增策略的回测文档。项目只做离线研究，不修改 `~/MyPrivate/invest` 的监控脚本和配置。程序只输出原始回测结果与机器可读状态，分析结论由 AI / 人工读取结果文件后完成。

## 1. 快速命令

```bash
cd ~/MyPrivate/invest/invest-backtest

# 场内 ETF 套件
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml
.venv/bin/python -m backtest etf scan strategies/etf/cyb_dividend.yaml
.venv/bin/python -m backtest etf audit strategies/etf/cyb_dividend.yaml

# 场外基金套件（YAML 驱动批量运行）
.venv/bin/python -m backtest fund run strategies/fund/fund_signals_v2.yaml
.venv/bin/python -m backtest fund run strategies/fund/dividend_funds.yaml
.venv/bin/python -m backtest fund run strategies/fund/csi300_valuation.yaml

# 强制重抓数据 / 自定义输出目录
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --refresh
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --output-dir results/custom

# 只需原始结果、不生成 QuantStats HTML
.venv/bin/python -m backtest etf run strategies/etf/cyb_dividend.yaml --no-html

# 跨套件实验
.venv/bin/python -m experiments.explore
.venv/bin/python -m experiments.etf_swap
.venv/bin/python -m experiments.gold_ratios
.venv/bin/python -m experiments.fund_etf_switch

# 测试
.venv/bin/python -m unittest discover -s tests -v
```

旧入口 `python -m backtest run/scan/audit ...` 作为 ETF 兼容别名保留。

## 2. 代码结构

| 模块 | 职责 |
|---|---|
| `backtest/common/market_data.py` | 指数/ETF 行情抓取、代码解析、缓存、面板对齐 |
| `backtest/common/fund_data.py` | 场外基金复权净值、F10 费率抓取与缓存 |
| `backtest/common/valuation_data.py` | 沪深300 PE-TTM、中国10年期国债收益率抓取与缓存 |
| `backtest/common/calendar.py` | 场外净值对齐到交易日历（ffill） |
| `backtest/common/metrics.py` | 通用指标与区间切片 |
| `backtest/common/result.py` | 统一 `BacktestResult(nav, returns, positions, trades, meta)` 与交易列 |
| `backtest/common/output.py` | 统一输出契约写文件与批量汇总展平 |
| `backtest/etf/config.py` | ETF 策略 YAML 校验 |
| `backtest/etf/signals.py` | `x` 计算与阈值状态机 |
| `backtest/etf/engine.py` | 日频净值计算、成交时序、成本、换仓记录 |
| `backtest/etf/benchmarks.py` | 买入持有与 50/50 基准 |
| `backtest/etf/runner.py` | `etf run` |
| `backtest/etf/scan.py` | 阈值网格、样本内外、热力图 |
| `backtest/etf/audit.py` | 独立复现、PSR/DSR/PBO、自助法 |
| `backtest/fund/config.py` | 基金批量 YAML 校验 |
| `backtest/fund/signals.py` | S1~S8 净值信号与状态机 |
| `backtest/fund/fees.py` | 申购折扣与分档赎回费 |
| `backtest/fund/engine.py` | 场外基金 T+1 净值成交引擎、买入持有结果 |
| `backtest/fund/metrics.py` | 基金交易/胜率指标 |
| `backtest/fund/runner.py` | `fund run` 批量运行 |
| `backtest/cli.py` | 统一命令行入口 |
| `strategies/etf/` | ETF 策略 YAML |
| `strategies/fund/` | 基金批量 YAML |
| `experiments/` | 跨套件实验与探索脚本（只输出原始结果） |

---

## 3. 行情数据（场内 ETF / 指数）

### 3.1 入口与口径

- `load_series(code, adjust, refresh=False)`：读取单个标的日线，返回以 `date` 为索引的 `open/close/high/low/volume`。
- `load_panel(cfg, refresh=False)`：按 ETF 策略配置读取两个信号指数和两只 ETF，返回对齐后的面板与覆盖信息。
- 默认口径：
  - 信号分子/分母指数：不复权（`adjust="none"`，东财 `fqt=0`）。
  - 持有 ETF：后复权（`adjust="hfq"`，东财 `fqt=2`），包含分红再投。
- `x.adjust` 可由配置覆盖，默认 `none`；`assets.adjust` 默认 `hfq`。

### 3.2 代码解析（secid）

`resolve_secid(code)` 规则：

1. 代码本身带市场前缀（如 `1.000688`、`0.399006`、`2.H30269`）时直接作为 secid 使用，不查表。
2. 纯代码走东方财富搜索接口解析，结果缓存在 `data/cache/secids.json`。
3. 同代码可能同时对应股票、指数、基金（如 `000688`），解析时优先 `Classify` 为 `Index` 或 `Fund` 的条目。

市场前缀：`1.` 上交所，`0.` 深交所，`2.` 中证/自定义指数（如 `2.H30269`）。

为避免重码解析错误，新标的建议在配置里直接写完整 secid，例如 `1.000688`、`1.000300`、`1.588000`。

### 3.3 数据源与回退

`fetch_kline(code, adjust)` 顺序：

1. **东方财富** `push2his.eastmoney.com/api/qt/stock/kline/get`，一次取全历史，`klt=101`（日线）、`fqt` 按复权方式。
2. 东方财富失败且 secid 市场为 `0`/`1` 时，回退**腾讯** `web.ifzq.gtimg.cn/appstock/app/fqkline/get`：
   - 代码转 `sh`/`sz` 前缀；
   - `none` 传空复权，`qfq`/`hfq` 传对应参数；
   - 每页最多 640 条，从 `2004-01-01` 起向当前日期分页合并；
   - 返回节点可能叫 `hfqday`/`qfqday`/`day`，按该顺序取。
3. 东方财富失败且 secid 市场为 `2.`、`adjust=none`（如 `H30269`）时，回退**中证指数官网** `csindex-home/perf/index-perf` 按年拉取日线；已有缓存时只追加比缓存最新日期更新的交易日。

K 线字段顺序统一解析为：`date, open, close, high, low, volume`。过滤掉任一价格非正的记录，按日期排序并去重。

### 3.4 缓存

行情缓存在 `data/cache/`：

| 文件 | 内容 |
|---|---|
| `{code}_{adjust}.csv` | 日线数据；代码里的 `.` 替换为 `_` |
| `{code}_{adjust}.meta.json` | `code/secid/adjust/fetched_at/rows/start/end/source` |
| `secids.json` | 纯代码到 secid 的映射 |

- 缓存**当天有效**：文件修改日期等于今天直接读取，跨天重新抓取。
- `--refresh` 强制重抓并覆盖缓存与 meta。
- 排查数据优先看 `*.meta.json`。
- 交易时段抓取时最后一条可能是当日未收盘数据；严谨对比应显式设置 `data.end`。

### 3.5 面板对齐（`load_panel`）

读取四个标的（`num`/`den`/`low`/`high`）后按交易日内连接，只保留四者都有行情的日期：

```
num_open, num_close, den_open, den_close, low_open, low_close, high_open, high_close
```

实际回测起点 = 四个标的中最晚的数据起点。例如高侧用 `512890` 时全样本最早从 `2019-01-18` 开始；`data.start` 早于共同起点会报错并列出各标的覆盖。右侧按交集截断。

### 3.6 新增标的检查清单

1. 确定市场前缀，优先写完整 secid。
2. 用 `common.market_data.load_series` 拉一次，检查起止日期、行数、断档、价格异常。
3. 查看 `.meta.json` 的 `source/rows/start/end`。
4. 跑最短示例确认 `load_panel` 共同区间。
5. 新策略把 `data.start` 显式写到共同起点或更晚。

---

## 4. 场外基金数据与口径

### 4.1 净值与费率

- `common.fund_data.load_fund_nav(code, refresh=False)`：读取天天基金 pingzhongdata（单位净值 + 累计净值），由累计净值与单位净值差额重建每份分红，按 `(单位净值 + 每份分红) / 前一日单位净值` 连乘构造**复权单位净值** `adj_nav`；并用新浪财经补最新交易日/回退互认基金。
- `load_fund_info(code, refresh=False)`：解析 F10 基金简称、类型、原申购费率/优惠申购费率与分档赎回费，缓存到 `data/cache/funds/{code}_info.json`。
- 缓存文件：`{code}_adj.csv`、`{code}_adj.meta.json`、`{code}_info.json`；净值缓存当天有效，费率缓存长期有效，`--refresh` 强制重抓。

### 4.2 费用

- 申购采用外扣法：费用 = 金额 × `buy_rate` / (1 + `buy_rate`)。
- `fees.subscription_discount` 可选：
  - 不填：沿用 F10 解析出的优惠申购费率；
  - `0.1`：按基金合同原费率打 1 折（银行渠道口径）；
  - `0.5` 等其他折扣同理，`buy_rate = buy_rate_raw × discount`。
- 赎回费按持有自然日匹配分档；持有 `<7` 自然日强制 1.5% 惩罚性赎回费，交易明细记录 `penalty_7d=true`。
- 5 元最低佣金仅用于场内 ETF；场外基金申赎按比例计费。
- 空仓现金按 `fees.cash_annual` 日复利计息（基金默认 0.015，可配置）。
- 估值数据：`valuation_data.load_csi300_pe` 从中证指数官网 `/perf/indexCsiDsPe` 抓取沪深300 滚动市盈率（字段 `peg`，历史自 2011-06-28 起）；`load_cn_10y_yield` 从东方财富 `RPTA_WEB_TREASURYYIELD` 抓取 10 年期国债收益率（字段 `EMM00166466`，原始单位为百分比）。缓存于 `data/cache/csi300_pe_ttm.csv`、`cn_10y_yield.csv`，当天有效。

### 4.3 信号与状态机（`fund/signals.py`）

所有信号只使用 T 日及之前的数据，输出 `(x, buy_above, sell_below, label[, extra_buy])`：

| kind | 公式 | 默认阈值 |
|---|---|---|
| `ma_dev` | `(nav - MA_N) / MA_N` | 买 `> 0.02`，卖 `< -0.02` |
| `trailing_stop` | `(nav - rolling_max_M) / rolling_max_M` | 买 `> -0.01`，卖 `< -0.05` |
| `ma_ratio` | `MA_short / MA_long` | 买 `> 1.015`，卖 `< 0.985` |
| `bond_circuit` | 滚动窗口最大回撤，且 `nav > MA` 才允许买 | 买 `> -0.005`，卖 `< params.sell` |
| `zscore` | `(nav - MA_N) / STD_N(ddof=1)` | 买 `> 0.8`，卖 `< -0.8` |
| `sharpe_momentum` | `(nav_t/nav_{t-N} - 1) / STD(日收益, ddof=1)` | 买 `> 0.3`，卖 `< -0.3` |
| `rel_percentile` | 对 `fund / peer` 净值比做 `window` 日滚动分位 `p`，状态机用 `1-p` | 买 `> 0.8`（`p<0.2` 持本基金），卖 `< 0.2`（`p>0.8` 切 peer） |
| `donchian` | `x = nav - rolling_min_{N_out}`，动态上轨 `rolling_max_{N_in} - rolling_min_{N_out}`（均不含 T 日） | 买 `x > 上轨`，卖 `x < 0` |
| `pe_percentile` | 沪深300 PE-TTM 在近 `window` 日滚动分位 `v`，输出 `x = 1-v` | 买 `x>0.75`（`v<0.25`），卖 `x<0.25`（`v>0.75`） |
| `erp_percentile` | `ERP = 1/PE-TTM - 10Y国债收益率(%)/100` 的 `window` 日滚动分位 `q`，输出 `x=q` | 买 `x>0.8`，卖 `x<0.2` |

`signal_state` 按阈值递推目标仓位（`fund` / `cash`），中间区间保持上一仓位。`rel_percentile` 在引擎中把 `cash` 目标替换为 `peer`，即切到第二只基金并双边计费。配置了 `peer` 时，普通非估值策略沿用共同区间口径，`pe_percentile` / `erp_percentile` 估值策略不依赖 peer、保留基金完整历史。`windows.start: auto` 按策略从首个有效信号日开始回测，避免滚动窗口预热期的初始持仓污染结果。

### 4.4 T+1 成交引擎（`fund/engine.py`）

- 起始默认 `initial_position: fund`（全仓基金）或 `cash`。
- T 日收盘计算信号，执行目标滞后 1 个交易日（T+1）：旧持仓先计 T+1 当日净值收益，再按 T+1 净值换仓并扣申赎费。
- 现金按 `cash_annual` 日复利；`peer` 仓位计 peer 基金净值收益。
- 净值首点为区间首日前一天、值 1.0；之后逐交易日追加权益净值。
- 手算公式：卖出 `fee_sell = equity × redeem_rate`，买入 `fee_buy = equity × buy_rate / (1 + buy_rate)`；交易明细统一记录 `cost_amount/cost_pct/holding_days/redeem_rate/penalty_7d/buy_rate`。

### 4.5 死拿基准

`buy_hold_nav` 为区间起点全仓买入并持有，**不计申赎费**；`buy_hold_result` 把死拿净值包装为统一 `BacktestResult` 供指标复用。`run_fund_buy_hold` 则是「实际扣申购费、不计期末赎回费」的持有结果，用于过渡实验 A 组。

### 4.6 基金指标（`fund/metrics.py`）

在通用指标（累计/年化收益、最大回撤、波动、夏普、Calmar）之上增加：

- `annual_trades` / `annual_turnover`：交易次数 / 年；
- `penalty_trades`：触发 7 天惩罚性赎回的次数；
- `time_in_market`：非 `cash` 仓位天数占比；
- `daily_win_rate`：日收益为正占比；
- `trade_win_rate` / `round_trips`：完整买卖波段胜率与波段数；
- `daily_win_vs_bh`：策略日收益跑赢死拿基准的占比。

---

## 5. 场内 ETF 回测

### 5.1 策略配置（`strategies/etf/*.yaml`）

```yaml
name: cyb_dividend              # 输出目录名 results/<name>
x:
  kind: ratio                   # 目前只支持 ratio：num_close / den_close
  numerator: "399006"           # 信号分子（指数，不复权）
  denominator: "H30269"         # 信号分母（指数，不复权）
thresholds:
  low: 0.19
  high: 0.34
assets:
  low: "159915"                 # x < low 时全仓持有
  high: "512890"                # x > high 时全仓持有
initial_position: cash         # cash | low | high
initial_capital: 20000         # 起始资金（元）
fees:
  commission_rate: 0.0002354   # 佣金率（万分之 2.354）
  min_commission: 5            # 单笔最低佣金（元）
  cash_annual: 0.0             # 空仓现金年化收益
execution:
  price: open                   # open 次日开盘成交 | close 次日收盘成交
  lag: 1                        # 信号后第几个交易日执行
data:
  start: null                   # YYYY-MM-DD 或 null
  end: null
scan:
  low: [0.15, 0.23]
  high: [0.28, 0.40]
  oos_split: "2023-01-01"       # 样本外起点；null 不做拆分
```

配置校验（`etf/config.py`）：

- 必填 `name/x/thresholds/assets`；`x.kind` 目前只能 `ratio`，分子分母不能为空。
- 阈值必须 `low < high`，并转为浮点。
- 初始仓位只能 `cash/low/high`；执行价只能 `open/close`。
- `initial_capital > 0`；`fees.commission_rate >= 0`、`fees.min_commission >= 0`、`fees.cash_annual >= 0`。
- `execution.price == "open"` 时 `lag >= 1`。
- 旧字段 `execution.cost_bps` 已移除，保留会直接报错。

### 5.2 信号与状态机（`etf/signals.py`）

```
x_t = num_close_t / den_close_t
x_t < low   -> desired = low
x_t > high  -> desired = high
low <= x_t <= high -> desired 保持上一状态
```

`desired_positions` 按时间顺序递推；`x` 缺失时保持上一状态；实际调仓由引擎按 `lag` 延后执行。

### 5.3 净值与成交时序（`etf/engine.py`）

以 `initial_capital` 跟踪权益 `equity`，`nav = equity / initial_capital`。权重：`low=(1,0)`、`high=(0,1)`、`cash=(0,0)`。`turnover = |新低-旧低| + |新高-旧高|`（低↔高为 2，现金↔资产为 1）。

当日目标仓位 `target = desired[i - lag]`，`i - lag < 0` 时保持 `initial`。

#### open 模式（默认）

1. 旧持仓从昨收到今开：`equity *= open_i / close_{i-1}`（`i>0`）。
2. 若 `target != holding`，今开按当前权益扣手续费切换。
3. 新持仓从今开到今收：`equity *= close_i / open_i`。

#### close 模式

1. 旧持仓从昨收到今收：`equity *= close_i / close_{i-1}`。
2. 若需切换，今收按切换前权益扣手续费并更新持仓。

#### 手续费口径

单条腿佣金 `max(成交金额 × commission_rate, min_commission)`：

- `cash → ETF`：扣 1 次买入佣金；
- `ETF → cash`：扣 1 次卖出佣金；
- `low ↔ high`：先扣卖出佣金，剩余资金买入再扣买入佣金，共 2 次。

`initial_capital=20000`、`commission_rate=0.0002354`、`min_commission=5` 时，2 万 × 万分之 2.354 = 4.708 元 < 5 元，初期每次最低 5 元；权益增长到约 21240 元以上才按费率收。

#### 现金收益

`fees.cash_annual` 默认 0（与既有 ETF 结果一致）；设置后空仓期间按 `(1 + cash_annual)^(1/252) - 1` 日复利。

### 5.4 基准（`etf/benchmarks.py`）

同一面板、同一成交价模式下生成三条**不计交易成本**的基准：

- `buy_low`：首日起买入持有低侧 ETF；
- `buy_high`：买入持有高侧 ETF；
- `half_half`：每日按 50% 低侧 + 50% 高侧再平衡。

QuantStats 报告（`etf run --html` 可选）以 `half_half` 为对照。

### 5.5 指标（`common/metrics.py`）

对净值序列 `nav`（首点 1.0）：

| 指标 | 计算 |
|---|---|
| `total_return` | `nav_last / nav_first - 1` |
| `cagr` | 年数 = 首尾自然日差 / 365.25；`(1+total_return)^(1/年数)-1` |
| `max_drawdown` | `min(nav / cummax(nav) - 1)` |
| `annual_volatility` | 日收益标准差（ddof=1） × √252 |
| `sharpe` | 日收益均值 / 标准差 × √252（无风险利率按 0） |
| `calmar` | `cagr / abs(max_drawdown)` |
| `trades` | 换仓次数（区间过滤后） |
| `turnover` | 换手之和 |
| `time_in_market` | 非 `cash` 持仓天数占比 |

`period_metrics(result, start, end)` 按日期区间截取净值、过滤交易与持仓后计算区间指标。

### 5.6 阈值扫描（`etf scan`）

- 对 `scan.low × scan.high` 的所有组合，跳过 `low >= high`。
- 记录全样本指标；配置 `scan.oos_split` 时额外记录 `is_*` 与 `oos_*`。
- 输出 `scan.csv`、`heatmaps/*.png`，并打印基线表现与按 IS 夏普（无拆分时按全样本夏普）排序 Top 10。
- `scan` 只呈现原始指标，不自动改动阈值。

### 5.7 策略审计（`etf audit`）

- 独立区间复现：`_independent_nav` 不调用主引擎，按持仓区间独立复现，校验 `open/close`、最低佣金与双边佣金一致。
- PSR：Sharpe 高于 0 的概率；DSR：按 `scan` 网格参数尝试次数修正。
- PBO（CSCV）：日收益切 10 块，枚举 5/5 样本内外组合，统计 IS 最优参数 OOS 落到中位数以下的概率。
- 块自助法：block=20、1000 次重采样，给出年化/Sharpe/最大回撤 95% 区间。
- 输出 `audit.json`（汇总、top 列表）与 `audit_grid.csv`（完整网格），不再生成 Markdown 结论。

---

## 6. 统一输出契约

### 6.1 单次运行目录

ETF 单次回测写到 `results/<name>/`，基金批量回测每次运行写到 `results/<name>/runs/<run_id>/`，都包含：

| 文件 | 内容 |
|---|---|
| `metrics.json` | `meta`、策略 `metrics`、`benchmarks` 指标 |
| `nav.csv` | `nav`、`return`、`drawdown`、`position`，以及基准净值列（如有） |
| `positions.csv` | 逐日 `position` |
| `trades.csv` | 统一交易列（见下），可含额外列 |
| `config.yaml` | 本次运行的配置快照 |
| `data_coverage.json` | 数据覆盖与来源信息 |
| `latest_signal.csv` | 最新交易日信号状态与 T+1 目标 |

统一交易列（`common/result.py::TRADE_COLUMNS`）：

```
date, signal_date, from, to, price, x, turnover,
cost_amount, cost_pct, holding_days, redeem_rate, penalty_7d, buy_rate
```

不适用于该类资产的列保留为空（NaN），确保 AI 读取同一套列即可分析 ETF / 基金 / 过渡实验。

`latest_signal.csv` 公共字段包括 `date/x/current_position/target_next/next_execution`；ETF 额外有 `low/high/zone`，基金额外有 `buy_above/sell_below/rule_state/peer`。它只输出机器可读状态，不含操作建议文案。

### 6.2 批量运行目录

`fund run` 在 `results/<name>/` 下额外输出：

| 文件 | 内容 |
|---|---|
| `runs/<run_id>/` | 每次运行完整的标准目录 |
| `runs.csv` | 所有运行元信息、指标、`benchmark_buy_hold_*` 展平汇总 |
| `latest_signals.csv` | 所有运行的最新信号汇总 |
| `funds.csv` | 基金代码、名称、类型、费率、数据区间 |
| `config.yaml` | 批次配置快照 |
| `run_meta.json` | 基金/策略/窗口/运行数量计数 |

`etf run` 额外输出 `initial_sensitivity.csv`（初始仓位 cash/low/high 三种情况）；`etf scan` 输出 `scan.csv`、`heatmaps/`；`etf audit` 输出 `audit.json`、`audit_grid.csv`。

---

## 7. 跨套件过渡实验（`experiments/fund_etf_switch.py`）

对 3 只场外红利基金（`017960`、`012761`、`021561`）比较：

- **A 纯红利死拿**：场外复权净值，期初扣银行 1 折申购费，不计期末赎回费；
- **B 原版 ETF 轮动**：`159915` / `512890`，初始空仓，T 日收盘信号、T+1 开盘成交；
- **C 过渡 + ETF 轮动**：起点持有场外红利基金，首次 `x < 0.19` 的 T 日确认，T+1 按净值赎回扣分档赎回费（<7 天 1.5%），按 `delay=1/2/3` 在 T+delay 开盘买入 `159915`，此后按 ETF 规则轮动。

场外净值对齐 ETF 面板交易日历并 ffill；银行渠道申购费按原费率 1 折（`subscription_discount=0.1`）；ETF 佣金沿用 `commission_rate=0.0002354`、单笔最低 5 元、起始资金 2 万元。延迟期间现金无收益。

输出到 `results/fund_etf_switch/`：

- `all_runs.csv`、`first_triggers.csv`、`transition_trades.csv`、`correlations.csv`、`latest_signal.csv`
- `runs/<run_id>/` 标准结果目录（A/B/C 每次运行均有完整 nav/trades/metrics/latest_signal）

实验只输出原始数据，不再包含硬编码结论报告脚本；早先的 `fund_report*.py`、`fund_etf_switch_report.py`、`fund_signals*.py` 已移除。

---

## 8. 新增策略 / 实验流程

1. **ETF 新策略**：复制 `strategies/etf/cyb_dividend.yaml`，修改标的、阈值、`data`、`scan` 网格，跑 `etf run/scan/audit`。
2. **基金新策略**：复制 `strategies/fund/fund_signals_v2.yaml`，修改 `funds`、`strategies`、`windows`、`fees`；需相对红利分位时配置 `peer`。跑 `fund run`。
3. **先检查数据覆盖与交易时序**：确认区间、换仓次数、费用与最新信号，不要只看收益率。
4. **样本内外验证**：固定 `oos_split`；阈值按样本内分位数生成；设置最少换仓次数；检查参数平台区与 OOS 表现。
5. **横向比较**：同时给出各自最长样本、统一共同区间、相对买入持有/50-50 的超额；权益类策略还要检查回撤与换手/罚没。
6. **结论不进入程序**：需要文字报告时由 AI/人工读取 `metrics.json`、`runs.csv`、`trades.csv`、`nav.csv` 等原始结果后再生成。

## 9. 口径陷阱与注意事项

- **前视偏差**：信号只用 T 日收盘前数据，必须通过引擎 `lag` 延后成交；ETF 用 `compute_x` + 引擎 lag，基金信号已按 T+1 执行。
- **复权口径**：ETF 信号指数不复权、持有 ETF 后复权；基金用分红再投复权单位净值；不要混用。
- **共同区间**：换标的会改变样本起点（晚上市 ETF 截断历史）；基金配置了 `peer` 且使用 `rel_percentile` 时，所有策略统一截取基金与 peer 的共同净值区间。
- **数据源差异**：东财失败会回退腾讯/中证指数/新浪，最后交易日与复权细节可能略有差异；用 `.meta.json` 核查。
- **重码代码**：`000688/000922/000905/000852/000015` 等与个股重码，配置里统一写 `1.xxxxxx`。
- **过拟合**：ETF 轮动换仓次数少，阈值微调可能改变一次切换年份；优先参数平台区、OOS 延续与足够换仓次数。
- **网格上沿**：最优参数落在网格边界时需扩展网格再判断。
- **交易日与自然日**：CAGR 按自然日 365.25 折算，波动/夏普按 252 交易日年化，短样本会有差异。
- **费用差异**：ETF 佣金有每笔最低 5 元，场外基金按比例申购/分档赎回；比较不同资金规模时保持 `initial_capital` 一致。
- **结果可复现**：缓存当天有效，`--refresh` 会重抓最新数据，跨日结果可能因新增交易日变化；做对比时固定 `data.end` 或记录 `data_coverage.json` 与 `config.yaml`。
