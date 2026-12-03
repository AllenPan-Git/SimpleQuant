"""
宽基指数的估值（市盈率 TTM、市净率），附在 ETF / 指数日线上

- 来源：乐咕乐股（AKShare 的 stock_index_pe_lg / stock_index_pb_lg 及同源指数估值接口），
  覆盖常见宽基与主流行业指数（历史数据为月末采样 + 最近交易日，没有逐日数据）
- 附到日线上时每天取「当天及以前最近公布的那个值」（月末的值是当天收盘算出的，不含未来信息），
  所以估值一个月才变一次；用来看估值高低（百分位）足够，不适合做短线信号
- ETF 用它跟踪的指数的估值（收录常见宽基与主流 ETF）
"""

import datetime as dt
import logging

import pandas as pd

log = logging.getLogger(__name__)

# 乐咕乐股 AKShare 原生支持的指数：代码 -> AKShare 用的名称
LEGU_AK_INDEXES = {
    "000016": "上证50", "000300": "沪深300", "000009": "上证380", "399673": "创业板50", "000905": "中证500",
    "000010": "上证180", "399324": "深证红利", "399330": "深证100", "000852": "中证1000", "000015": "上证红利",
    "000903": "中证100", "000906": "中证800",
}
# 乐咕乐股同源接口支持的扩展指数：代码 -> (乐咕乐股 indexCode, 中文名)
LEGU_EXTRA_INDEXES = {
    "399006": ("399006.SZ", "创业板指"),
    "000688": ("000688.SH", "科创50"),
    "000510": ("000510.SH", "中证A500"),
    "399986": ("399986.SZ", "中证银行"),
}
INDEXES = {**LEGU_AK_INDEXES, **{k: v[1] for k, v in LEGU_EXTRA_INDEXES.items()}}

# 常见宽基 / 主流 ETF -> 跟踪的指数
ETF_INDEX = {
    # 上证50 (000016)
    "510050": "000016", "510100": "000016", "510710": "000016", "510850": "000016",
    # 沪深300 (000300)
    "510300": "000300", "510310": "000300", "510330": "000300", "159919": "000300",
    "510360": "000300", "510390": "000300", "515330": "000300", "515390": "000300", "159925": "000300",
    # 中证500 (000905)
    "510500": "000905", "510510": "000905", "159922": "000905",
    "510580": "000905", "510590": "000905", "512500": "000905", "512510": "000905",
    # 中证1000 (000852)
    "512100": "000852", "159845": "000852", "560010": "000852", "159629": "000852", "159633": "000852",
    # 创业板50 (399673) & 创业板指 (399006)
    "159949": "399673", "159682": "399673",
    "159915": "399006", "159952": "399006", "159977": "399006",
    # 科创50 (000688)
    "588000": "000688", "588080": "000688", "588050": "000688", "588090": "000688",
    # 中证A500 (000510)
    "512050": "000510", "159338": "000510", "159339": "000510", "560510": "000510", "563360": "000510",
    # 上证180 / 上证380 / 红利 / 深证100 / 中证100 / 中证800 / 中证银行
    "510180": "000010", "510290": "000009", "510880": "000015", "159905": "399324",
    "159901": "399330", "159961": "399330", "159969": "399330",
    "159923": "000903", "512910": "000903",
    "515810": "000906", "515800": "000906",
    "512800": "399986", "512700": "399986", "515020": "399986",
}


def index_of(symbol: str, asset: str) -> str | None:
    """这份数据可以附上哪个指数的估值；没有时 None"""
    code = ETF_INDEX.get(symbol) if asset == "etf" else symbol if asset == "index" else None
    return code if code in INDEXES else None


def _legu_extra_valuation(index_code: str) -> pd.DataFrame:
    """通过乐咕乐股指数接口拉取扩展指数估值（允许仅 PE 或仅 PB 有效）"""
    import py_mini_racer
    import requests
    from akshare.stock_feature.stock_a_pe_and_pb import hash_code, get_cookie_csrf
    from . import net

    js = py_mini_racer.MiniRacer()
    js.eval(hash_code)
    token = js.call("hex", dt.date.today().isoformat()).lower()
    kw = get_cookie_csrf(url="https://legulegu.com/stockdata/sz50-ttm-lyr")

    series = {}
    for col, endpoint, fields in (
        ("pe", "index-basic-pe", ("addTtmPe", "ttmPe")),
        ("pb", "index-basic-pb", ("addPb", "pb")),
    ):
        def _fetch(ep=endpoint):
            r = requests.get(f"https://legulegu.com/api/stockdata/{ep}",
                             params={"token": token, "indexCode": index_code}, **kw)
            r.raise_for_status()
            return r.json()

        payload = net.call("legu", _fetch)
        rows = payload.get("data") if isinstance(payload, dict) else payload
        if not rows:
            continue
        raw = pd.DataFrame(rows)
        val_col = next((f for f in fields if f in raw.columns), None)
        if val_col is None or "date" not in raw.columns:
            continue
        idx = pd.to_datetime(raw["date"], utc=True).dt.tz_convert("Asia/Shanghai").dt.tz_localize(None).dt.normalize()
        s = pd.to_numeric(raw[val_col], errors="coerce")
        s.index = idx
        s = s[~s.index.duplicated(keep="last")].dropna()
        if not s.empty:
            series[col] = s.rename(col)

    if not series:
        raise ValueError(f"no valuation data for {index_code}")
    return pd.concat(series.values(), axis=1).sort_index()


def index_valuation(code: str) -> pd.DataFrame:
    """指数的估值表：index = 日期，列 pe（滚动市盈率）、pb（市净率）"""
    if code in LEGU_EXTRA_INDEXES:
        return _legu_extra_valuation(LEGU_EXTRA_INDEXES[code][0])
    import akshare as ak
    from . import net
    name = LEGU_AK_INDEXES[code]
    pe = net.call("legu", lambda: ak.stock_index_pe_lg(symbol=name))
    pb = net.call("legu", lambda: ak.stock_index_pb_lg(symbol=name))
    out = pd.concat([pe.set_index(pd.to_datetime(pe["日期"]))["滚动市盈率"].rename("pe"),
                     pb.set_index(pd.to_datetime(pb["日期"]))["市净率"].rename("pb")], axis=1)
    out = out.apply(pd.to_numeric, errors="coerce")
    return out[~out.index.duplicated(keep="last")].sort_index()


def attach(df: pd.DataFrame, val: pd.DataFrame) -> pd.DataFrame:
    """每根 K 线取当天及以前最近一次的估值；第一次估值之前为空。原有的 pe / pb 列被替换"""
    out = df.drop(columns=[c for c in ("pe", "pb") if c in df.columns])
    v = val.reindex(val.index.union(out.index)).ffill().reindex(out.index)
    for c in ("pe", "pb"):
        if c in v and v[c].notna().any():
            out[c] = v[c].to_numpy()
    return out


def try_attach(df: pd.DataFrame, symbol: str, asset: str) -> pd.DataFrame:
    """能附上估值就附上（df.attrs["valuation"] = 指数代码）；接口失败只记日志，不影响行情下载"""
    code = index_of(symbol, asset)
    if code is None:
        return df
    try:
        out = attach(df, index_valuation(code))
    except Exception as e:  # noqa: BLE001 - 估值是附加信息
        log.warning("index valuation for %s (%s) failed: %s", symbol, code, e)
        return df
    if "pe" in out.columns or "pb" in out.columns:
        out.attrs = {**df.attrs, "valuation": code}
    return out
