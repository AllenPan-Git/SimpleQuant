"""
可转债数据层

目录：<数据目录>/data_cache/cb/
    list.parquet          全部可转债（含已退市，东方财富）：代码、简称、正股、上市日期、发行规模、发行时评级
    info.parquet          条款（每只一行，东方财富）：起息日、期限、退市日、付息日、各年票面利率、赎回公告
    daily/<代码>.parquet   日线：不复权开高低收、成交量（张，新浪）+ 纯债价值、转股价值、转股价、剩余规模（东方财富）
    index.parquet         中证转债指数 000832（基准 + 交易日历，中证指数公司；缺最近几天时由东方财富 / 腾讯补）
    manifest.json         每只转债最近一次更新到的日期

接口实测（2026-10-01）：
- 新浪日线不复权、成交量单位是「张」；个别转债缺上市后的前几个月（东方财富的价值分析里有收盘价）
- 东方财富的价值分析含每日转股价（下修历史）；剩余规模只有部分转债有
- 转债按全价交易，付息日价格下跳；票面利率在条款里（文字），由 panel.py 换算成复权因子
"""

import datetime as dt
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from ..data import net
from ..data.base import with_retry
from ..paths import CACHE_DIR

ROOT = CACHE_DIR / "cb"
INDEX_CODE = "000832"            # 中证转债
EM_URL = "https://datacenter-web.eastmoney.com/api/data/get"
EM_REPORT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_TOKEN = "894050c76af8597a853f5b408b759f5d"
VALUE_FIELDS = "DATE,FCLOSE,PUREBONDVALUE,SWAPVALUE,SWAPPRICE,SYFE"
DAILY_COLUMNS = ["raw_open", "raw_high", "raw_low", "raw_close", "volume", "bond_value", "conv_value",
                 "conv_price", "remain_size", "sina"]

INFO_FIELDS = {
    "SECURITY_CODE": "code", "SECURITY_NAME_ABBR": "name", "CONVERT_STOCK_CODE": "stock_code",
    "LISTING_DATE": "listing_date", "DELIST_DATE": "delist_date", "VALUE_DATE": "value_date",
    "BOND_EXPIRE": "term_years", "PAY_INTEREST_DAY": "pay_day", "INTEREST_RATE_EXPLAIN": "coupon_text",
    "RATING": "rating", "ACTUAL_ISSUE_SCALE": "issue_size", "EXECUTE_REASON_SH": "redeem_reason",
    "NOTICE_DATE_SH": "redeem_notice", "EXECUTE_PRICE_SH": "redeem_price", "INITIAL_TRANSFER_PRICE": "init_conv_price",
}
INFO_DATES = ("listing_date", "delist_date", "value_date", "redeem_notice")
REDEEM_CALL, REDEEM_MATURITY = "4", "5"     # 东方财富 EXECUTE_REASON_SH：4 = 有条件赎回（强赎），5 = 到期赎回
SSE_URL = "https://query.sse.com.cn/commonQuery.do"
SSE_REFERER = "https://bond.sse.com.cn/"
SSE_SQL_NEW = "COMMON_SSE_SJ_ZQSJ_KZZZGTJ_L"
SSE_SQL_OLD = "COMMON_SSEBOND_SCSJ_SCTJ_ZXTJ_KZZZGTJ_CX_L"
SSE_CONV_START_YEAR = 2018
SSE_CONV_COLS = ["code", "date", "conv_rate"]
PACK_EXCLUDED = {"sse_conv.parquet", "sse_conv_meta.json"}


# ---------------- 纯函数（便于测试） ----------------
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _year_no(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    if s in _CN_NUM:
        return _CN_NUM[s]
    if len(s) == 2 and s[0] == "十" and s[1] in _CN_NUM:
        return 10 + _CN_NUM[s[1]]
    return None


def parse_coupons(text: str, years: int | None = None) -> list[float] | None:
    """
    条款里的各年票面利率（%）。常见写法：
    「第一年为0.2%、第二年为0.5%……」「第一年0.30%、第二年0.50%……」「第1年0.3%……」
    「第一年至第六年分别为0.3%、0.5%、1.0%、1.5%、1.8%、2.0%」
    years 为空时按解析出的连续年数（第 1 年到第 N 年）；解析不出或年数对不上时返回 None。
    注意东方财富的 BOND_EXPIRE 对提前赎回的转债是实际存续年数（如 4.663），不能当作期限
    """
    if not isinstance(text, str):
        return None
    text = text.replace("％", "%").replace(" ", "")
    found = {}
    for m in re.finditer(r"第(十[一二三四五六七八九]?|[一二三四五六七八九]|\d{1,2})(?:个计息)?年?(?:度)?[^%第]*?"
                         r"(\d+(?:\.\d+)?)%", text):
        n = _year_no(m.group(1))
        if n and n not in found:
            found[n] = float(m.group(2))
    n = years or len(found)
    if n and len(found) == n and sorted(found) == list(range(1, n + 1)):
        return [found[i] for i in range(1, n + 1)]
    m = re.search(r"(?:至第([一二三四五六七八九十\d]{1,2})年)?[^%]*?分别为(.*)", text)
    if m:
        rates = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)%", m.group(2))]
        n = years or (_year_no(m.group(1)) if m.group(1) else len(rates))
        if n and len(rates) >= n:
            return rates[:n]
    return None


def merge_daily(sina: pd.DataFrame | None, value: pd.DataFrame | None) -> pd.DataFrame:
    """
    新浪日线 + 东方财富价值分析 → 存储格式（日期索引）。
    东方财富有收盘价而新浪缺的日子也保留（开高低收都用收盘价，sina=0 表示这天只有收盘价，回测里不交易）；
    东方财富上市前那几天（收盘价为空）去掉。
    """
    parts = []
    if sina is not None and len(sina):
        s = sina.copy()
        s["date"] = pd.to_datetime(s["date"])
        s = s.set_index("date").sort_index()
        s = s.rename(columns={"open": "raw_open", "high": "raw_high", "low": "raw_low", "close": "raw_close"})
        s = s[["raw_open", "raw_high", "raw_low", "raw_close", "volume"]].apply(pd.to_numeric, errors="coerce")
        s["sina"] = 1.0
        parts.append(s[s["raw_close"] > 0])
    df = parts[0] if parts else pd.DataFrame(columns=["raw_open", "raw_high", "raw_low", "raw_close", "volume",
                                                      "sina"], dtype=float)
    if value is not None and len(value):
        v = value.copy()
        v["date"] = pd.to_datetime(v["DATE"])
        v = v.set_index("date").sort_index()
        v = v[~v.index.duplicated(keep="last")]
        v = v.rename(columns={"FCLOSE": "close_em", "PUREBONDVALUE": "bond_value", "SWAPVALUE": "conv_value",
                              "SWAPPRICE": "conv_price", "SYFE": "remain_size"})
        cols = ["close_em", "bond_value", "conv_value", "conv_price", "remain_size"]
        v = v.reindex(columns=cols).apply(pd.to_numeric, errors="coerce")
        v["remain_size"] = v["remain_size"] / 1e8                     # 元 → 亿元
        extra = v.index.difference(df.index)
        extra = extra[v.loc[extra, "close_em"].notna() & (v.loc[extra, "close_em"] > 0)]
        if len(extra):
            fill = pd.DataFrame(index=extra)
            for c in ("raw_open", "raw_high", "raw_low", "raw_close"):
                fill[c] = v.loc[extra, "close_em"]
            fill["volume"] = float("nan")
            fill["sina"] = 0.0
            df = pd.concat([df, fill]).sort_index() if len(df) else fill
        df = df.join(v[cols[1:]], how="left")
    for c in DAILY_COLUMNS:
        if c not in df.columns:
            df[c] = float("nan")
    df.index.name = "date"
    return df[DAILY_COLUMNS].astype(float)


def process_info(raw: dict) -> dict:
    out = {new: raw.get(old) for old, new in INFO_FIELDS.items()}
    for k in INFO_DATES:
        out[k] = pd.to_datetime(out[k], errors="coerce")
    out["code"] = str(out["code"])
    term = pd.to_numeric(out["term_years"], errors="coerce")
    out["term_years"] = float(term) if pd.notna(term) else None        # 早年的转债有 2.4 年这样的期限
    out["redeem_reason"] = str(out["redeem_reason"]) if pd.notna(out["redeem_reason"]) else ""
    for k in ("issue_size", "redeem_price", "init_conv_price"):
        out[k] = pd.to_numeric(out[k], errors="coerce")
    coupons = parse_coupons(out["coupon_text"])
    out["coupons"] = ",".join(f"{c:g}" for c in coupons) if coupons else ""
    # 到期日：起息日 + 票面利率的年数（提前赎回的转债 BOND_EXPIRE 是实际存续年数，不能用）
    out["maturity"] = out["value_date"] + pd.DateOffset(years=len(coupons))         if coupons and pd.notna(out["value_date"]) else pd.NaT
    return out


def sina_symbol(code: str) -> str:
    return ("sh" if code.startswith("11") else "sz") + code


# ---------------- 网络 ----------------
def fetch_list_rows() -> pd.DataFrame:
    """列表和单债基本信息使用同一份东财报表，每页同时取列表和条款所需字段。"""
    import requests

    fields = [*INFO_FIELDS, "SECURITY_SHORT_NAME"]
    params = {"reportName": "RPT_BOND_CB_LIST", "columns": ",".join(fields),
              "sortColumns": "SECURITY_CODE", "sortTypes": "1", "pageSize": "500",
              "source": "WEB", "client": "WEB"}
    rows = []
    page = 1
    while True:
        def get():
            response = requests.get(EM_REPORT_URL, params={**params, "pageNumber": page}, timeout=20)
            response.raise_for_status()
            return response.json()

        result = net.call("eastmoney_datacenter", get, retries=3, wait=2.0).get("result") or {}
        data = result.get("data")
        if not data:
            raise ValueError(f"Empty Eastmoney convertible bond report page {page} / 东方财富可转债报表第 {page} 页无数据")
        rows.extend(data)
        if page >= int(result["pages"]):
            break
        page += 1
    raw = pd.DataFrame(rows, dtype=object)
    missing = set(fields).difference(raw.columns)
    if missing:
        raise ValueError(f"Missing Eastmoney convertible bond report fields / 东方财富可转债报表缺少字段：{', '.join(sorted(missing))}")
    return raw


def fetch_list() -> pd.DataFrame:
    return list_from_rows(fetch_list_rows())


def list_from_rows(raw: pd.DataFrame) -> pd.DataFrame:
    df = pd.DataFrame({
        "code": raw["SECURITY_CODE"].astype(str), "name": raw["SECURITY_NAME_ABBR"],
        "stock_code": raw["CONVERT_STOCK_CODE"].astype(str), "stock_name": raw["SECURITY_SHORT_NAME"],
        "listing_date": pd.to_datetime(raw["LISTING_DATE"], errors="coerce"),
        "issue_size": pd.to_numeric(raw["ACTUAL_ISSUE_SCALE"], errors="coerce"), "rating": raw["RATING"],
    })
    return df[df["code"].str.match(r"^1[12]\d{4}$")].reset_index(drop=True)


def fetch_daily(code: str) -> pd.DataFrame:
    import akshare as ak

    try:      # 与 ETF / 股票日线共用新浪的限速与暂停（data/net.py）
        return pd.DataFrame(net.call("sina", lambda: ak.bond_zh_hs_cov_daily(symbol=sina_symbol(code)),
                                     retries=3, wait=2.0))
    except (KeyError, TypeError, IndexError):       # 新浪没有这只（返回内容解析不出）
        return pd.DataFrame()


def fetch_value(code: str, since: str | None = None) -> pd.DataFrame:
    """东方财富价值分析，只取需要的字段（全字段约 300 KB/只）；since：只取这天及以后的（增量更新）"""
    import requests
    flt = f'(zcode="{code}")' + (f"(DATE>='{since}')" if since else "")
    params = {"sty": VALUE_FIELDS, "token": EM_TOKEN, "st": "date", "sr": "1", "source": "WEB",
              "type": "RPTA_WEB_KZZ_LS", "filter": flt, "p": "1", "ps": "8000"}

    def get():
        r = requests.get(EM_URL, params=params, timeout=20)
        r.raise_for_status()
        return r.json()
    js = net.call("eastmoney_datacenter", get, retries=3, wait=2.0)
    data = (js.get("result") or {}).get("data") or []
    return pd.DataFrame(data, columns=VALUE_FIELDS.split(",")) if data else pd.DataFrame(columns=VALUE_FIELDS.split(","))


def fetch_values_since(since: str) -> dict[str, pd.DataFrame]:
    """按日期一次分页拉取全市场所有可转债的东方财富价值分析（日常增量只需几页，比逐只请求降频 95%+）"""
    import requests
    cols = VALUE_FIELDS.split(",")
    rows: list[dict] = []
    page = 1
    while True:
        params = {"sty": "ZCODE," + VALUE_FIELDS, "token": EM_TOKEN, "st": "DATE", "sr": "1", "source": "WEB",
                  "type": "RPTA_WEB_KZZ_LS", "filter": f"(DATE>='{since}')", "p": str(page), "ps": "500"}

        def get(p=params):
            r = requests.get(EM_URL, params=p, timeout=20)
            r.raise_for_status()
            return r.json()
        js = net.call("eastmoney_datacenter", get, retries=3, wait=2.0)
        res = js.get("result") or {}
        data = res.get("data") or []
        if not data:
            break
        rows.extend(data)
        if page >= int(res.get("pages") or 1):
            break
        page += 1
    by_code: dict[str, list[dict]] = {}
    for row in rows:
        code = str(row.get("ZCODE") or "")
        if code:
            by_code.setdefault(code, []).append(row)
    return {c: pd.DataFrame(v, columns=cols) for c, v in by_code.items()}


def fetch_info(code: str) -> dict:
    import akshare as ak
    df = net.call("eastmoney_datacenter", lambda: ak.bond_zh_cov_info(symbol=code, indicator="基本信息"),
                  retries=3, wait=2.0)
    if df is None or not len(df):
        raise ValueError(f"no terms for {code} / 没有 {code} 的条款")
    return process_info(df.iloc[0].to_dict())


def _index_frame(dates, opens, closes) -> pd.DataFrame:
    df = pd.DataFrame({"date": pd.to_datetime(dates), "open": pd.to_numeric(opens, errors="coerce"),
                       "close": pd.to_numeric(closes, errors="coerce")})
    df = df.dropna().drop_duplicates("date", keep="last").set_index("date").sort_index()
    return df[df.index.dayofweek < 5]


def fetch_index_csindex(start: str, end: str) -> pd.DataFrame:
    import akshare as ak
    raw = with_retry(lambda: ak.stock_zh_index_hist_csindex(symbol=INDEX_CODE, start_date=start.replace("-", ""),
                                                            end_date=end.replace("-", "")), retries=4, wait=2.0)
    return _index_frame(raw["日期"], raw["开盘"], raw["收盘"])


def fetch_index_em(start: str, end: str) -> pd.DataFrame:
    import akshare as ak
    raw = with_retry(lambda: ak.stock_zh_index_daily_em(symbol="sh" + INDEX_CODE, start_date=start.replace("-", ""),
                                                        end_date=end.replace("-", "")), retries=2, wait=1.0)
    return _index_frame(raw["date"], raw["open"], raw["close"])


def fetch_index_tx(start: str, end: str) -> pd.DataFrame:
    import akshare as ak
    raw = with_retry(lambda: ak.stock_zh_index_daily_tx(symbol="sh" + INDEX_CODE), retries=2, wait=1.0)
    return _index_frame(raw["date"], raw["open"], raw["close"]).loc[start:end]


# 中证官网的历史行情偶尔晚几天入库（2026-11-12、11-13 两天全部指数都没有，实时行情正常），
# 而日历取自这份指数：它缺的日子，转债日线再全也用不上。缺最近几天时依次用这些来源补
INDEX_BACKUPS = (("eastmoney", fetch_index_em), ("tencent", fetch_index_tx))
INDEX_TOL = 0.02                 # 重合日上备用来源与中证官网允许的差（指数保留两位小数）
INDEX_OVERLAP_DAYS = 15          # 备用来源从主来源最后一天往前多取这么多天，用来核对


def extend_index(main: pd.DataFrame | None, backup: pd.DataFrame) -> pd.DataFrame:
    """
    用备用来源补上主来源还没有的最近几天。两边最近 5 个重合日的开盘、收盘都一致才补
    （对不上说明口径不同，不混用）；主来源完全取不到时直接用备用来源
    """
    if main is None or not len(main):
        return backup
    new = backup[backup.index > main.index[-1]]
    both = main.index.intersection(backup.index)[-5:]
    if not len(new) or not len(both):
        return main
    diff = (main.loc[both, ["open", "close"]] - backup.loc[both, ["open", "close"]]).abs()
    return main if (diff > INDEX_TOL).any().any() else pd.concat([main, new])


def expected_index_day(end: str, now: dt.datetime | None = None) -> pd.Timestamp:
    """此刻指数应该已经有的最新一天（不晚于 end）。取不到交易日历时按「18 点后算当天、否则算前一天」的工作日近似"""
    now = now or dt.datetime.now()
    try:
        from ..paper.calendar import latest_expected_day, load_calendar
        day = latest_expected_day(load_calendar(refresh_if_stale=False), now)
    except Exception:  # noqa: BLE001
        day = pd.Timestamp(now.date()) - pd.Timedelta(days=0 if now.hour >= 18 else 1)
        while day.dayofweek >= 5:
            day -= pd.Timedelta(days=1)
    return min(day, pd.Timestamp(end))


def fetch_index(start: str, end: str, primary=None, backups=None, now: dt.datetime | None = None) -> pd.DataFrame:
    """中证转债指数：中证官网为主；它缺最近几天（或连不上）时用备用来源补，只补到此刻应该已有的那天为止"""
    try:
        main, err = (primary or fetch_index_csindex)(start, end), None
    except Exception as e:  # noqa: BLE001
        main, err = None, e
    have = main is not None and len(main) > 0
    last = expected_index_day(end, now)
    if have and main.index[-1] >= last:
        return main
    since = (main.index[-1] - pd.Timedelta(days=INDEX_OVERLAP_DAYS)).strftime("%Y-%m-%d") if have else start
    for _name, fn in (INDEX_BACKUPS if backups is None else backups):
        try:
            out = extend_index(main if have else None, fn(since, last.strftime("%Y-%m-%d")).loc[:last])
        except Exception:  # noqa: BLE001 - 备用来源取不到就试下一个
            continue
        if len(out) and (not have or len(out) > len(main)):
            return out
    if not have and err is not None:
        raise err
    return main


def parse_sse_conv_rows(rows: list[dict], legacy: bool = False) -> pd.DataFrame:
    """解析上交所可转债转股统计行，返回列 [code, date, conv_rate]"""
    if not rows:
        return pd.DataFrame(columns=SSE_CONV_COLS)
    code_k, date_k, rate_k = (
        ("CVTBOND_CODE", "TRADING_DATE", "ZG_PERCENT") if legacy
        else ("BOND_CODE", "TRADE_DATE_CVS", "TOT_CONV_RATE")
    )
    out = []
    for r in rows:
        code = str(r.get(code_k) or "").strip()
        if not re.match(r"^11\d{4}$", code):
            continue
        dt_val = pd.to_datetime(r.get(date_k), errors="coerce")
        rate_val = pd.to_numeric(r.get(rate_k), errors="coerce")
        if pd.isna(dt_val) or pd.isna(rate_val):
            continue
        out.append({"code": code, "date": dt_val, "conv_rate": float(rate_val)})
    if not out:
        return pd.DataFrame(columns=SSE_CONV_COLS)
    return pd.DataFrame(out, columns=SSE_CONV_COLS)


def _fetch_sse_conv_api(year: int, legacy: bool) -> pd.DataFrame:
    import requests
    sql_id = SSE_SQL_OLD if legacy else SSE_SQL_NEW
    year_key = "YEAR" if legacy else "SEARCH_YEAR"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": SSE_REFERER}
    rows: list[dict] = []
    page = 1
    while True:
        params = {
            "sqlId": sql_id, "isPagination": "true",
            "pageHelp.pageSize": "2000", "pageHelp.pageNo": str(page),
            year_key: str(year),
        }

        def get(p=params):
            r = requests.get(SSE_URL, headers=headers, params=p, timeout=20)
            r.raise_for_status()
            return r.json()
        js = net.call("sse", get, retries=3, wait=2.0)
        ph = js.get("pageHelp") or {}
        data = ph.get("data") or []
        if not data:
            break
        rows.extend(data)
        total = int(ph.get("total") or 0)
        page_count = int(ph.get("pageCount") or 1)
        if (total and len(rows) >= total) or page >= page_count:
            break
        page += 1
    df = parse_sse_conv_rows(rows, legacy=legacy)
    return df.drop_duplicates(subset=["code", "date"], keep="last") if len(df) else df


def fetch_sse_conv_year(year: int) -> pd.DataFrame:
    """拉取指定年份的上交所可转债转股统计（2018–2021 旧接口，2022 新旧合并，2023+ 新接口）"""
    if year < SSE_CONV_START_YEAR:
        return pd.DataFrame(columns=SSE_CONV_COLS)
    parts = []
    if year <= 2022:
        parts.append(_fetch_sse_conv_api(year, legacy=True))
    if year >= 2022:
        parts.append(_fetch_sse_conv_api(year, legacy=False))
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.DataFrame(columns=SSE_CONV_COLS)
    df = pd.concat(parts, ignore_index=True)
    return df.drop_duplicates(subset=["code", "date"], keep="last").sort_values(["code", "date"]).reset_index(drop=True)


# ---------------- 存储 ----------------
class CBStore:
    def __init__(self, root: Path = ROOT, fetchers: dict | None = None):
        self.root = Path(root)
        # 测试只替换单债 value 时不自动走真实批量接口
        default_batch = fetch_values_since if not (fetchers and "value" in fetchers and "values_since" not in fetchers) else None
        list_rows = None if fetchers and {"list", "info"}.intersection(fetchers) else fetch_list_rows
        default_sse = (lambda _y: pd.DataFrame(columns=SSE_CONV_COLS)) if fetchers else fetch_sse_conv_year
        self.f = {"list": fetch_list, "daily": fetch_daily, "value": fetch_value, "values_since": default_batch,
                  "list_rows": list_rows, "info": fetch_info, "index": fetch_index,
                  "sse_conv_year": default_sse, **(fetchers or {})}
        (self.root / "daily").mkdir(parents=True, exist_ok=True)

    # ---------- 列表与条款 ----------
    def update_list(self, raw: pd.DataFrame | None = None) -> pd.DataFrame:
        df = self.f["list"]() if raw is None else list_from_rows(raw)
        df.to_parquet(self.root / "list.parquet")
        return df

    def load_list(self) -> pd.DataFrame:
        return pd.read_parquet(self.root / "list.parquet")

    def has_list(self) -> bool:
        return (self.root / "list.parquet").exists()

    def load_info(self) -> pd.DataFrame:
        p = self.root / "info.parquet"
        if not p.exists():
            return pd.DataFrame()
        info = pd.read_parquet(p).set_index("code")
        # 解析规则改进后，旧数据里没解析出的票面利率重新解析一次（不用重新下载）
        miss = info["coupons"].fillna("").eq("") & info["coupon_text"].notna()
        for c in info.index[miss]:
            coupons = parse_coupons(info.at[c, "coupon_text"])
            if coupons:
                info.at[c, "coupons"] = ",".join(f"{x:g}" for x in coupons)
                if pd.notna(info.at[c, "value_date"]):
                    info.at[c, "maturity"] = info.at[c, "value_date"] + pd.DateOffset(years=len(coupons))
        return info

    def update_info(self, codes: list[str], refresh_after: dt.date | None = None, workers: int = 4,
                    progress=None, raw: pd.DataFrame | None = None) -> dict[str, str]:
        """
        条款：新转债都下；已有的只更新还没退市的（转股价下修、强赎公告会变）。
        raw：批量列表中包含的基本信息；单独更新条款时仍可逐只获取
        """
        have = self.load_info()
        today = pd.Timestamp(dt.date.today())
        todo = []
        for c in codes:
            if c not in have.index:
                todo.append(c)
                continue
            delist = have.at[c, "delist_date"]
            if pd.isna(delist) or delist >= today:
                todo.append(c)
        rows, errors = {}, {}
        by_code = raw.drop_duplicates("SECURITY_CODE").set_index("SECURITY_CODE", drop=False).to_dict("index") \
            if raw is not None else None

        def one(c):
            try:
                info = self.f["info"](c) if by_code is None else process_info(by_code[c])
                return c, info, ""
            except Exception as e:  # noqa: BLE001 - 单只失败不影响整体
                return c, None, f"{type(e).__name__}: {e}"
        self._parallel(todo, one, lambda c, r: rows.__setitem__(c, r), errors, workers, progress)
        if rows:
            new = pd.DataFrame(list(rows.values())).set_index("code")
            merged = pd.concat([have[~have.index.isin(new.index)], new]) if len(have) else new
            merged.reset_index().to_parquet(self.root / "info.parquet")
        return errors

    # ---------- 日线 ----------
    def _path(self, code: str) -> Path:
        return self.root / "daily" / f"{code}.parquet"

    def has(self, code: str) -> bool:
        return self._path(code).exists()

    def load(self, code: str) -> pd.DataFrame:
        return pd.read_parquet(self._path(code))

    def _manifest(self) -> dict:
        p = self.root / "manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def _save_manifest(self, m: dict):
        (self.root / "manifest.json").write_text(json.dumps(m, indent=0), encoding="utf-8")

    def wanted(self, start: str) -> list[str]:
        """需要日线的转债：已上市，且退市日不早于 start（退市日未知的也要）"""
        info = self.load_info()
        lst = self.load_list().set_index("code")
        listing = lst["listing_date"]
        if len(info):
            listing = info["listing_date"].reindex(lst.index).fillna(listing)
        delist = info["delist_date"].reindex(lst.index) if len(info) else pd.Series(pd.NaT, index=lst.index)
        ok = listing.notna() & (listing <= pd.Timestamp(dt.date.today())) & \
            (delist.isna() | (delist >= pd.Timestamp(start)))
        return sorted(lst.index[ok])

    def plan(self, codes: list[str], end: str) -> dict[str, str | None]:
        """{代码: 东方财富增量起点（None = 全量）}；已退市且已下完的、今天已更新到 end 的跳过"""
        manifest, info = self._manifest(), self.load_info()
        jobs = {}
        for c in codes:
            if not self.has(c):
                jobs[c] = None
                continue
            checked = manifest.get(c, "")
            delist = info["delist_date"].get(c) if len(info) and c in info.index else None
            if delist is not None and pd.notna(delist) and checked and pd.Timestamp(checked) >= delist - pd.Timedelta(days=10):
                continue                         # 已退市，数据已到退市前
            if checked >= end:
                continue
            jobs[c] = (pd.Timestamp(checked) - pd.Timedelta(days=10)).strftime("%Y-%m-%d") if checked else None
        return jobs

    def update(self, codes: list[str], end: str, workers: int = 3, progress=None) -> dict[str, str]:
        jobs = self.plan(codes, end)
        manifest, errors = self._manifest(), {}
        cutoff = (pd.Timestamp(end) - pd.Timedelta(days=45)).strftime("%Y-%m-%d")
        inc = {c: s for c, s in jobs.items() if s and s >= cutoff}
        batch_values: dict[str, pd.DataFrame] | None = None
        batch_err: Exception | None = None
        if len(inc) >= 5 and self.f.get("values_since"):
            try:
                batch_values = self.f["values_since"](min(inc.values()))
            except Exception as e:  # noqa: BLE001 - 东财批量失败：已熔断时快速失败，否则回退单债请求
                if isinstance(e, net.Paused) or net.paused("eastmoney_datacenter"):
                    batch_err = e
        empty_val = pd.DataFrame(columns=VALUE_FIELDS.split(","))

        def one(c):
            try:
                if batch_err is not None and c in inc:
                    return c, None, f"{type(batch_err).__name__}: {batch_err}"
                sina = self.f["daily"](c)
                value = batch_values.get(c, empty_val) if (batch_values is not None and c in inc) \
                    else self.f["value"](c, jobs[c])
                return c, (sina, value), ""
            except Exception as e:  # noqa: BLE001
                return c, None, f"{type(e).__name__}: {e}"

        def ok(c, data):
            sina, value = data
            since = jobs[c]
            df = merge_daily(sina, value)
            if since and self.has(c):            # 增量：增量起点之前沿用已有数据（东方财富只取了起点之后的）
                old = self.load(c)
                df = pd.concat([old[old.index < pd.Timestamp(since)], df[df.index >= pd.Timestamp(since)]])
            if len(df):
                df.to_parquet(self._path(c), compression="zstd")
                manifest[c] = df.index[-1].strftime("%Y-%m-%d")
            else:
                manifest[c] = end
        self._parallel(list(jobs), one, ok, errors, workers, progress, checkpoint=lambda: self._save_manifest(manifest))
        self._save_manifest(manifest)
        return errors

    # ---------- 指数 ----------
    def update_index(self, start: str, end: str) -> pd.DataFrame:
        df = self.f["index"](start, end)
        try:
            from ..paper.calendar import load_calendar
            cal = load_calendar()
            inside = (df.index >= cal[0]) & (df.index <= cal[-1])
            df = df[~inside | df.index.isin(cal)]          # 中证官网偶尔有节假日的重复行
        except Exception:  # noqa: BLE001 - 取不到日历时只去掉周末
            pass
        if len(df) and self.has_index():                    # 这次取到的起点比已有的晚（只靠备用来源时）：保留已有的前段
            old = self.load_index()
            df = pd.concat([old[old.index < df.index[0]], df])
        df.to_parquet(self.root / "index.parquet")
        return df

    def load_index(self) -> pd.DataFrame:
        return pd.read_parquet(self.root / "index.parquet")

    def has_index(self) -> bool:
        return (self.root / "index.parquet").exists()

    # ---------- 上交所转股统计（仅本地拉取，不打入数据包） ----------
    def has_sse_conv(self) -> bool:
        return (self.root / "sse_conv.parquet").exists()

    def load_sse_conv(self) -> pd.DataFrame:
        p = self.root / "sse_conv.parquet"
        if not p.exists():
            return pd.DataFrame(columns=SSE_CONV_COLS)
        df = pd.read_parquet(p)
        if not len(df):
            return pd.DataFrame(columns=SSE_CONV_COLS)
        df["code"] = df["code"].astype(str)
        df["date"] = pd.to_datetime(df["date"])
        df["conv_rate"] = pd.to_numeric(df["conv_rate"], errors="coerce")
        return df[SSE_CONV_COLS]

    def _sse_conv_done_years(self) -> set[int]:
        p = self.root / "sse_conv_meta.json"
        if not p.exists():
            return set()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return {int(y) for y in data.get("done_years", [])}
        except Exception:  # noqa: BLE001
            return set()

    def _save_sse_conv_done_years(self, years: set[int]):
        p = self.root / "sse_conv_meta.json"
        p.write_text(json.dumps({"done_years": sorted(years)}), encoding="utf-8")

    def update_sse_conv(self, start: str, end: str, progress=None) -> dict[str, str]:
        """按年拉取上交所转股比例：已完结的历史年份只拉一次，当年每次增量更新"""
        y0 = max(SSE_CONV_START_YEAR, int(str(start)[:4]))
        y1 = int(str(end)[:4])
        if y1 < y0:
            return {}
        cur_year = dt.date.today().year
        done_years = self._sse_conv_done_years()
        todo = [y for y in range(y0, y1 + 1) if y >= cur_year or y not in done_years]
        if not todo:
            if progress:
                progress(1, 1)
            return {}
        parts, errors = [], {}
        for i, y in enumerate(todo, start=1):
            try:
                df_y = self.f["sse_conv_year"](y)
                if len(df_y):
                    parts.append(df_y)
                if y < cur_year:
                    done_years.add(y)
            except Exception as e:  # noqa: BLE001
                errors[f"sse_{y}"] = f"{type(e).__name__}: {e}"
            if progress:
                progress(i, len(todo))
        if parts:
            old = self.load_sse_conv()
            merged = pd.concat([old, *parts], ignore_index=True) if len(old) else pd.concat(parts, ignore_index=True)
            merged = merged.drop_duplicates(subset=["code", "date"], keep="last").sort_values(["code", "date"]).reset_index(drop=True)
            merged.to_parquet(self.root / "sse_conv.parquet", compression="zstd")
        elif not self.has_sse_conv():
            pd.DataFrame(columns=SSE_CONV_COLS).to_parquet(self.root / "sse_conv.parquet", compression="zstd")
        self._save_sse_conv_done_years(done_years)
        return errors

    def ready(self) -> bool:
        return self.has_list() and self.has_index() and (self.root / "info.parquet").exists()

    def data_start(self) -> str | None:
        """下载时选的起始日（这天之前退市的转债没有下载，面板不应早于它）"""
        p = self.root / "meta.json"
        return json.loads(p.read_text(encoding="utf-8")).get("start") if p.exists() else None

    def _set_start(self, start: str):
        old = self.data_start()
        (self.root / "meta.json").write_text(json.dumps({"start": min(old, start) if old else start}),
                                             encoding="utf-8")

    # ---------- 并行执行 ----------
    @staticmethod
    def _parallel(todo, one, on_ok, errors, workers, progress=None, checkpoint=None):
        n, done = len(todo), 0
        if not n:
            return
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futures = [ex.submit(one, c) for c in todo]
            for f in as_completed(futures):
                c, data, err = f.result()
                if err:
                    errors[c] = err
                else:
                    on_ok(c, data)
                done += 1
                if checkpoint and done % 20 == 0:
                    checkpoint()
                if progress:
                    progress(done, n)
        retry = [c for c, msg in errors.items() if not msg.startswith("Paused:")]   # 失败的单线程再试一次；已被熔断的跳过
        for c in retry:
            c, data, err = one(c)
            if not err:
                errors.pop(c, None)
                on_ok(c, data)

    # ---------- 一次更新全部 ----------
    def update_all(self, start: str, end: str, workers: int = 3, progress=None) -> dict[str, str]:
        """列表 → 条款 → 指数 → 日线。progress(步骤, 完成数, 总数)"""
        def step(name):
            return (lambda i, n: progress(name, i, n)) if progress else None
        if progress:
            progress("list", 0, 1)
        raw = self.f["list_rows"]() if self.f["list_rows"] else None
        codes = sorted(self.update_list(raw)["code"])
        errors = self.update_info(codes, workers=workers + 1, progress=step("info"), raw=raw)
        if progress:
            progress("index", 0, 1)
        self.update_index("2010-01-01", end)
        errors.update(self.update(self.wanted(start), end, workers=workers, progress=step("daily")))
        errors.update(self.update_sse_conv(start, end, progress=step("sse_conv")))
        self._set_start(start)
        return errors

    # ---------- 数据包：导出 / 导入 ----------
    def export_zip(self) -> bytes:
        """把全部可转债数据打成 zip（parquet 已压缩，zip 只做归档）"""
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for f in sorted(self.root.rglob("*")):
                if f.is_file() and f.name not in PACK_EXCLUDED:
                    z.write(f, f.relative_to(self.root).as_posix())
        return buf.getvalue()

    def import_zip(self, fileobj) -> int:
        """
        导入可转债数据包：覆盖同名文件；进度记录取两边较新的日期。返回导入的转债数量。
        只接受本数据目录结构内的文件，拒绝绝对路径和 ".." 等越界路径。
        """
        import zipfile
        allowed_dirs = {"daily"}
        allowed_files = {"list.parquet", "info.parquet", "index.parquet", "manifest.json", "meta.json"}
        with zipfile.ZipFile(fileobj) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            for n in names:
                parts = Path(n).parts
                ok = (not Path(n).is_absolute() and ".." not in parts and
                      ((len(parts) == 2 and parts[0] in allowed_dirs and n.endswith(".parquet"))
                       or (len(parts) == 1 and parts[0] in allowed_files)))
                if not ok:
                    raise ValueError(f"unexpected file in data pack / 数据包中有不认识的文件: {n}")
            incoming = json.loads(z.read("manifest.json")) if "manifest.json" in names else {}
            for n in names:
                if n != "manifest.json":
                    target = self.root / n
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(n))
        merged = self._manifest()
        for code, d in incoming.items():
            merged[code] = max(d, merged.get(code, ""))
        self._save_manifest(merged)
        return sum(1 for n in names if n.startswith("daily/"))


def today() -> str:
    return dt.date.today().strftime("%Y-%m-%d")
