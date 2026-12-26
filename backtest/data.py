"""行情数据：东方财富日线接口 + 本地 CSV 缓存。

指数信号用不复权价（fqt=0），ETF 收益用后复权价（fqt=2）。
"""

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache"
SECID_PATH = CACHE_DIR / "secids.json"

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
KLINE_HOSTS = (
    "push2his.eastmoney.com",
    "47.push2his.eastmoney.com",
    "7.push2his.eastmoney.com",
    "33.push2his.eastmoney.com",
)
KLINE_UT = "fa5fd1943c7b386f172d6893dbfba10b"
SEARCH_URL = "https://searchapi.eastmoney.com/api/suggest/get"
SEARCH_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"
TENCENT_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_PAGE_SIZE = 640
TENCENT_START = "2004-01-01"
CSINDEX_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf?{params}"

ADJUST_FQT = {"none": 0, "qfq": 1, "hfq": 2}
KLINE_FIELDS1 = "f1,f2,f3,f4,f5,f6"
KLINE_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"


def _http_json(url, retries=3):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 网络错误统一重试
            last_exc = exc
            if attempt < retries:
                time.sleep(1.5)
    raise RuntimeError(f"东方财富接口请求失败：{last_exc}")


def resolve_secid(code, refresh=False):
    """把 399006 / H30269 / 159915 / 512890 解析为东方财富 secid（如 2.H30269）。"""
    code = str(code).strip()
    if "." in code:
        return code.upper()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    mapping = {}
    if SECID_PATH.exists():
        mapping = json.loads(SECID_PATH.read_text(encoding="utf-8"))
    key = code.upper()
    if not refresh and key in mapping:
        return mapping[key]

    query = urllib.parse.urlencode(
        {"input": key, "type": "14", "token": SEARCH_TOKEN, "count": "5"}
    )
    data = _http_json(f"{SEARCH_URL}?{query}")
    items = (data.get("QuotationCodeTable") or {}).get("Data") or []
    candidates = [
        item
        for item in items
        if str(item.get("Code", "")).upper() == key
        and isinstance(item.get("QuoteID"), str)
        and item["QuoteID"].split(".")[0] in {"0", "1", "2"}
    ]
    if not candidates:
        raise RuntimeError(f"无法在东方财富解析代码：{code}（返回 {len(items)} 条）")
    # 指数/基金优先，避免 000688 这类和股票重码的代码解析到个股
    candidates.sort(key=lambda item: 0 if item.get("Classify") in {"Index", "Fund"} else 1)
    secid = candidates[0]["QuoteID"].upper()
    mapping[key] = secid
    SECID_PATH.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    return secid


def _rows_to_df(rows):
    df = pd.DataFrame(rows, columns=["date", "open", "close", "high", "low", "volume"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index().drop_duplicates(keep="last")
    df = df[(df["open"] > 0) & (df["close"] > 0) & (df["low"] > 0) & (df["high"] > 0)]
    if df.empty:
        raise RuntimeError("行情过滤后为空")
    return df


def _parse_kline_lines(klines):
    rows = []
    for line in klines:
        parts = line.split(",") if isinstance(line, str) else line
        rows.append(
            (
                parts[0],
                float(parts[1]),  # open
                float(parts[2]),  # close
                float(parts[3]),  # high
                float(parts[4]),  # low
                float(parts[5]),  # volume
            )
        )
    return rows


def _fetch_eastmoney_kline(code, secid, adjust):
    params = urllib.parse.urlencode(
        {
            "secid": secid,
            "fields1": KLINE_FIELDS1,
            "fields2": KLINE_FIELDS2,
            "klt": "101",
            "fqt": str(ADJUST_FQT[adjust]),
            "beg": "19900101",
            "end": "20500101",
            "ut": KLINE_UT,
        }
    )
    last_exc = None
    for host in KLINE_HOSTS:
        url = f"https://{host}/api/qt/stock/kline/get?{params}"
        try:
            payload = _http_json(url, retries=1)
        except Exception as exc:  # noqa: BLE001 - 换镜像主机重试
            last_exc = exc
            time.sleep(1.5)
            continue
        data = payload.get("data")
        if data and data.get("klines"):
            return _rows_to_df(_parse_kline_lines(data["klines"]))
        last_exc = RuntimeError(f"返回空行情：{code} (secid={secid}, adjust={adjust})")
        time.sleep(1.5)
    raise RuntimeError(f"东方财富行情失败：{code} (secid={secid}, adjust={adjust})：{last_exc}")


def _fetch_csindex_kline(code, start, end):
    """中证指数官网日线（仅不复权），按年分段拉取；用于 2.xxx 中证/自定义指数回退。"""
    rows = []
    for year in range(pd.Timestamp(start).year, pd.Timestamp(end).year + 1):
        params = urllib.parse.urlencode(
            {
                "indexCode": code,
                "startDate": f"{year}0101",
                "endDate": f"{year}1231",
            }
        )
        url = CSINDEX_URL.format(params=params)
        last_exc = None
        for attempt in range(1, 4):
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": UA, "Referer": "https://www.csindex.com.cn/"}
                )
                with urllib.request.urlopen(req, timeout=25) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                rows.extend(payload.get("data") or [])
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                time.sleep(1.2)
        if last_exc is not None:
            raise RuntimeError(f"中证指数接口请求失败：{code} {year}：{last_exc}")
    if not rows:
        raise RuntimeError(f"中证指数接口返回空数据：{code}")
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["tradeDate"])
    df = df[df["date"].dt.day_of_week < 5].drop_duplicates("date", keep="last")
    df = df.set_index("date").sort_index()
    out = pd.DataFrame(
        {
            "open": df["open"].astype(float),
            "close": df["close"].astype(float),
            "high": df["high"].astype(float),
            "low": df["low"].astype(float),
            "volume": df["tradingVol"].astype(float) / 100.0,
        }
    )
    out = out[(out["open"] > 0) & (out["close"] > 0) & (out["low"] > 0) & (out["high"] > 0)]
    if out.empty:
        raise RuntimeError(f"中证指数行情过滤后为空：{code}")
    return out


def _tencent_symbol(secid):
    market, code = secid.split(".", 1)
    if market == "1":
        return f"sh{code}"
    if market == "0":
        return f"sz{code}"
    raise RuntimeError(f"腾讯行情不支持该 secid：{secid}")


def _fetch_tencent_kline(secid, adjust):
    symbol = _tencent_symbol(secid)
    fq = {"none": "", "qfq": "qfq", "hfq": "hfq"}[adjust]
    end_cursor = date.today()
    start_ts = pd.Timestamp(TENCENT_START)
    collected = []
    for _ in range(20):
        end_str = end_cursor.isoformat()
        if pd.Timestamp(end_str) < start_ts:
            break
        param = f"{symbol},day,{TENCENT_START},{end_str},{TENCENT_PAGE_SIZE},{fq}"
        url = f"{TENCENT_URL}?{urllib.parse.urlencode({'param': param})}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        node = (payload.get("data") or {}).get(symbol) or {}
        rows = node.get("hfqday") or node.get("qfqday") or node.get("day") or []
        if not rows:
            break
        collected = rows + collected
        first_day = pd.Timestamp(rows[0][0])
        if len(rows) < TENCENT_PAGE_SIZE or first_day <= start_ts:
            break
        end_cursor = (first_day - timedelta(days=1)).date()
        time.sleep(0.15)
    if not collected:
        raise RuntimeError(f"腾讯行情返回空数据：{symbol} (adjust={adjust})")
    return _rows_to_df(_parse_kline_lines(collected))


def fetch_kline(code, adjust="none", refresh=False):
    """抓取全部日线，返回 DatetimeIndex(date) 的 open/close/high/low/volume。

    优先东方财富；失败时对沪深代码回退腾讯日线接口。
    """
    if adjust not in ADJUST_FQT:
        raise ValueError(f"未知复权方式：{adjust}")
    secid = resolve_secid(code, refresh=refresh)
    try:
        df = _fetch_eastmoney_kline(code, secid, adjust)
        df.attrs["source"] = "eastmoney"
        return df
    except Exception as eastmoney_exc:  # noqa: BLE001 - 东财失败时回退腾讯/中证指数
        market = secid.split(".")[0]
        if market in {"0", "1"}:
            try:
                df = _fetch_tencent_kline(secid, adjust)
                df.attrs["source"] = "tencent"
                return df
            except Exception as tencent_exc:  # noqa: BLE001
                raise RuntimeError(
                    f"行情获取失败：{code}；东方财富={eastmoney_exc}；腾讯={tencent_exc}"
                ) from tencent_exc
        if market == "2" and adjust == "none":
            try:
                df = _fetch_csindex_kline(code, "2013-01-01", date.today())
                df.attrs["source"] = "csindex"
                return df
            except Exception as cs_exc:  # noqa: BLE001
                raise RuntimeError(
                    f"行情获取失败：{code}；东方财富={eastmoney_exc}；中证指数={cs_exc}"
                ) from cs_exc
        raise RuntimeError(f"东方财富行情失败且无可回退数据源：{code} ({eastmoney_exc})") from eastmoney_exc


def load_series(code, adjust="none", refresh=False):
    """读取单标的日线；缓存文件当天有效，--refresh 强制重抓。"""
    code = str(code).strip()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_code = code.replace(".", "_")
    csv_path = CACHE_DIR / f"{safe_code}_{adjust}.csv"
    meta_path = CACHE_DIR / f"{safe_code}_{adjust}.meta.json"

    if not refresh and csv_path.exists():
        cached_day = date.fromtimestamp(csv_path.stat().st_mtime)
        if cached_day == date.today():
            df = pd.read_csv(csv_path, index_col=0, parse_dates=True)
            df.index.name = "date"
            return df

    df = fetch_kline(code, adjust=adjust, refresh=refresh)
    source = df.attrs.get("source", "unknown")
    # 中证指数回退源的历史值与东财缓存可能有细微差异：保留已有历史，仅追加缺失的新交易日
    if source == "csindex" and csv_path.exists():
        old = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        old.index.name = "date"
        newer = df.loc[df.index > old.index.max()]
        df = pd.concat([old, newer]) if len(newer) else old
    df.to_csv(csv_path)
    meta = {
        "code": code,
        "secid": resolve_secid(code),
        "adjust": adjust,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "rows": len(df),
        "start": str(df.index.min().date()),
        "end": str(df.index.max().date()),
        "source": source,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df


def _series_info(code, adjust, df):
    return {
        "code": code,
        "adjust": adjust,
        "rows": len(df),
        "start": str(df.index.min().date()),
        "end": str(df.index.max().date()),
    }


def load_panel(cfg, refresh=False):
    """按策略配置拉取并对齐信号指数与两只 ETF，返回日频面板和覆盖信息。

    面板列：num_close, den_close, low_open, low_close, high_open, high_close
    """
    x_cfg = cfg["x"]
    assets = cfg["assets"]
    x_adjust = x_cfg.get("adjust", "none")
    asset_adjust = assets.get("adjust", "hfq")
    series_defs = {
        "num": (str(x_cfg["numerator"]), x_adjust),
        "den": (str(x_cfg["denominator"]), x_adjust),
        "low": (str(assets["low"]), asset_adjust),
        "high": (str(assets["high"]), asset_adjust),
    }

    parts = {}
    infos = {}
    for prefix, (code, adjust) in series_defs.items():
        df = load_series(code, adjust=adjust, refresh=refresh)
        infos[prefix] = _series_info(code, adjust, df)
        parts[f"{prefix}_open"] = df["open"].rename(f"{prefix}_open")
        parts[f"{prefix}_close"] = df["close"].rename(f"{prefix}_close")

    panel = pd.concat(parts.values(), axis=1, join="inner")
    panel = panel.dropna()
    panel.index.name = "date"
    if panel.empty:
        raise RuntimeError("各标的没有共同交易日，无法回测")

    common_start, common_end = panel.index.min(), panel.index.max()
    data_cfg = cfg.get("data") or {}
    req_start = data_cfg.get("start")
    req_end = data_cfg.get("end")
    if req_start is not None:
        req_start_ts = pd.Timestamp(req_start)
        if req_start_ts < common_start:
            detail = "，".join(
                f"{k}({v['code']}) {v['start']}~{v['end']}" for k, v in infos.items()
            )
            raise ValueError(
                f"配置起始日期 {req_start_ts.date()} 早于可用数据起点 {common_start.date()}；"
                f"各标的实际覆盖：{detail}。请调整 data.start 或更换标的。"
            )
        panel = panel.loc[panel.index >= req_start_ts]
    if req_end is not None:
        req_end_ts = pd.Timestamp(req_end)
        if req_end_ts < panel.index.min():
            raise ValueError(f"配置结束日期 {req_end_ts.date()} 早于回测起点")
        panel = panel.loc[panel.index <= req_end_ts]

    if len(panel) < 2:
        raise ValueError(f"有效共同交易日不足 2 天（当前 {len(panel)} 天）")

    info = {
        "start": str(panel.index.min().date()),
        "end": str(panel.index.max().date()),
        "rows": len(panel),
        "common_start": str(common_start.date()),
        "common_end": str(common_end.date()),
        "series": infos,
    }
    return panel, info
