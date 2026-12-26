# 数据拉取与回测计算说明

面向后续新增策略的回测文档。项目只做离线研究，不修改 `~/MyPrivate/invest` 的监控脚本和配置。

## 1. 快速命令

```bash
cd ~/MyPrivate/invest/invest-backtest

# 单策略回测（输出 summary/trades/nav/QuantStats 报告）
.venv/bin/python -m backtest run strategies/cyb_dividend.yaml

# 阈值网格扫描（全样本 + IS/OOS + 热力图）
.venv/bin/python -m backtest scan strategies/cyb_dividend.yaml

# 强制重抓行情
.venv/bin/python -m backtest run strategies/cyb_dividend.yaml --refresh

# 探索实验
.venv/bin/python -m experiments.explore
.venv/bin/python -m experiments.etf_swap

# 测试
.venv/bin/python -m unittest discover -s tests -v
```

路径约定（均在 `backtest/` 下）：

| 模块 | 职责 |
|---|---|
| `data.py` | 行情抓取、代码解析、缓存、面板对齐 |
| `signals.py` | `x` 计算与阈值状态机 |
| `engine.py` | 日频净值计算、成交时序、成本、换仓记录 |
| `benchmarks.py` | 买入持有与 50/50 基准 |
| `metrics.py` | 指标与区间切片 |
| `config.py` | YAML 配置校验 |
| `report.py` | `run` 命令输出 |
| `scan.py` | `scan` 命令、样本内外、热力图 |
| `audit.py` | `audit` 命令、独立复现、PSR/DSR/PBO、自助法 |
| `cli.py` | 命令行入口 |

---

## 2. 数据拉取

### 2.1 入口与口径

- `load_series(code, adjust, refresh=False)`：读取单个标的日线，返回以 `date` 为索引的 `open/close/high/low/volume`。
- `load_panel(cfg, refresh=False)`：按策略配置读取两个信号指数和两只 ETF，返回对齐后的面板与覆盖信息。
- 默认口径：
  - 信号分子/分母指数：不复权（`adjust="none"`，东财 `fqt=0`）。
  - 持有 ETF：后复权（`adjust="hfq"`，东财 `fqt=2`），包含分红再投，避免低估红利类收益。
- `x.adjust` 可由配置覆盖，但默认 `none`；`assets` 固定用 `hfq`。

为什么这样取数：比值信号描述的是“指数点位相对关系”，用不复权指数即可；策略真实收益来自 ETF，必须用含分红的复权价格。

### 2.2 代码解析（secid）

`resolve_secid(code)` 规则：

1. 代码本身带市场前缀（如 `1.000688`、`0.399006`、`2.H30269`）时，直接作为 secid 使用，不查表。
2. 纯数字/字母代码（如 `399006`、`H30269`、`159915`、`512890`）走东方财富搜索接口解析，结果缓存在 `data/cache/secids.json`。
3. 搜索结果里同代码可能同时有股票、指数、基金（如 `000688` 既是国城矿业也是科创50），解析时优先 `Classify` 为 `Index` 或 `Fund` 的条目。

市场前缀含义：

| 前缀 | 市场 | 例子 |
|---|---|---|
| `1.` | 上交所 | 指数 `1.000300`、ETF `1.588000` |
| `0.` | 深交所 | 指数 `0.399006`、ETF `0.159915` |
| `2.` | 中证/自定义指数 | `2.H30269` |

> 为避免重码解析错误，**新标的建议在配置里直接写完整 secid**，例如 `1.000688`、`1.000300`、`1.588000`。旧缓存里的 `399006`、`H30269`、`159915`、`512890` 仍可用。`secids.json` 是自动解析缓存，可删除后重建。

### 2.3 数据源与回退

`fetch_kline(code, adjust)` 顺序：

1. **东方财富** `push2his.eastmoney.com/api/qt/stock/kline/get`，一次取全历史，`klt=101`（日线）、`fqt` 按复权方式。
2. 东方财富失败且 secid 市场为 `0`/`1` 时，回退**腾讯** `web.ifzq.gtimg.cn/appstock/app/fqkline/get`：
   - 代码转 `sh`/`sz` 前缀；
   - `none` 传空复权，`qfq`/`hfq` 传对应参数；
   - 每页最多 640 条，从 `2004-01-01` 起向当前日期分页合并；
   - 返回节点可能叫 `hfqday`/`qfqday`/`day`，按该顺序取。
3. 东方财富失败且 secid 市场为 `2.`、`adjust=none`（如 `H30269`）时，回退**中证指数官网** `csindex-home/perf/index-perf` 按年拉取日线；为避免不同数据源历史细微差异，已有缓存时只追加比缓存最新日期更新的交易日。

K 线字段顺序统一解析为：`date, open, close, high, low, volume`。过滤掉任一价格非正的记录，按日期排序并去重。

### 2.4 缓存

所有行情缓存在 `data/cache/`：

| 文件 | 内容 |
|---|---|
| `{code}_{adjust}.csv` | 日线数据；代码里的 `.` 替换为 `_`，如 `1_000688_none.csv`、`512890_hfq.csv` |
| `{code}_{adjust}.meta.json` | 抓取元信息：`code/secid/adjust/fetched_at/rows/start/end/source` |
| `secids.json` | 纯代码到 secid 的映射（仅自动解析时写入） |

- 缓存**当天有效**：文件修改日期等于今天就直接读取，跨天会重新抓取。
- `--refresh` 强制重抓并覆盖缓存与 meta。
- 排查数据时优先看 `*.meta.json` 的 `source/start/end/rows`，确认用的东财、腾讯还是中证指数、覆盖范围是否完整。
- 交易时段抓取时，最后一条可能是当日未收盘数据。做严谨对比时建议在配置里显式设置 `data.end` 为已收盘日期（例如探索实验统一用到 `2026-12-22`）。

### 2.5 面板对齐（`load_panel`）

读取四个标的（`num`/`den`/`low`/`high`）后，按交易日内连接（inner join），只保留四者都有行情的日期：

面板列：

```
num_open, num_close, den_open, den_close, low_open, low_close, high_open, high_close
```

因此实际回测起点 = **四个标的中最晚的上市/数据起点**。典型限制：

- 高侧用 `512890`（2019-01-18 上市）时，全样本最早只能从 2019-01-18 开始。
- 低侧用 `588000`（2020-11-16 上市）时，样本从 2020-11-16 开始。
- 若 `data.start` 早于共同起点，会抛错并列出四个标的各自实际覆盖范围，按提示调整 `data.start` 或换标的。
- 右侧日期取交集，某个标的最后一天缺失也会截断整个面板（如 `1.510300` 缓存只到 2026-12-22）。

### 2.6 已验证标的与覆盖范围

以下为 2026-12-23 缓存中的实际覆盖（东财为主）：

指数（不复权）：

| secid | 名称 | 起点 | 终点 | 行数 |
|---|---|---|---:|---:|
| `0.399006` | 创业板指 | 2010-06-01 | 2026-12-23 | 4023 |
| `2.H30269` | 红利低波 | 2013-12-19 | 2026-12-23 | 3164 |
| `1.000688` | 科创50 | 2019-12-31 | 2026-12-23 | 1692 |
| `1.000300` | 沪深300 | 2005-04-08 | 2026-12-23 | 5276 |
| `1.000905` | 中证500 | 2007-01-15 | 2026-12-23 | 4847 |
| `1.000852` | 中证1000 | 2014-10-17 | 2026-12-23 | 2964 |
| `1.000922` | 中证红利 | 2008-07-31 | 2026-12-23 | 4470 |
| `1.000015` | 上证红利 | 2005-01-04 | 2026-12-23 | 5337 |

ETF（后复权）：

| secid | 名称 | 起点 | 终点 | 行数 |
|---|---|---|---:|---:|
| `0.159915` | 创业板ETF | 2011-12-09 | 2026-12-23 | 3651 |
| `1.512890` | 红利低波ETF | 2019-01-18 | 2026-12-23 | 1922 |
| `1.588000` | 科创50ETF华夏 | 2020-11-16 | 2026-12-23 | 1482 |
| `1.510300` | 沪深300ETF | 2012-05-28 | 2026-12-22 | 3542 |
| `1.510500` | 中证500ETF | 2013-03-15 | 2026-12-23 | 3346 |
| `1.512100` | 中证1000ETF | 2016-11-04 | 2026-12-23 | 2462 |
| `1.515080` | 中证红利ETF | 2019-12-27 | 2026-12-23 | 1694 |
| `1.510880` | 上证红利ETF | 2007-01-18 | 2026-12-23 | 4841 |

> 后复权价格可能出现小于 1 的数值（如 `588000` 起点约 1.017、`1.512100` 起点 1.0），是复权因子导致，不要当作拆股/错误数据。

### 2.7 新增标的检查清单

1. 确定市场前缀，优先写完整 secid。
2. 用 `data.load_series` 拉一次，检查：
   - `index.min()`、`index.max()` 是否符合上市时间；
   - `len(df)` 与交易日数量是否合理；
   - 相邻日期无明显长时间断档；
   - `open/close/high/low` 均为正，涨跌幅无异常跳变（ETF 注意复权口径）。
3. 查看 `.meta.json` 确认 `source`、`rows`、`start/end`。
4. 跑一个最短示例确认 `load_panel` 共同区间符合预期。
5. 若是新策略文件，把 `data.start` 显式写到共同起点或更晚，避免拉数据时才发现起点不满足。

---

## 3. 回测计算

### 3.1 策略配置（`strategies/*.yaml`）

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

配置校验规则（`config.py`）：

- 必填 `name/x/thresholds/assets`；`x.kind` 只能是 `ratio`，分子分母不能为空。
- 阈值必须 `low < high`，并转为浮点。
- 初始仓位只能 `cash/low/high`；执行价只能 `open/close`。
- `initial_capital > 0`；`fees.commission_rate >= 0`、`fees.min_commission >= 0`。
- `execution.price == "open"` 时 `lag >= 1`。
- 旧字段 `execution.cost_bps` 已移除，配置中保留会直接报错。

### 3.2 信号与状态机（`signals.py`）

```
x_t = num_close_t / den_close_t
x_t < low   -> desired = low
x_t > high  -> desired = high
low <= x_t <= high -> desired 保持上一状态
```

- 初始状态为 `initial_position`。
- `desired_positions` 是按时间顺序递推生成的状态序列；它不依赖实际持仓，实际调仓由引擎按 `lag` 延后执行。
- `x` 缺失时保持上一状态。

### 3.3 净值与成交时序（`engine.py`）

引擎按交易日循环，以起始资金 `initial_capital`（元）跟踪账户权益 `equity`，净值 `nav = equity / initial_capital`。资产权重定义：

| 持仓 | 低侧 | 高侧 |
|---|---:|---:|
| `low` | 1 | 0 |
| `high` | 0 | 1 |
| `cash` | 0 | 0 |

`turnover = |新低侧权重 - 旧低侧权重| + |新高侧权重 - 旧高侧权重|`：

- `low ↔ high` 换手 2（卖一买一）
- `cash ↔ low/high` 换手 1
- 同一持仓不换仓

当日目标仓位 `target = desired[i - lag]`，`i - lag < 0` 时保持 `initial`。这保证 T 日收盘看到的信号最早在 T+lag 日执行，不会用未来数据。

#### open 模式（默认，次日开盘）

对第 i 个交易日：

1. 旧持仓从昨日收盘持有到今日开盘：`equity *= open_i / close_{i-1}`（仅 i>0）。
2. 若 `target != holding`，在今日开盘按当前权益扣手续费并切换（见下）。
3. 新持仓从今日开盘持有到今日收盘：`equity *= close_i / open_i`。

#### close 模式（次日收盘）

1. 旧持仓从昨收到今收：`equity *= close_i / close_{i-1}`。
2. 若需切换，在今日收盘按切换前权益扣手续费并更新持仓。

#### 手续费口径

单条腿佣金 `max(成交金额 × commission_rate, min_commission)`：

- `cash → ETF`：买入腿，成交金额 = 当前权益，扣 1 次佣金。
- `ETF → cash`：卖出腿，成交金额 = 当前权益，扣 1 次佣金。
- `low ↔ high`：卖出腿按当前权益扣佣金，剩余资金再买入另一只 ETF 并扣买入佣金，共扣 2 次（`turnover = 2`）。

因此 `initial_capital=20000`、`commission_rate=0.0002354`、`min_commission=5` 时，初期每次买卖按最低 5 元收取（2 万 × 万分之 2.354 = 4.708 元）；权益增长到约 21240 元以上，单笔佣金才超过 5 元并按费率计算。

#### 记录细节

- 净值首点日期为 `panel.index[0] - 1 天`，值为 1.0；之后每个交易日追加 `equity / initial_capital`。
- 换仓记录字段：`date`（成交日）、`signal_date`（信号日 `dates[i-lag]`）、`price`、`from`、`to`、`x`（信号日 x）、`turnover`、`cost_amount`（该次调仓手续费合计，元）、`cost_pct`（手续费 / 调仓前权益）。
- 手续费只在换仓日扣；无持仓变化不扣费。初始仓位为 `low/high` 时视为回测起点已持有，不计建仓佣金。
- 未计滑点、印花税（ETF 无）、现金收益、ETF 折溢价、整手限制、佣金按分取整。

### 3.4 基准（`benchmarks.py`）

同一面板、同一成交价模式下生成三条无成本基准：

- `buy_low`：首日（open 模式为开盘买收盘计）起买入持有低侧 ETF。
- `buy_high`：买入持有高侧 ETF。
- `half_half`：每日按 50% 低侧 + 50% 高侧再平衡（收益为两者日收益平均）。

基准不计交易成本；`run` 的 QuantStats 报告以 `half_half` 为对照基准。

### 3.5 指标定义（`metrics.py`）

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

区间指标 `period_metrics(result, start, end)`：

- 净值用 `sub_period_nav` 截取；若 start 前有净值点，会把 start 前最后一点作为基准拼在区间前并归一化，使区间起点净值 = 1；
- 换仓记录按 `trades.date`、持仓序列按日期索引分别过滤，再计算区间内 `trades/turnover/time_in_market`。

### 3.6 阈值扫描（`scan.py`）

- 对 `scan.low × scan.high` 的所有组合，跳过 `low >= high`。
- 每个组合记录全样本指标；配置了 `scan.oos_split` 时再记录：
  - `is_*`：`start=None` 到 `split - 1 天`
  - `oos_*`：`split` 到结束
- 若基线阈值不在网格内，会单独计算基线行用于展示。
- 输出：
  - `scan.csv`：全部组合明细；
  - `heatmaps/*.png`：全样本 `cagr/sharpe/max_drawdown` 及 IS/OOS 相关热力图；
  - 终端打印基线表现、基线排名和按 IS 夏普（无拆分时按全样本夏普）排序 Top 10。
- `scan` 只呈现结果，不会自动改动策略阈值。

### 3.7 `run` 输出

输出目录 `results/<name>/`：

| 文件 | 内容 |
|---|---|
| `summary.md` | 数据覆盖、规则、策略与基准对比、初始仓位敏感性 |
| `summary.csv` | 同上指标原始值 |
| `initial_sensitivity.csv` | 初始仓位 `cash/low/high` 三种情况 |
| `nav.csv` | 策略 + 三个基准每日净值 |
| `trades.csv` | 换仓明细（含 `cost_amount` 元、`cost_pct`） |
| `report.html` | QuantStats 报告（策略 vs 50/50） |
| `audit.md` / `audit.json` | 独立复现、PSR/DSR/PBO、块自助法区间（`audit` 命令生成） |

### 3.8 策略审计（`audit` 命令）

```bash
.venv/bin/python -m backtest audit strategies/cyb_dividend.yaml
```

- 独立区间复现：`_independent_nav` 按持仓区间事件计算净值，不调用主引擎，校验 `open/close`、佣金最低值、双边佣金实现一致。
- PSR：Sharpe 高于 0 的概率（未修正多重尝试）；DSR：按 `scan` 网格组合数修正多次参数尝试。
- PBO（CSCV）：将日收益切成 10 个连续块，枚举 5/5 样本内外组合，统计样本内最优参数落到样本外中位数以下的概率。
- 块自助法：block=20，1000 次循环块重采样，给出年化/Sharpe/最大回撤 95% 区间。
- 详细口径与当前审计结论见 [`STRATEGY_AUDIT.md`](STRATEGY_AUDIT.md)。

---

## 4. 新增策略/实验的标准流程

1. **新建 YAML**：复制 `strategies/cyb_dividend.yaml`，修改 `name`、信号代码、ETF、阈值、`data.start/end` 和 `scan` 网格。
2. **先跑 `run`**：确认数据区间、换仓次数、初始仓位敏感性，不要先看收益排名。
3. **再跑 `scan`**：看热力图是否存在连续参数平台区，而不是单点最高。
4. **做样本内外验证**：
   - 固定 `oos_split`（例如 `2023-01-01`）；
   - 新标的的阈值应按样本内 x 分位数生成，而不是硬套原策略阈值；
   - 样本内选优时必须设置最少换仓次数（例如 ≥2），避免选出从未交易的区间；
   - 用样本内选出的参数评估样本外，并检查 Top 参数在样本外的中位数/最小值。
5. **横向比较**：不同标的样本起点不同，比较时同时给出：
   - 各自最长样本结果；
   - 统一共同样本区间结果（如所有候选 ETF 都有数据的 2020-11-16 起）；
   - 相对买入持有与 50/50 的超额。
6. **记录结论**：在 `experiments/` 下新增脚本与 markdown 结论，保留可复现命令和输出 CSV。

可直接参考现有实验脚本：

- `experiments/explore.py`：多指数比值与匹配 ETF，按 IS 分位数网格选参后看 OOS。
- `experiments/etf_swap.py`：固定 x，比较不同低侧/高侧 ETF。
- `experiments/fund_etf_switch.py`：场外红利基金 -> 场内 ETF 一次性过渡回测与延迟敏感性。

---

## 5. 口径陷阱与注意事项

- **前视偏差**：信号只用 T 日收盘前数据，且必须通过引擎 `lag` 延后成交；不要在外部先 shift 再喂给引擎。`compute_x` 直接基于面板收盘价计算。
- **复权口径**：信号指数不复权、ETF 后复权，不要混合。若把 ETF 当信号分子/分母，注意配置的 `x.adjust`。
- **共同区间**：换 ETF 会改变样本起点（晚上市 ETF 截断历史），跨策略比较必须对齐区间，否则是在比较不同年份。
- **数据源差异**：东财失败会回退腾讯，两者在复权细节和最后交易日上可能略有差异；`meta.json` 的 `source` 可用于核查。东财新代码可能限流返回空响应，必要时重试或直接写 secid。
- **重码代码**：`000688/000922/000905/000852/000015` 与个股重码，配置里统一写 `1.xxxxxx`。
- **过拟合**：当前轮动策略换仓次数很少（几年 2~5 次），阈值微小变动可能改变一次切换年份。单点最优、贴近历史极值的阈值不可信；优先参数平台区、样本外延续和足够换仓次数。
- **网格上沿**：若最优参数落在扫描网格边界，说明网格不够或结果被边界截断，必须扩展网格后再判断。
- **交易日与自然日**：CAGR 按自然日 365.25 折算，波动/夏普按 252 交易日年化，样本短时两者会有差异。
- **手续费口径**：按成交金额 × `fees.commission_rate` 与 `fees.min_commission` 取大值，卖出与买入分别收；低侧↔高侧切换扣 2 次佣金。`initial_capital` 影响最低佣金占净值比例，调参或比较不同资金规模时要保持该参数一致（默认 2 万）。
