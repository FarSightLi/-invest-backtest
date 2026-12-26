"""宽基指数估值与国债收益率数据：抓取、缓存。

- 沪深 300 PE-TTM：中证指数官网 `/perf/indexCsiDsPe` 的 `peg` 字段
  （对应中证指数“滚动市盈率”，历史数据从 2011-06-28 起）。
- 中国 10 年期国债收益率：东方财富 `RPTA_WEB_TREASURYYIELD` 的
  `EMM00166466` 字段，原始单位为百分比（如 2.56 表示 2.56%）。
"""

import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "cache"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
CSINDEX_PE_URL = "https://www.csindex.com.cn/csindex-home/perf/indexCsiDsPe"
EASTMONEY_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EASTMONEY_TOKEN = "894050c76af8597a853f5b408b759f5d"


def _http_json(url, referer, retries=3):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": "application/json, text/plain, */*",
                    "Referer": referer,
                },
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 网络错误统一重试
            last_exc = exc
            if attempt < retries:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"请求失败：{url}：{last_exc}")


def _cache_is_today(path):
    cached_date = time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))
    return cached_date == time.strftime("%Y-%m-%d")


def load_csi300_pe(refresh=False):
    """返回 DatetimeIndex(date) 的 DataFrame，列 `pe_ttm`（沪深 300 滚动市盈率）。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = CACHE_DIR / "csi300_pe_ttm.csv"
    meta_path = CACHE_DIR / "csi300_pe_ttm.meta.json"
    if not refresh and csv_path.exists() and _cache_is_today(csv_path):
        df = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        df.index.name = "date"
        return df

    params = urllib.parse.urlencode({"indexCode": "000300"})
    payload = _http_json(
        f"{CSINDEX_PE_URL}?{params}", referer="https://www.csindex.com.cn/"
    )
    rows = payload.get("data") or []
    records = []
    for row in rows:
        trade_date = row.get("tradeDate")
        value = row.get("peg")
        if not trade_date or value is None:
            continue
        records.append((pd.Timestamp(str(trade_date)), float(value)))
    if not records:
        raise RuntimeError("中证指数官网返回空的沪深300 PE-TTM 数据")
    df = pd.DataFrame(records, columns=["date", "pe_ttm"])
    df = (
        df[df["pe_ttm"] > 0]
        .drop_duplicates("date", keep="last")
        .set_index("date")
        .sort_index()
    )
    df.to_csv(csv_path)
    meta = {
        "code": "000300",
        "metric": "pe_ttm",
        "source": "csindex",
        "source_url": CSINDEX_PE_URL,
        "source_field": "peg",
        "rows": len(df),
        "start": str(df.index.min().date()),
        "end": str(df.index.max().date()),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df


def load_cn_10y_yield(refresh=False):
    """返回 DatetimeIndex(date) 的 DataFrame，列 `yield_10y_pct`（单位 %）。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = CACHE_DIR / "cn_10y_yield.csv"
    meta_path = CACHE_DIR / "cn_10y_yield.meta.json"
    if not refresh and csv_path.exists() and _cache_is_today(csv_path):
        df = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        df.index.name = "date"
        return df

    rows = []
    page = 1
    pages = None
    while pages is None or page <= pages:
        params = urllib.parse.urlencode(
            {
                "reportName": "RPTA_WEB_TREASURYYIELD",
                "columns": "SOLAR_DATE,EMM00166466",
                "sortColumns": "SOLAR_DATE",
                "sortTypes": "1",
                "token": EASTMONEY_TOKEN,
                "pageNumber": str(page),
                "pageSize": "500",
            }
        )
        payload = _http_json(
            f"{EASTMONEY_DATACENTER_URL}?{params}",
            referer="https://data.eastmoney.com/",
        )
        result = payload.get("result") or {}
        pages = int(result.get("pages") or 0)
        rows.extend(result.get("data") or [])
        if pages == 0:
            break
        page += 1

    records = []
    for row in rows:
        date_str = row.get("SOLAR_DATE")
        value = row.get("EMM00166466")
        if not date_str or value is None:
            continue
        records.append((pd.Timestamp(str(date_str)[:10]), float(value)))
    if not records:
        raise RuntimeError("东方财富返回空的中国 10 年期国债收益率数据")
    df = pd.DataFrame(records, columns=["date", "yield_10y_pct"])
    df = (
        df.drop_duplicates("date", keep="last")
        .set_index("date")
        .sort_index()
    )
    df.to_csv(csv_path)
    meta = {
        "source": "eastmoney_datacenter",
        "report_name": "RPTA_WEB_TREASURYYIELD",
        "source_field": "EMM00166466",
        "unit": "percent",
        "rows": len(df),
        "start": str(df.index.min().date()),
        "end": str(df.index.max().date()),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df
