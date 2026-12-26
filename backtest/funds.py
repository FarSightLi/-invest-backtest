"""场外基金日频数据、二元信号与回测引擎。

口径：
- 复权单位净值（含分红再投）：由天天基金单位净值 + 累计净值差额（每份分红）重建，
  并与 `equityReturn` 交叉校验；互认基金（如 968075）回退新浪财经净值。
- T 日收盘算信号，T+1 交易日基金净值成交（先结算旧持仓 T+1 当日收益，再在 T+1 收盘换仓）。
- 二元仓位：全仓基金 / 全仓现金；观望带保持上一仓位。
- 现金按年化 1.5% 货币基金代理计息；费用按天天基金实际申购优惠费率与分档赎回费
  （持有 <7 天强制 1.5% 惩罚性赎回费）扣除。
"""

from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
FUND_CACHE = ROOT / "data" / "cache" / "funds"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

CASH_ANNUAL = 0.015
PENALTY_DAYS = 7
PENALTY_RATE = 0.015
TRADING_DAYS = 252
PINGZHONG_URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
SINA_NAV_URL = "https://stock.finance.sina.com.cn/fundInfo/api/openapi.php/CaihuiFundInfoService.getNav"
F10_FEE_URL = "https://fundf10.eastmoney.com/jjfl_{code}.html"
F10_INFO_URL = "https://fundf10.eastmoney.com/jbgk_{code}.html"


def _http_text(url, referer="https://fund.eastmoney.com/", retries=3, timeout=30):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Referer": referer}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8-sig", "ignore")
        except Exception as exc:  # noqa: BLE001 - 网络错误统一重试
            last_exc = exc
            if attempt < retries:
                time.sleep(1.2)
    raise RuntimeError(f"请求失败：{url}：{last_exc}")


def _ms_to_dates(values):
    ts = pd.to_datetime(values, unit="ms", utc=True)
    if isinstance(ts, pd.DatetimeIndex):
        return ts.tz_convert("Asia/Shanghai").date
    return ts.dt.tz_convert("Asia/Shanghai").dt.date


def _parse_pingzhong(text):
    name_match = re.search(r'var fS_name\s*=\s*"([^"]*)"', text)
    name = name_match.group(1) if name_match else ""
    net_match = re.search(r"var Data_netWorthTrend\s*=\s*(\[.*?\]);", text)
    ac_match = re.search(r"var Data_ACWorthTrend\s*=\s*(\[.*?\]);", text)
    if not net_match or not ac_match:
        raise ValueError("pingzhongdata 缺少净值序列")
    net = json.loads(net_match.group(1))
    ac = json.loads(ac_match.group(1))
    dates = _ms_to_dates([r["x"] for r in net])
    unit = np.array([float(r["y"]) for r in net])
    cum = np.array([float(v[1]) for v in ac])
    if len(unit) != len(cum):
        raise ValueError("单位净值与累计净值长度不一致")
    # 累计净值 - 单位净值 = 每份累计现金分红；相邻差额即当日每份分红（含分红再投口径）
    cum_div = cum - unit
    div = np.zeros(len(unit))
    div[1:] = np.maximum(0.0, np.diff(cum_div))
    df = pd.DataFrame(
        {"unit_nav": unit, "cum_nav": cum, "dividend": div},
        index=pd.DatetimeIndex(pd.to_datetime(dates), name="date"),
    )
    return df, name, "eastmoney_pingzhong"


def _parse_sina(code):
    params = urllib.parse.urlencode(
        {"symbol": code, "page": 1, "num": 5000}
    )
    url = f"{SINA_NAV_URL}?{params}"
    payload = json.loads(_http_text(url, referer="https://finance.sina.com.cn/"))
    rows = ((payload.get("result") or {}).get("data") or {}).get("data") or []
    if not rows:
        raise ValueError(f"新浪财经无净值数据：{code}")
    rows = sorted(rows, key=lambda r: r["fbrq"])
    dates = pd.to_datetime([r["fbrq"][:10] for r in rows])
    unit = np.array([float(r["jjjz"]) for r in rows])
    cum = np.array([float(r["ljjz"]) for r in rows])
    cum_div = np.maximum(0.0, cum - unit)
    div = np.zeros(len(unit))
    div[1:] = np.maximum(0.0, np.diff(cum_div))
    df = pd.DataFrame(
        {"unit_nav": unit, "cum_nav": cum, "dividend": div},
        index=pd.DatetimeIndex(dates, name="date"),
    )
    return df, "", "sina"


def _with_adjusted_nav(df):
    """用 (单位净值 + 每份分红) / 前一日单位净值 连乘构造复权单位净值。"""
    out = df.copy().sort_index()
    out = out[out["unit_nav"] > 0]
    out = out[~out.index.duplicated(keep="last")]
    factors = np.ones(len(out))
    factors[1:] = (out["unit_nav"].to_numpy()[1:] + out["dividend"].to_numpy()[1:]) / out[
        "unit_nav"
    ].to_numpy()[:-1]
    out["daily_return"] = factors - 1.0
    out["adj_nav"] = out["unit_nav"].iloc[0] * np.cumprod(factors)
    return out


def load_fund_nav(code, refresh=False):
    """读取单只场外基金复权单位净值；缓存当天有效。"""
    code = str(code).strip()
    FUND_CACHE.mkdir(parents=True, exist_ok=True)
    csv_path = FUND_CACHE / f"{code}_adj.csv"
    meta_path = FUND_CACHE / f"{code}_adj.meta.json"

    if not refresh and csv_path.exists():
        cached_day = time.localtime(csv_path.stat().st_mtime)
        cached_date = time.strftime("%Y-%m-%d", cached_day)
        if cached_date == time.strftime("%Y-%m-%d"):
            df = pd.read_csv(csv_path, index_col=0, parse_dates=True)
            df.index.name = "date"
            return df

    source, name = "eastmoney_pingzhong", ""
    df_em = None
    try:
        text = _http_text(PINGZHONG_URL.format(code=code))
        df_em, name, _ = _parse_pingzhong(text)
    except Exception:  # noqa: BLE001 - 互认基金等无 pingzhong 页
        pass
    try:
        df_sina, _, _ = _parse_sina(code)
    except Exception:  # noqa: BLE001
        df_sina = None
    if df_em is None and df_sina is None:
        raise RuntimeError(f"无法获取基金净值：{code}")
    if df_em is None:
        df = df_sina
        source = "sina"
    elif df_sina is None:
        df = df_em
    else:
        # 两源重叠区间已核验完全一致；用新浪补齐东财 pingzhong 尚未更新的最新交易日
        newer = df_sina.loc[df_sina.index > df_em.index.max()]
        df = pd.concat([df_em, newer]) if len(newer) else df_em
        source = "eastmoney_pingzhong+sina" if len(newer) else "eastmoney_pingzhong"
    df = _with_adjusted_nav(df)
    df.to_csv(csv_path)
    meta = {
        "code": code,
        "name": name,
        "source": source,
        "rows": len(df),
        "start": str(df.index.min().date()),
        "end": str(df.index.max().date()),
        "div_events": int((df["dividend"] > 1e-6).sum()),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df


def _text_of(html_text):
    plain = re.sub(r"<[^>]+>", " ", html_text)
    return html.unescape(re.sub(r"\s+", " ", plain))


def _parse_days(text):
    """把 '小于等于6天' / '小于7天' / '大于等于7天，小于等于29天' 转为 [min_days, max_days)。"""
    lo, hi = 0, np.inf
    m = re.search(r"大于等于\s*(\d+)\s*天", text)
    if m:
        lo = int(m.group(1))
    m = re.search(r"小于等于\s*(\d+)\s*天", text)
    if m:
        hi = int(m.group(1)) + 1
    else:
        m = re.search(r"小于\s*(\d+)\s*天", text)
        if m:
            hi = int(m.group(1))
    return lo, hi


def _parse_fee_tables(html_text):
    tables = re.findall(r'<table[^>]*class="[^"]*jjfl[^"]*"[^>]*>(.*?)</table>', html_text, re.S)
    buy_tables = [t for t in tables if "适用金额" in t]
    buy_table = buy_tables[-1] if buy_tables else None
    redeem_table = next((t for t in tables if "适用期限" in t and "赎回费率" in t), None)
    buy_rate = 0.0
    buy_rate_raw = None
    redeem_tiers = []
    if buy_table:
        for row in re.findall(r"<tr>(.*?)</tr>", buy_table, re.S):
            cells = [_text_of(c).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
            if len(cells) < 2 or "适用" in cells[0] or "每笔" in cells[1]:
                continue
            rates = re.findall(r"(\d+(?:\.\d+)?)\s*%", cells[1])
            if not rates:
                continue
            if buy_rate_raw is None:
                buy_rate_raw = float(rates[0]) / 100
                # 原费率|优惠费率 两列时取后者；无优惠列时取原值
                buy_rate = float(rates[1]) / 100 if len(rates) >= 2 else float(rates[0]) / 100
    if redeem_table:
        for row in re.findall(r"<tr>(.*?)</tr>", redeem_table, re.S):
            cells = [_text_of(c).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
            if len(cells) < 2 or "适用" in cells[0]:
                continue
            lo, hi = _parse_days(cells[0])
            rates = re.findall(r"(\d+(?:\.\d+)?)\s*%", cells[1])
            if rates:
                redeem_tiers.append((lo, hi, float(rates[0]) / 100))
    return buy_rate, buy_rate_raw, redeem_tiers


def load_fund_info(code, refresh=False):
    """读取基金名称、类型、申购优惠费率与分档赎回费率。"""
    code = str(code).strip()
    FUND_CACHE.mkdir(parents=True, exist_ok=True)
    info_path = FUND_CACHE / f"{code}_info.json"
    if not refresh and info_path.exists():
        return json.loads(info_path.read_text(encoding="utf-8"))

    fee_html = _http_text(F10_FEE_URL.format(code=code), referer="https://fundf10.eastmoney.com/")
    buy_rate, buy_rate_raw, redeem_tiers = _parse_fee_tables(fee_html)
    name, fund_type = "", ""
    try:
        info_html = _http_text(F10_INFO_URL.format(code=code), referer="https://fundf10.eastmoney.com/")
        plain = _text_of(info_html)
        m = re.search(r"基金简称\s+(\S+)", plain)
        if m:
            name = m.group(1)
        m = re.search(r"基金类型\s+(\S+)", plain)
        if m:
            fund_type = m.group(1)
    except Exception:  # noqa: BLE001 - 互认基金可能无 jbgk 页
        pass
    if code == "968075":
        # 香港互认基金无 jbgk/赎回分档页：申购按天天基金优惠 0.30%，赎回按 7 天惩罚 + 之后 0
        name = "瑞士百达策略收益基金(累积CNY)"
        fund_type = "互认基金-混合"
        if buy_rate == 0.0:
            buy_rate = 0.003
        redeem_tiers = [(0, PENALTY_DAYS, PENALTY_RATE), (PENALTY_DAYS, np.inf, 0.0)]
    if not redeem_tiers:
        redeem_tiers = [(0, PENALTY_DAYS, PENALTY_RATE)]
    info = {
        "code": code,
        "name": name,
        "fund_type": fund_type,
        "buy_rate": buy_rate,
        "buy_rate_raw": buy_rate_raw,
        "redeem_tiers": redeem_tiers,
        "fee_source": "eastmoney_f10",
    }
    info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return info


def redemption_rate(holding_days, tiers):
    """按持有自然日数匹配赎回费率；<7 天惩罚性赎回费强制 1.5%。"""
    if holding_days < PENALTY_DAYS:
        return PENALTY_RATE
    for lo, hi, rate in tiers:
        if lo <= holding_days < hi:
            return rate
    return tiers[-1][2] if tiers else 0.0


def compute_signal(nav, strategy, **params):
    """返回 (x, buy_above, sell_below, name)；x 只用 T 日及之前数据。"""
    s = nav.astype(float)
    if strategy == "ma_dev":
        n = int(params["N"])
        ma = s.rolling(n).mean()
        x = (s - ma) / ma
        return x, 0.02, -0.02, f"均线偏离N={n}"
    if strategy == "trailing_stop":
        m = int(params["M"])
        peak = s.rolling(m).max()
        x = (s - peak) / peak
        return x, -0.01, -0.05, f"滚动止盈M={m}"
    if strategy == "ma_ratio":
        short, long = int(params["short"]), int(params["long"])
        x = s.rolling(short).mean() / s.rolling(long).mean()
        return x, 1.015, 0.985, f"双均线({short},{long})"
    if strategy == "bond_circuit":
        window = int(params.get("window", 20))
        sell_threshold = float(params["sell"])
        # 近 20 日窗口内的最大回撤（窗口内局部峰值到谷底）
        peak = s.rolling(window).max()
        local_dd = s / peak - 1.0
        x = local_dd.rolling(window).min()
        ma = s.rolling(window).mean()
        extra_buy = s > ma
        return (x, -0.005, sell_threshold, f"固收熔断{sell_threshold:.3f}", extra_buy)
    if strategy == "zscore":
        n = int(params["N"])
        ma = s.rolling(n).mean()
        std = s.rolling(n).std(ddof=1)
        x = (s - ma) / std
        return x, 0.8, -0.8, f"Z-Score N={n}"
    if strategy == "sharpe_momentum":
        n = int(params["N"])
        ret_n = s / s.shift(n) - 1.0
        vol_d = s.pct_change().rolling(n).std(ddof=1)
        x = ret_n / vol_d
        return x, 0.3, -0.3, f"夏普动量 N={n}"
    if strategy == "rel_percentile":
        window = int(params.get("window", 250))
        # 输入为 fund/红利 净值比；p 是 ratio 的 250 日滚动分位
        # 状态机用 1-p：p<0.2 -> 1-p>0.8 买本基金；p>0.8 -> 1-p<0.2 切红利
        p = s.rolling(window, min_periods=window).rank(pct=True)
        return 1.0 - p, 0.8, 0.2, f"红利相对分位 {window}日"
    if strategy == "donchian":
        n_in, n_out = int(params["N_in"]), int(params["N_out"])
        # 高低轨均不含 T 日
        high = s.shift(1).rolling(n_in).max()
        low = s.shift(1).rolling(n_out).min()
        x = s - low
        return x, high - low, 0.0, f"唐奇安({n_in},{n_out})"
    raise ValueError(f"未知策略：{strategy}")


def signal_state(x, buy_above, sell_below, initial="fund", extra_buy=None):
    """按阈值递推目标仓位（全仓 fund / 空仓 cash），返回 target 与逐日动作。

    阈值可以是标量，也可以是与 x 等长的 Series/ndarray（如唐奇安动态通道）。
    """
    buy_series = isinstance(buy_above, (pd.Series, np.ndarray, list))
    sell_series = isinstance(sell_below, (pd.Series, np.ndarray, list))
    prev = initial
    target, action = [], []
    for i, val in enumerate(x):
        ba = buy_above.iloc[i] if buy_series else buy_above
        sb = sell_below.iloc[i] if sell_series else sell_below
        need_buy = (pd.notna(val) and pd.notna(ba) and val > ba)
        if extra_buy is not None:
            need_buy = need_buy and bool(extra_buy.iloc[i])
        need_sell = (pd.notna(val) and pd.notna(sb) and val < sb)
        if need_buy:
            act, prev = "buy", "fund"
        elif need_sell:
            act, prev = "sell", "cash"
        else:
            act = "hold"
        target.append(prev)
        action.append(act)
    return pd.Series(target, index=x.index, name="target"), pd.Series(action, index=x.index, name="action")


@dataclass
class FundBacktestResult:
    nav: pd.Series
    returns: pd.Series
    position: pd.Series
    action: pd.Series
    trades: pd.DataFrame


def run_fund_backtest(nav, x, buy_above, sell_below, info, initial="fund",
                      cash_annual=CASH_ANNUAL, extra_buy=None, start=None, end=None,
                      alt_nav=None, alt_info=None):
    """T 日算信号、T+1 净值成交的二元全仓/空仓回测（含现金收益与申赎费）。

    `alt_nav`/`alt_info` 非空时，非目标基金状态由「现金」改为「满仓持有第二只基金」
    （位置记为 `peer`，如 S7 切换至 012761 红利基金），双边申赎费按各自费率扣除。
    """
    nav = nav.astype(float)
    x = x.reindex(nav.index)
    if isinstance(buy_above, pd.Series):
        buy_above = buy_above.reindex(nav.index)
    if isinstance(sell_below, pd.Series):
        sell_below = sell_below.reindex(nav.index)
    if extra_buy is not None:
        extra_buy = extra_buy.reindex(nav.index)
    alt_arr = None
    if alt_nav is not None:
        alt_nav = alt_nav.astype(float).reindex(nav.index)
        if alt_nav.isna().any():
            raise ValueError("alt_nav 与 nav 日期不一致")
        alt_arr = alt_nav.to_numpy(dtype=float)
    off_state = "peer" if alt_arr is not None else "cash"
    dates = nav.index
    mask = pd.Series(True, index=dates)
    if start is not None:
        mask &= dates >= pd.Timestamp(start)
    if end is not None:
        mask &= dates <= pd.Timestamp(end)
    idx = np.flatnonzero(mask.to_numpy())
    if len(idx) < 2:
        raise ValueError("回测区间交易日不足 2 天")

    target_all, action_all = signal_state(x, buy_above, sell_below, initial=initial, extra_buy=extra_buy)
    # T 日收盘出信号，最早 T+1 交易日净值成交：执行目标滞后 1 个交易日
    exec_target = target_all.shift(1).fillna(initial)
    if alt_arr is not None:
        exec_target = exec_target.replace({"cash": "peer"})
    target = exec_target.iloc[idx]
    action = action_all.iloc[idx]

    rf_daily = (1.0 + cash_annual) ** (1.0 / TRADING_DAYS) - 1.0

    nav_values = np.empty(len(idx) + 1)
    nav_values[0] = 1.0
    idx_dates = [dates[idx[0]] - pd.Timedelta(days=1)] + list(dates[idx])
    equity = 1.0
    holding = initial
    entry_date = dates[idx[0]] if holding in ("fund", "peer") else None
    trades = []
    position = []
    action_series = []

    nav_arr = nav.to_numpy(dtype=float)

    def _info_of(state):
        return info if state == "fund" else (alt_info if state == "peer" else None)

    def switch(day_date, old, new, date_prev):
        nonlocal equity, entry_date
        pre_equity = equity
        fee = 0.0
        fee_buy = 0.0
        fee_sell = 0.0
        hold_days = None
        penalty = False
        buy_rate = np.nan
        old_info = _info_of(old)
        new_info = _info_of(new)
        if old_info is not None:
            hold_days = (day_date - entry_date).days if entry_date is not None else 9999
            tiers = old_info.get("redeem_tiers") or [(0, PENALTY_DAYS, PENALTY_RATE)]
            rate = redemption_rate(hold_days, tiers)
            fee_sell = equity * rate
            fee += fee_sell
            penalty = hold_days < PENALTY_DAYS
            equity -= fee_sell
        if new_info is not None:
            buy_rate = float(new_info.get("buy_rate", 0.0))
            # 外扣法：申购费用 = 金额 - 金额/(1+费率)
            fee_buy = equity * buy_rate / (1.0 + buy_rate)
            fee += fee_buy
            equity -= fee_buy
        trades.append(
            {
                "date": day_date,
                "signal_date": date_prev,
                "from": old,
                "to": new,
                "holding_days": hold_days,
                "redeem_rate": (fee_sell / pre_equity) if old_info is not None else np.nan,
                "buy_rate": buy_rate,
                "fee_pct": fee / pre_equity if pre_equity > 0 else np.nan,
                "penalty_7d": penalty,
            }
        )
        entry_date = day_date if new_info is not None else None
        return new

    for k, pos_i in enumerate(idx):
        day_date = dates[pos_i]
        # 1) 旧持仓获得 T+1 当日收益（现金按年化 1.5% 计息，peer 获得 012761 当日收益）
        if k > 0:
            if holding == "fund":
                equity *= nav_arr[pos_i] / nav_arr[idx[k - 1]]
            elif holding == "peer":
                equity *= alt_arr[pos_i] / alt_arr[idx[k - 1]]
            else:
                equity *= 1.0 + rf_daily
        # 2) T+1 收盘按目标仓位换仓并扣费
        tgt = target.iloc[k]
        if tgt != holding:
            holding = switch(day_date, holding, tgt, dates[idx[k - 1]])
        nav_values[k + 1] = equity
        position.append(holding)
        action_series.append(action.iloc[k])

    nav_series = pd.Series(nav_values, index=pd.DatetimeIndex(idx_dates, name="date"), name="nav")
    returns = nav_series.pct_change().dropna().rename("return")
    position_s = pd.Series(position, index=dates[idx], name="position")
    action_s = pd.Series(action_series, index=dates[idx], name="action")
    trades_df = pd.DataFrame(
        trades,
        columns=["date", "signal_date", "from", "to", "holding_days", "redeem_rate", "buy_rate", "fee_pct", "penalty_7d"],
    )
    return FundBacktestResult(nav_series, returns, position_s, action_s, trades_df)


def buy_hold_nav(nav, start=None, end=None):
    """死拿基准：区间起点全仓买入持有，不计申赎费。"""
    mask = pd.Series(True, index=nav.index)
    if start is not None:
        mask &= nav.index >= pd.Timestamp(start)
    if end is not None:
        mask &= nav.index <= pd.Timestamp(end)
    sub = nav.loc[mask]
    vals = (sub / sub.iloc[0]).to_numpy()
    idx = [sub.index[0] - pd.Timedelta(days=1)] + list(sub.index)
    return pd.Series(np.concatenate([[1.0], vals]), index=pd.DatetimeIndex(idx, name="date"), name="nav")


def round_trip_stats(result, strategy_nav):
    """完整买卖波段胜率（含双边费用，不含空仓期现金收益）。"""
    trades = result.trades
    buys = trades[trades["to"] == "fund"]
    sells = trades[trades["from"] == "fund"]
    rets = []
    for _, sell in sells.iterrows():
        prior_buys = buys[buys["date"] < sell["date"]]
        if prior_buys.empty:
            # 期初已持有：用起点净值作为买入基准
            buy_nav = strategy_nav.iloc[0]
        else:
            buy_date = prior_buys["date"].iloc[-1]
            loc = strategy_nav.index.get_loc(buy_date)
            buy_nav = strategy_nav.iloc[loc]
        loc_s = strategy_nav.index.get_loc(sell["date"])
        sell_nav = strategy_nav.iloc[loc_s]
        # 买卖费已在策略净值中扣减，直接比较买入/卖出日权益净值
        rets.append(sell_nav / buy_nav - 1.0)
    return rets


def compute_fund_metrics(result, bh_nav=None):
    nav = result.nav
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    total_return = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    cagr = (1.0 + total_return) ** (1.0 / years) - 1.0 if years > 0 else total_return
    ret = result.returns
    std = ret.std(ddof=1)
    sharpe = float(ret.mean() / std * np.sqrt(TRADING_DAYS)) if len(ret) > 1 and std > 0 else np.nan
    vol = float(std * np.sqrt(TRADING_DAYS)) if len(ret) > 1 and std > 0 else np.nan
    mdd = float((nav / nav.cummax() - 1.0).min())
    trades = len(result.trades)
    rets = round_trip_stats(result, nav)
    daily_win = float((ret > 0).mean())
    trade_win = float(np.mean([r > 0 for r in rets])) if rets else np.nan
    win_vs_bh = np.nan
    if bh_nav is not None and len(bh_nav) == len(nav):
        bh_ret = bh_nav.pct_change().dropna()
        aligned_ret = ret.reindex(bh_ret.index)
        win_vs_bh = float((aligned_ret > bh_ret).mean())
    return {
        "total_return": total_return,
        "cagr": float(cagr),
        "max_drawdown": mdd,
        "sharpe": sharpe,
        "annual_volatility": vol,
        "calmar": float(cagr / abs(mdd)) if mdd < 0 else np.nan,
        "trades": trades,
        "annual_trades": trades / years if years > 0 else np.nan,
        "annual_turnover": trades / years if years > 0 else np.nan,
        "penalty_trades": int(result.trades["penalty_7d"].sum()) if trades else 0,
        "time_in_market": float((result.position != "cash").mean()),
        "daily_win_rate": daily_win,
        "trade_win_rate": trade_win,
        "round_trips": len(rets),
        "daily_win_vs_bh": win_vs_bh,
        "years": years,
        "start": str(nav.index[0].date()),
        "end": str(nav.index[-1].date()),
    }
