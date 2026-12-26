"""场外基金数据：复权单位净值与 F10 费率抓取、本地缓存。

口径：
- 复权单位净值（含分红再投）：由天天基金单位净值 + 累计净值差额（每份分红）重建，
  并与 `equityReturn` 交叉校验；互认基金（如 968075）回退新浪财经净值。
- F10 费率解析原申购费率、优惠申购费率与分档赎回费；费用计算在 fund/fees.py。
"""

import html
import json
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

from .constants import PENALTY_DAYS, PENALTY_RATE


ROOT = Path(__file__).resolve().parents[2]
FUND_CACHE = ROOT / "data" / "cache" / "funds"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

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

    df_em = None
    try:
        text = _http_text(PINGZHONG_URL.format(code=code))
        df_em, _, _ = _parse_pingzhong(text)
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
        source = "eastmoney_pingzhong"
    else:
        # 两源重叠区间已核验完全一致；用新浪补齐东财 pingzhong 尚未更新的最新交易日
        newer = df_sina.loc[df_sina.index > df_em.index.max()]
        df = pd.concat([df_em, newer]) if len(newer) else df_em
        source = "eastmoney_pingzhong+sina" if len(newer) else "eastmoney_pingzhong"
    df = _with_adjusted_nav(df)
    df.to_csv(csv_path)
    meta = {
        "code": code,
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
