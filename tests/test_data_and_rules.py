import io
import json

import pandas as pd
import pytest

from conftest import make_prices
from simplequant.data import normalize, snapshot_to_bars, resample_bars, library
from simplequant.data.base import exchange_prefix
from simplequant.data.csv_src import CSVSource
from simplequant.engine import BrokerConfig, run_backtest
from simplequant.i18n import render
from simplequant.rules import validate, describe_rule, make_ind
from simplequant import strategies


def test_normalize_chinese_columns():
    raw = pd.DataFrame({"日期": ["2024-01-03", "2024-01-02"], "开盘": [1, 2], "收盘": [1.5, 2.5],
                        "最高": [2, 3], "最低": [1, 2], "成交量": [100, 200], "成交额": [9, 9]})
    df = normalize(raw)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing and df.index.name == "datetime"


@pytest.mark.parametrize("code,ex", [("510300", "sh"), ("600519", "sh"), ("159915", "sz"),
                                     ("000001", "sz"), ("019742", "sh"), ("830799", "bj")])
def test_exchange_prefix(code, ex):
    assert exchange_prefix(code) == ex


def test_snapshot_resample():
    """3 秒快照：累计成交量差分 + 剔除 last=0 的无效快照"""
    t = pd.date_range("2026-01-05 09:30:00", periods=40, freq="3s")
    snap = pd.DataFrame({"code": "019742.SH", "trade_time": t,
                         "last": [0.0] + [100 + i * 0.01 for i in range(39)],
                         "volume": [0] + list(range(10, 400, 10))})
    bars = snapshot_to_bars(snap, "1min")
    assert len(bars) == 2
    first = bars.iloc[0]
    assert bars.index[0] == pd.Timestamp("2026-01-05 09:31:00")   # 区间结束时刻
    assert first["open"] == pytest.approx(100.0) and first["close"] == pytest.approx(100.18)
    assert bars["volume"].sum() == pytest.approx(390)


def test_snapshot_trims_stale_bars_outside_trading():
    """收盘后仍在推送的快照（成交量不再增加）不应生成 K 线"""
    t = pd.date_range("2026-01-05 14:58:00", periods=200, freq="3s")   # 14:58 ~ 15:07:57
    vol = [min(i, 40) * 100 for i in range(200)]                        # 前 2 分钟有成交，之后不变
    bars = snapshot_to_bars(pd.DataFrame({"trade_time": t, "last": 100.0, "volume": vol}), "1min")
    assert bars.index[-1] <= pd.Timestamp("2026-01-05 15:01:00")
    assert (bars["volume"] > 0).all()


def test_csv_source_detects_snapshot_and_kline():
    kline = make_prices(n=30).reset_index()
    buf = io.StringIO(kline.to_csv(index=False))
    assert len(CSVSource().fetch(buf)) == 30

    t = pd.date_range("2026-01-05 09:30:00", periods=100, freq="3s")
    snap = pd.DataFrame({"trade_time": t, "last": 100.0, "volume": range(100)})
    buf = io.StringIO(snap.to_csv())   # 带 pandas 无名索引列
    assert len(CSVSource().fetch(buf, resample="1min")) == 5


def test_resample_bars():
    idx = pd.date_range("2024-01-02 09:31", periods=10, freq="min")
    df = make_prices(n=10)
    df.index = idx
    out = resample_bars(df, "5min")
    assert out["volume"].sum() == pytest.approx(df["volume"].sum())
    assert out["high"].max() == pytest.approx(df["high"].max())


@pytest.fixture
def fake_akshare(monkeypatch):
    """东方财富接口连不上、新浪可用（不联网）；返回东方财富被调用的次数"""
    import akshare as ak
    from simplequant.data import net, sina

    em_calls = []

    def em_down(**kw):
        em_calls.append(kw)
        raise ConnectionError("Remote end closed connection without response")
    bars = pd.DataFrame({"open": 4.0, "high": 4.1, "low": 3.9, "close": 4.05, "volume": 1e6},
                        index=pd.bdate_range("2024-01-02", periods=5))
    monkeypatch.setattr(ak, "fund_etf_hist_em", em_down)
    monkeypatch.setattr(ak, "stock_zh_a_hist", em_down)
    monkeypatch.setattr(sina, "kline", lambda sym, index=False: bars.copy())
    # 新浪复权表：ETF 的 f 恒为 1，u 为累计分红：2024-01-04 除息 0.1（之前还有一次，累计 0.3 → 0.4）
    monkeypatch.setattr(sina, "adjust_table", lambda sym: pd.DataFrame(
        {"f": [1.0, 1.0], "u": [0.3, 0.4]}, index=pd.to_datetime(["2023-06-01", "2024-01-04"])))
    monkeypatch.setattr(net.time, "sleep", lambda s: None)
    return em_calls


def test_akshare_sina_fallback_rebuilds_adjusted_prices(fake_akshare):
    """东方财富连不上：ETF 改用新浪行情 + 新浪累计分红，等比复权（ratio=False 时按东方财富口径加法）；成交量换算成手"""
    from simplequant.data import AKShareSource
    src = AKShareSource()
    raw = src.fetch("510300", "2024-01-01", "2024-01-31", adjust="", asset="etf")
    assert len(raw) == 5 and raw.attrs["provider"] == "sina"
    assert raw["volume"].iloc[0] == pytest.approx(1e4)                       # 1e6 股 = 1e4 手
    hfq = src.fetch("510300", "2024-01-01", "2024-01-31", adjust="hfq", asset="etf")
    assert hfq.attrs["provider"] == "sina+dividends" and hfq.attrs["adjust_method"] == "ratio"
    # 1/4 除息 0.1：因子乘以 前收 / (前收 − 0.1) = 4.05 / 3.95（上市前那次分红在数据之前，不影响）
    assert hfq["close"].round(4).tolist() == [4.05, 4.05, 4.1525, 4.1525, 4.1525]
    qfq = src.fetch("510300", "2024-01-01", "2024-01-31", adjust="qfq", asset="etf")
    assert qfq["close"].round(3).tolist() == [3.95, 3.95, 4.05, 4.05, 4.05]  # 最新价格等于真实价格
    assert (hfq["close"] / qfq["close"]).round(9).nunique() == 1             # 两种复权只差一个比例

    # 加法（改为等比之前开设的模拟盘账户）：1/2、1/3 只经历过第一次分红（+0.3）；1/4 除息当天起累计 +0.4
    add = src.fetch("510300", "2024-01-01", "2024-01-31", adjust="hfq", asset="etf", ratio=False)
    assert add.attrs["adjust_method"] == "additive"
    assert add["close"].round(3).tolist() == [4.35, 4.35, 4.45, 4.45, 4.45]
    add_q = src.fetch("510300", "2024-01-01", "2024-01-31", adjust="qfq", asset="etf", ratio=False)
    assert (add["close"] - add_q["close"]).round(6).nunique() == 1           # 两种复权只差一个常数


def test_sina_etf_share_split(fake_akshare, monkeypatch):
    """新浪 ETF 份额拆分：复权表里累计分红不变的一行，比例按收盘价跳空推算；拆分后的分红按拆分前的份额折算"""
    from simplequant.data import AKShareSource, sina
    bars = pd.DataFrame({"open": 4.0, "high": 4.0, "low": 4.0, "close": [4.0, 4.0, 2.0, 2.0, 1.9],
                         "volume": 1e6}, index=pd.bdate_range("2024-01-02", periods=5))
    monkeypatch.setattr(sina, "kline", lambda sym, index=False: bars.copy())
    # 1/4 一拆二（u 不变），1/8 除息每份 0.1
    monkeypatch.setattr(sina, "adjust_table", lambda sym: pd.DataFrame(
        {"f": 1.0, "u": [0.0, 0.1]}, index=pd.to_datetime(["2024-01-04", "2024-01-08"])))
    src = AKShareSource()
    hfq = src.fetch("510500", "2024-01-01", "2024-01-31", adjust="hfq", asset="etf")
    # 拆分日因子 ×2；1/8 除息因子再 × 2 / 1.9：1.9 × 2 × 2 / 1.9 = 4.0（价格没动，复权价不变）
    assert hfq["close"].round(3).tolist() == [4.0, 4.0, 4.0, 4.0, 4.0]
    qfq = src.fetch("510500", "2024-01-01", "2024-01-31", adjust="qfq", asset="etf")
    assert qfq["close"].round(3).tolist() == [1.9, 1.9, 1.9, 1.9, 1.9]
    # 复权表没有记录的跳空：拒绝这份数据
    monkeypatch.setattr(sina, "adjust_table", lambda sym: pd.DataFrame(columns=["f", "u"]))
    with pytest.raises(RuntimeError, match="跳空"):
        src.fetch("510500", "2024-01-01", "2024-01-31", adjust="hfq", asset="etf")
    assert src.fetch("510500", "2024-01-01", "2024-01-31", adjust="", asset="etf")["close"].iloc[2] == 2.0


def test_eastmoney_paused_after_failure(fake_akshare):
    """东方财富重试后仍连不上：之后直接用新浪，不再每次先等东方财富失败"""
    from simplequant.data import AKShareSource, net
    src = AKShareSource()
    src.fetch("510300", "2024-01-01", "2024-01-31", adjust="", asset="etf")
    assert len(fake_akshare) == 3                                            # 第一次：重试 3 次
    assert net.paused("eastmoney") is not None
    src.fetch("510300", "2024-01-01", "2024-01-31", adjust="hfq", asset="etf")
    src.fetch("600519", "2024-01-01", "2024-01-31", adjust="", asset="stock")
    assert len(fake_akshare) == 3                                            # 暂停期间不再访问
    net.reset("eastmoney")
    src.fetch("510300", "2024-01-01", "2024-01-31", adjust="", asset="etf")
    assert len(fake_akshare) == 6                                            # 恢复后重新优先东方财富


def test_sina_stock_proportional_adjustment(fake_akshare, monkeypatch):
    """新浪股票：等比复权（不复权价 × 后复权因子）；前复权最新价等于真实价；换手率按流通股本算成百分比"""
    from simplequant.data import AKShareSource, sina
    monkeypatch.setattr(sina, "adjust_table", lambda sym: pd.DataFrame(
        {"f": [1.0, 2.0]}, index=pd.to_datetime(["2000-01-01", "2024-01-04"])))
    monkeypatch.setattr(sina, "float_shares", lambda sym: pd.Series([1e8], index=pd.to_datetime(["2000-01-01"])))
    src = AKShareSource()
    hfq = src.fetch("600519", "2024-01-01", "2024-01-31", adjust="hfq", asset="stock")
    assert hfq.attrs["provider"] == "sina+factors" and hfq["raw_close"].eq(4.05).all()
    old = src.fetch("600519", "2024-01-01", "2024-01-31", adjust="hfq", asset="stock", ratio=False)
    assert "raw_close" not in old                                            # 旧模拟盘账户：仍按复权价凑整手
    assert hfq["close"].round(2).tolist() == [4.05, 4.05, 8.1, 8.1, 8.1]
    qfq = src.fetch("600519", "2024-01-01", "2024-01-31", adjust="qfq", asset="stock")
    assert qfq["close"].round(3).tolist() == [2.025, 2.025, 4.05, 4.05, 4.05]
    assert qfq["volume"].iloc[0] == pytest.approx(1e4)
    assert qfq["turnover"].iloc[0] == pytest.approx(1.0)                     # 1e6 / 1e8 = 1%


def test_index_sina_then_csindex(fake_akshare, monkeypatch):
    """指数：新浪优先；新浪没有的（如部分中证指数）用中证官网，节假日起始的重复行去掉、缺失的开高低用收盘价"""
    import akshare as ak
    from simplequant.data import AKShareSource, sina
    src = AKShareSource()
    assert src.fetch("000300", "2024-01-01", "2024-01-31", adjust="", asset="index").attrs["provider"] == "sina"
    assert fake_akshare == []                                                # 指数不访问东方财富

    def no_sina(sym, index=False):
        raise ValueError("Sina has no data")
    monkeypatch.setattr(sina, "kline", no_sina)
    monkeypatch.setattr(ak, "stock_zh_index_hist_csindex", lambda **kw: pd.DataFrame({
        "日期": ["2024-01-01", "2024-01-02", "2024-01-03"], "开盘": [None, None, 10.2], "最高": [None, None, 10.3],
        "最低": [None, None, 10.0], "收盘": [10.1, 10.1, 10.2], "成交量": [5e6, 5e6, 6e6]}))
    df = src.fetch("931151", "2024-01-01", "2024-01-31", adjust="", asset="index")
    assert df.attrs["provider"] == "csindex"
    assert df.index.strftime("%Y-%m-%d").tolist() == ["2024-01-02", "2024-01-03"]
    assert df["open"].iloc[0] == 10.1 and df["volume"].iloc[1] == pytest.approx(6e4)


def test_akshare_all_sources_down(fake_akshare, monkeypatch):
    from simplequant.data import AKShareSource, sina

    def down(sym, index=False):
        raise ConnectionError("sina down")
    monkeypatch.setattr(sina, "kline", down)
    with pytest.raises(RuntimeError, match="各数据接口均无法获取数据") as e:
        AKShareSource().fetch("510300", "2024-01-01", "2024-01-31", adjust="qfq", asset="etf")
    assert "东方财富" in str(e.value) and "新浪财经" in str(e.value)


def test_net_call_retry_and_pause(monkeypatch):
    """只有网络错误才重试；重试后仍失败、或被封（456）时暂停该网站；数据问题不重试也不暂停"""
    from simplequant.data import net
    monkeypatch.setattr(net.time, "sleep", lambda s: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("reset")
        return "ok"
    assert net.call("x", flaky) == "ok" and len(calls) == 3 and net.paused("x") is None

    def bad_data():
        calls.append(1)
        raise ValueError("cannot parse")
    calls.clear()
    with pytest.raises(ValueError):
        net.call("x", bad_data)
    assert len(calls) == 1 and net.paused("x") is None

    def blocked():
        calls.append(1)
        raise net.Blocked("Sina HTTP 456")
    calls.clear()
    with pytest.raises(net.Blocked):
        net.call("sina", blocked)
    assert len(calls) == 1                                                   # 被封：不重试
    with pytest.raises(net.Paused, match="新浪财经近期无法连接"):
        net.call("sina", lambda: "never")


def test_sina_http_status(monkeypatch):
    """新浪：456 / 403 视为被封，404 视为没有这个代码"""
    import requests
    from simplequant.data import net, sina

    class Resp:
        def __init__(self, code):
            self.status_code, self.text = code, "var x={}"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(response=self)
    for code, exc in ((456, net.Blocked), (403, net.Blocked), (404, net.NotFound)):
        monkeypatch.setattr(requests, "get", lambda url, **kw: Resp(code))
        with pytest.raises(exc):
            sina.get("https://example.com")
    assert not net.is_network_error(requests.HTTPError(response=Resp(404)))
    assert net.is_network_error(requests.HTTPError(response=Resp(502)))
    assert sina.symbol_of("000300", "index") == "sh000300" and sina.symbol_of("399006", "index") == "sz399006"
    assert sina.symbol_of("000001", "stock") == "sz000001"


def test_library_records_provider(fake_akshare, tmp_path, monkeypatch):
    from simplequant.data import fetch_to_library
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    monkeypatch.setattr(library.save, "__defaults__", (tmp_path,))
    monkeypatch.setattr(library.exists, "__defaults__", (tmp_path,))
    monkeypatch.setattr(library.list_datasets, "__defaults__", (tmp_path,))
    meta = fetch_to_library("akshare", "510300", "2024-01-01", "2024-01-31", adjust="", asset="etf")
    assert meta.extra["provider"] == "sina"


def test_download_drops_unfinished_intraday_bar(tmp_path, monkeypatch):
    """交易时间内下载日线：数据源返回了当天未走完的 K 线，存进数据库前要去掉"""
    from simplequant.data import SOURCES, fetch_to_library
    from simplequant.paper import calendar as cal_mod
    today = pd.Timestamp("2026-09-29")
    df = make_prices(n=30, start=pd.bdate_range(end=today, periods=30)[0])

    class Fake:
        def fetch(self, symbol, start, end, **kw):
            out = df.copy()
            out.attrs["provider"] = "eastmoney"
            return out
    monkeypatch.setitem(SOURCES, "akshare", Fake())
    monkeypatch.setattr(cal_mod, "load_calendar", lambda *a, **k: df.index)
    monkeypatch.setattr(cal_mod, "latest_expected_day", lambda cal: pd.Timestamp("2026-09-28"))
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    for f in (library.save, library.exists, library.list_datasets):
        monkeypatch.setattr(f, "__defaults__", (tmp_path,))
    meta = fetch_to_library("akshare", "510300", "2026-08-01", "2026-09-29", adjust="hfq", asset="etf")
    assert meta.end == "2026-09-28" and meta.rows == 29
    assert library.load(meta.id, tmp_path).index[-1] == pd.Timestamp("2026-09-28")


def test_download_merges_overlapping_pieces(tmp_path, monkeypatch):
    """同一标的分段下载：区间重叠且重叠日价格一致的拼成一份；对不上的、首尾相接没重叠的不拼并说明原因；隔得远的不提"""
    from simplequant.data import SOURCES, fetch_to_library
    from simplequant.paper import calendar as cal_mod
    full = make_prices(n=200, start="2025-01-02")
    scale = {"v": 1.0}

    class Fake:
        def fetch(self, symbol, start, end, **kw):
            out = full.loc[start:end].copy()
            for c in ("open", "high", "low", "close"):
                out[c] *= scale["v"]
            out.attrs.update(provider="eastmoney+dividends", adjust_method="ratio")
            return out
    monkeypatch.setitem(SOURCES, "akshare", Fake())
    monkeypatch.setattr(cal_mod, "latest_expected_day", lambda cal: full.index[-1])
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    for f in (library.save, library.exists, library.list_datasets, library.load, library.delete):
        monkeypatch.setattr(f, "__defaults__", (tmp_path,))
    get = lambda s, e, sym="510300": fetch_to_library("akshare", sym, s, e, adjust="hfq", asset="etf")  # noqa: E731

    a = get("2025-01-02", "2025-02-28")
    c = get("2025-05-01", "2025-06-30")
    assert a.merged == [] and c.merged == [] and c.unmerged == []          # 隔了两个月：各自一份，不提示
    b = get("2025-02-20", "2025-05-10")                                    # 与两边都重叠：三段拼成一份
    assert {m.id for m in b.merged} == {a.id, c.id} and (b.start, b.end) == ("2025-01-02", "2025-06-30")
    assert {m.id for m in library.list_datasets()} == {b.id}
    assert library.resolve(a.id) == b.id and library.resolve(c.id) == b.id
    pd.testing.assert_frame_equal(library.load(b.id), full.loc["2025-01-02":"2025-06-30"], check_freq=False)

    d = get("2025-07-01", "2025-08-29")                                    # 首尾相接、没有重叠的日子：无法核对
    assert d.merged == [] and [(m.id, r) for m, r in d.unmerged] == [(b.id, "gap")]
    scale["v"] = 1.1                                                       # 重叠日价格对不上（如前复权中间分过红）
    e = get("2025-08-01", "2025-09-30")
    assert e.merged == [] and [(m.id, r) for m, r in e.unmerged] == [(d.id, "mismatch")]
    assert {m.id for m in library.list_datasets()} == {b.id, d.id, e.id}
    other = get("2025-06-01", "2025-07-31", sym="510500")                  # 别的代码不受影响
    assert other.merged == [] and other.unmerged == []


def test_merge_library_joins_existing_pieces(tmp_path, monkeypatch):
    """合并数据库里已有的分段数据：能拼的拼，对不上的、首尾相接的列出原因；按钮只在有候选时出现"""
    from simplequant.data import has_merge_candidates, merge_library
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    for f in (library.save, library.exists, library.list_datasets, library.load, library.delete):
        monkeypatch.setattr(f, "__defaults__", (tmp_path,))
    full = make_prices(n=200, start="2025-01-02")

    def put(s, e, sym="510300", scale=1.0):
        df = full.loc[s:e].copy()
        df[["open", "high", "low", "close"]] *= scale
        m = library.DatasetMeta(id=library.make_id("akshare", sym, "1d", "hfq", s, e), name=sym, symbol=sym,
                                source="akshare", freq="1d", adjust="hfq",
                                extra={"asset": "etf", "adjust_method": "ratio"})
        return library.save(df, m)
    a = put("2025-01-02", "2025-03-31")
    assert not has_merge_candidates(library.list_datasets())
    put("2025-06-02", "2025-07-31")                                        # 隔两个月：不是候选
    assert not has_merge_candidates(library.list_datasets())
    b = put("2025-03-03", "2025-05-30")
    assert has_merge_candidates(library.list_datasets())
    c = put("2025-08-01", "2025-09-30", sym="510500")
    d = put("2025-09-15", "2025-10-15", sym="510500", scale=1.1)           # 对不上

    merged, problems = merge_library()
    assert len(merged) == 1
    out, parts = merged[0]
    assert {m.id for m in parts} == {a.id, b.id} and (out.start, out.end) == ("2025-01-02", "2025-05-30")
    # 合并后 05-30 与 06-02 那份只隔 3 天、没有重叠：无法核对；510500 两份重叠日对不上
    assert sorted((x.symbol, r) for x, _, r in problems) == [("510300", "gap"), ("510500", "mismatch")]
    assert library.resolve(a.id) == library.resolve(b.id) == out.id
    assert not [m for m in library.list_datasets() if m.symbol == "510300" and m.id in (a.id, b.id)]
    assert {c.id, d.id} <= {m.id for m in library.list_datasets()}


def test_update_library_appends_to_latest(tmp_path, monkeypatch):
    """更新到最新：从最后一天补到今天，旧 id 指向新数据；已到最新的不联网；最后一天对不上的不改；本地数据跳过"""
    from simplequant.data import SOURCES, update_library, update_dataset, can_update, valuation
    from simplequant.paper import calendar as cal_mod
    monkeypatch.setattr(valuation, "try_attach", lambda df, *a, **kw: df)
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    for f in (library.save, library.exists, library.list_datasets, library.load, library.delete):
        monkeypatch.setattr(f, "__defaults__", (tmp_path,))
    full = make_prices(n=200, start="2025-01-02")
    last = {"day": full.index[-1]}
    scale, calls = {"510500": 1.1}, []

    class Fake:
        def fetch(self, symbol, start, end, **kw):
            calls.append((symbol, start, kw.get("ratio")))
            out = full.loc[start:end].copy()
            out[["open", "high", "low", "close"]] *= scale.get(symbol, 1.0)
            out.attrs.update(provider="eastmoney+dividends", adjust_method="ratio")
            return out
    monkeypatch.setitem(SOURCES, "akshare", Fake())
    monkeypatch.setattr(cal_mod, "load_calendar", lambda *a, **k: full.index)
    monkeypatch.setattr(cal_mod, "latest_expected_day", lambda cal: last["day"])

    def put(sym, e, source="akshare"):
        s = full.index[0].strftime("%Y-%m-%d")
        m = library.DatasetMeta(id=library.make_id(source, sym, "1d", "hfq", s, e), name=sym, symbol=sym,
                                source=source, freq="1d", adjust="hfq",
                                extra={"asset": "etf", "adjust_method": "ratio"})
        return library.save(full.loc[s:e], m)
    a = put("510300", "2025-06-30")
    b = put("510500", "2025-06-30")                                        # 补来的数据价格对不上
    c = put("159915", "2025-06-30", source="csv")                          # 本地导入：不参与
    assert not can_update(c)

    res = {m.symbol: (st, new) for m, st, new in update_library(today="2026-01-01")}
    assert set(res) == {"510300", "510500"} and calls[0][1:] == ("2025-06-30", True)
    st, new = res["510300"]
    assert st == "updated" and new.end == full.index[-1].strftime("%Y-%m-%d") and library.resolve(a.id) == new.id
    pd.testing.assert_frame_equal(library.load(new.id), full, check_freq=False)
    assert res["510500"][0] == "mismatch" and library.exists(b.id)        # 原数据不动，也不多出一小段
    assert {m.symbol for m in library.list_datasets()} == {"510300", "510500", "159915"}

    calls.clear()
    assert update_dataset(new)[0] == "latest" and calls == []              # 已有最近一个收盘日：不联网
    last["day"] = full.index[-1] + pd.Timedelta(days=1)                    # 该有新数据了，但数据源还没给
    assert update_dataset(new)[0] == "latest" and len(calls) == 1


def test_library_roundtrip(tmp_path):
    df = make_prices(n=20)
    meta = library.DatasetMeta(id=library.make_id("csv", "x", "1d", "", "a", "b"), name="X",
                               symbol="x", source="csv", freq="1d")
    library.save(df, meta, tmp_path)
    assert library.list_datasets(tmp_path)[0].rows == 20
    pd.testing.assert_frame_equal(library.load(meta.id, tmp_path), df, check_freq=False)
    library.delete(meta.id, tmp_path)
    assert library.list_datasets(tmp_path) == []


def test_validate_rule():
    assert validate({"buy": {"conditions": []}}) == ["买入条件至少需要一条"]
    assert validate({"buy": {"conditions": []}}, "en") == ["At least one buy condition is required"]
    bad = {"buy": {"conditions": [{"left": {"ind": "pnl_pct"}, "op": "cross_above", "right": {"value": 1}}]}}
    assert any("持仓收益率" in e for e in validate(bad))
    bad2 = {"buy": {"conditions": [{"left": {"value": 1}, "op": "foo", "right": {"ind": "nope"}}]}}
    assert len(validate(bad2)) == 3


def test_describe_rule():
    rule = {"buy": {"logic": "all", "conditions": [
        {"left": make_ind("macd"), "op": "cross_above", "right": make_ind("macd", ) | {"line": "dea"}}]},
        "sell": {"logic": "any", "conditions": []}, "position_pct": 80}
    text = describe_rule(rule)
    assert "MACD(12,26,9)·DIF 上穿 MACD(12,26,9)·DEA" in text
    assert "仓位】80%" in text


def _close_condition(op, threshold):
    return {"left": make_ind("close"), "op": op, "right": {"value": threshold}}


def _run_rule_logs(close, buy, **rule):
    prices = pd.DataFrame({column: close for column in ("open", "high", "low", "close")},
                          index=pd.bdate_range("2024-01-02", periods=len(close)))
    prices["volume"] = 1e6
    spec = {"kind": "rule", "rule": {"buy": buy, "position_pct": 80, **rule}}
    return run_backtest({"asset": prices}, *strategies.resolve(spec), broker=BrokerConfig(price_limit=False))


@pytest.mark.parametrize("second_threshold,zh,en", [
    (11, "收盘价 大于 9", "Close > 9"),
    (8, "收盘价 大于 9；收盘价 大于 8", "Close > 9; Close > 8"),
])
def test_rule_any_buy_log_lists_only_matched_conditions(second_threshold, zh, en):
    buy = {"logic": "any", "conditions": [_close_condition(">", 9), _close_condition(">", second_threshold)]}
    result = _run_rule_logs([10.0, 10.0, 10.0], buy)
    [(key, kwargs)] = [(key, kwargs) for _, key, kwargs in result.logs if key == "log.buy"]
    assert render(key, kwargs, lang="zh").endswith(f"满足买入规则：{zh}")
    assert render(key, kwargs, lang="en").endswith(f"buy rule met: {en}")


def test_rule_all_sell_log_lists_every_condition():
    buy = {"conditions": [_close_condition(">", 9)]}
    sell = {"logic": "all", "conditions": [_close_condition("<", 9), _close_condition("<", 8)]}
    result = _run_rule_logs([10.0, 8.5, 7.0, 7.0], buy, sell=sell)
    [(when, key, kwargs)] = [log for log in result.logs if log[1] == "log.sell"]
    assert when == pd.Timestamp("2024-01-04")
    assert render(key, kwargs, lang="zh").endswith("满足卖出规则：收盘价 小于 9 并且 收盘价 小于 8")
    assert render(key, kwargs, lang="en").endswith("sell rule met: Close < 9 AND Close < 8")


def test_rule_signal_add_log_and_pending_reason_round_trip():
    from simplequant.paper.runner import _reason

    buy = {"logic": "any", "conditions": [_close_condition("<", 11), _close_condition(">", 11)]}
    result = _run_rule_logs([10.0, 11.0, 12.0], buy, scale={"adds": 1, "when": "signal"})
    [_, (key, kwargs)] = [(key, kwargs) for _, key, kwargs in result.logs if key == "log.buy"]
    [pending] = result.pending
    saved_reason = json.loads(json.dumps(_reason(pending["reason"])))
    for lang, expected in (("zh", "分批建仓，第 1 次加仓（触发条件：收盘价 大于 11）"),
                           ("en", "scale in, add #1 (triggered: Close > 11)")):
        assert render(key, kwargs, lang=lang).endswith(expected)
        assert render(*saved_reason, lang=lang) == expected


def test_legacy_rule_reasons_still_render():
    assert render("reason.rule_buy", {}, lang="zh") == "满足买入规则"
    assert render("reason.rule_sell", {}, lang="en") == "sell rule met"
    assert render("reason.rule_add", {"k": 1}, lang="zh") == "分批建仓，第 1 次加仓"


def test_strategy_store(tmp_path):
    spec = {"kind": "template", "template": "sma_cross", "params": {"fast": 10}}
    strategies.save_strategy("我的/均线", spec, tmp_path)
    assert strategies.list_strategies(tmp_path) == {"我的/均线": spec}
    strategies.delete_strategy("我的/均线", tmp_path)
    assert strategies.list_strategies(tmp_path) == {}


def test_validate_and_describe_pacing():
    """连续 N 根 K 线、冷却期、分批建仓的校验与说明"""
    def rule(**extra):
        c = {"left": make_ind("close"), "op": ">", "right": make_ind("sma", period=20)}
        c.update(extra.pop("cond", {}))
        return {"buy": {"logic": "all", "conditions": [c]}, "sell": {"conditions": []}, "position_pct": 90, **extra}
    assert validate(rule(cond={"days": 3}, cooldown=5, scale={"adds": 2, "when": "gain", "pct": 3})) == []
    assert validate(rule(scale={"adds": 1, "when": "signal"})) == []
    assert validate(rule(cond={"days": 0}))
    assert validate(rule(cond={"days": 2.5}))
    assert validate(rule(cond={"days": 2, "op": "cross_above"}))              # 上穿不能连续
    assert validate(rule(cond={"days": 2, "left": {"ind": "pnl_pct"}, "right": {"value": 5}}))
    assert validate(rule(cooldown=-1)) and validate(rule(cooldown=1000))
    assert validate(rule(scale={"adds": 0, "when": "gain", "pct": 3}))
    assert validate(rule(scale={"adds": 2, "when": "later"}))
    assert validate(rule(scale={"adds": 2, "when": "drop"}))                  # 下跌加仓要给幅度
    text = describe_rule(rule(cond={"days": 3}, cooldown=5, scale={"adds": 2, "when": "drop", "pct": 4}))
    assert "（连续 3 根 K 线）" in text and "卖出后 5 根 K 线内不再买入" in text
    assert "仓位分 3 份" in text and "比上次买入时下跌 4%" in text
    en = describe_rule(rule(cond={"days": 3}, scale={"adds": 1, "when": "signal"}), "en")
    assert "for 3 bars in a row" in en and "buy conditions are met again" in en


def test_tunables_include_pacing():
    spec = {"kind": "rule", "rule": {
        "buy": {"logic": "all", "conditions": [{"left": make_ind("close"), "op": ">", "right": make_ind("sma"), "days": 3}]},
        "sell": {"conditions": []}, "position_pct": 90, "cooldown": 5, "scale": {"adds": 2, "when": "gain", "pct": 3}}}
    paths = {tb.path: tb for tb in strategies.tunables(spec)}
    assert paths["rule.buy.conditions.0.days"].is_int and paths["rule.cooldown"].value == 5
    assert paths["rule.scale.adds"].max == 5 and not paths["rule.scale.pct"].is_int
    plain = {"kind": "rule", "rule": {**spec["rule"], "cooldown": 0, "scale": None}}
    plain["rule"]["buy"]["conditions"][0]["days"] = 1
    assert not {"rule.cooldown", "rule.scale.adds", "rule.buy.conditions.0.days"} & {tb.path for tb in strategies.tunables(plain)}


# ---------------- 等比复权（东方财富不复权 × 复权因子） ----------------
def _em_frame(close, adjust_offset=0.0):
    days = pd.bdate_range("2024-01-02", periods=len(close))
    return pd.DataFrame({"日期": days.strftime("%Y-%m-%d"), "开盘": close, "最高": close, "最低": close,
                         "收盘": [c + adjust_offset for c in close], "成交量": 1e4})


def test_eastmoney_raw_times_factors(monkeypatch):
    """东方财富可用：股票 = 不复权 × BaoStock 后复权因子，ETF = 不复权 + 新浪累计分红；都取不到因子时退回东方财富的加法复权并标记"""
    import akshare as ak
    from simplequant.data import AKShareSource, net, sina, ratio_adjust
    monkeypatch.setattr(net.time, "sleep", lambda s: None)
    close = [10.0, 10.0, 9.0, 9.0, 9.9]
    calls = []

    def em(symbol, period, start_date, end_date, adjust):
        calls.append((symbol, start_date, adjust))
        return _em_frame([c + 0.1 for c in close] if adjust else close)     # 复权价：加法，统一 +0.1
    monkeypatch.setattr(ak, "stock_zh_a_hist", em)
    monkeypatch.setattr(ak, "fund_etf_hist_em", em)
    days = pd.bdate_range("2024-01-02", periods=5)
    monkeypatch.setattr(ratio_adjust, "stock_factor", lambda sym, dates: pd.Series([1, 1, 1.1, 1.1, 1.1], index=dates[:5]))
    src = AKShareSource()
    hfq = src.fetch("600519", "2024-01-01", "2024-01-31", adjust="hfq", asset="stock")
    assert hfq.attrs["provider"] == "eastmoney+factors" and hfq.attrs["adjust_method"] == "ratio"
    assert hfq["close"].round(2).tolist() == [10.0, 10.0, 9.9, 9.9, 10.89]
    assert hfq["raw_close"].tolist() == close                                # 附上不复权收盘价（按真实股价凑整手）
    assert calls[-1] == ("600519", "20240101", "")                           # 取的是不复权行情

    # ETF：不复权行情取全部历史（因子从上市第一天起算）；1/4 除息 1.0：因子 × 10 / 9
    monkeypatch.setattr(sina, "adjust_table", lambda sym: pd.DataFrame({"f": [1.0], "u": [1.0]},
                                                                     index=pd.to_datetime(["2024-01-04"])))
    etf = src.fetch("510880", "2024-01-03", "2024-01-31", adjust="hfq", asset="etf")
    assert etf.attrs["provider"] == "eastmoney+dividends" and calls[-1][1] == "19900101"
    assert etf.index[0] == days[1]                                           # 结果仍按所选区间截取
    assert etf["close"].round(3).tolist() == [10.0, 10.0, 10.0, 11.0]

    # BaoStock 与新浪都取不到：退回东方财富的加法复权
    def down(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(ratio_adjust, "stock_factor", down)
    monkeypatch.setattr(sina, "kline", down)
    add = src.fetch("600519", "2024-01-01", "2024-01-31", adjust="hfq", asset="stock")
    assert add.attrs["provider"] == "eastmoney" and add.attrs["adjust_method"] == "additive"
    assert "raw_close" not in add
    assert add["close"].round(2).tolist() == [10.1, 10.1, 9.1, 9.1, 10.0]


def test_ratio_factor_matches_true_returns():
    """等比因子：每天复权价的涨跌 = 真实涨跌（拆分当天连续，除息当天按除息参考价再投资）"""
    from simplequant.data.ratio_adjust import etf_factor, apply
    raw = pd.DataFrame({c: [2.0, 2.2, 1.1, 1.0, 1.05] for c in ("open", "high", "low", "close")},
                       index=pd.bdate_range("2024-01-02", periods=5))
    table = pd.DataFrame({"f": 1.0, "u": [0.0, 0.05]}, index=pd.to_datetime(["2024-01-04", "2024-01-06"]))
    f = etf_factor(raw, table)                                                # 1/4 一拆二；1/6 是周六，1/8 除息 0.05
    out = apply(raw, f, "hfq")["close"]
    assert out.pct_change().tolist()[1:] == pytest.approx([0.1, 0.0, 1.0 / 1.1 - 1, 1.05 / (1.0 - 0.05) - 1])
    assert apply(raw, f, "qfq")["close"].iloc[-1] == pytest.approx(1.05)


def test_is_additive():
    from simplequant.data.library import DatasetMeta
    from simplequant.data.ratio_adjust import is_additive

    def m(adjust="hfq", source="akshare", **extra):
        return DatasetMeta(id="x", name="x", symbol="510300", source=source, freq="1d", adjust=adjust,
                           extra={"asset": "etf", **extra})
    assert is_additive(m(provider="eastmoney"))                              # 旧数据
    assert is_additive(m(provider="sina+dividends"))                         # 旧的新浪 ETF 也是加法
    assert not is_additive(m(provider="sina+factors", asset="stock"))        # 新浪股票本来就是等比
    assert not is_additive(m(provider="eastmoney+dividends", adjust_method="ratio"))
    assert is_additive(m(provider="eastmoney", adjust_method="additive"))    # 新版取不到因子
    assert not is_additive(m(adjust=""))                                     # 不复权
    assert not is_additive(m(source="baostock"))
    assert not is_additive(m(asset="index"))


def test_baostock_attach_raw():
    from simplequant.data.baostock_src import attach_raw
    df = pd.DataFrame({"close": [30.0, 31.0, 32.0]}, index=pd.bdate_range("2024-01-02", periods=3))
    raw = pd.DataFrame({"date": ["2024-01-02", "2024-01-03", "2024-01-03"], "close": ["10", "10.3", "10.4"]})
    out = attach_raw(df, raw)
    assert out["raw_close"].iloc[:2].tolist() == [10.0, 10.4] and pd.isna(out["raw_close"].iloc[2])


def test_download_replaces_older_dataset_it_covers(tmp_path, monkeypatch):
    """重新下载 / 更新到最新：同一数据源、代码、周期、复权且区间在新数据之内的旧数据被替换，界面记住的旧 id 改用新的；
    区间更长的、复权不同的保留；新数据退回加法复权时不替换等比的旧数据"""
    from simplequant.data import SOURCES, fetch_to_library
    from simplequant.paper import calendar as cal_mod
    from ui.shared import dataset_label
    full = make_prices(n=200, start="2025-01-02")
    method = {"v": "ratio"}

    class Fake:
        def fetch(self, symbol, start, end, **kw):
            out = full.loc[start:end].copy()
            out.attrs.update(provider="eastmoney+dividends" if method["v"] == "ratio" else "eastmoney", adjust_method=method["v"])
            return out
    monkeypatch.setitem(SOURCES, "akshare", Fake())
    monkeypatch.setattr(cal_mod, "latest_expected_day", lambda cal: full.index[-1])
    monkeypatch.setattr(library, "LIB_DIR", tmp_path)
    for f in (library.save, library.exists, library.list_datasets, library.load, library.delete):
        monkeypatch.setattr(f, "__defaults__", (tmp_path,))

    def old(start, end, adjust="hfq", extra=None):          # 1.5.0 之前下载的：没有 adjust_method = 加法
        m = library.DatasetMeta(id=library.make_id("akshare", "510300", "1d", adjust, start, end), name="510300 沪深300ETF",
                                symbol="510300", source="akshare", freq="1d", adjust=adjust,
                                extra=extra or {"asset": "etf", "provider": "sina+dividends"})
        return library.save(full.loc[start:end], m)
    a = old("2025-02-03", "2025-06-30")
    longer = old("2025-01-02", "2025-06-30")                # 开始得更早：新数据没覆盖，保留
    qfq = old("2025-02-03", "2025-06-30", adjust="qfq")
    assert "后复权（加法）" in dataset_label(a, "zh") and "前复权（加法）" in dataset_label(qfq, "zh")

    new = fetch_to_library("akshare", "510300", "2025-02-01", "2025-09-30", adjust="hfq", asset="etf")
    ids = {m.id for m in library.list_datasets()}
    assert a.id not in ids and {new.id, longer.id, qfq.id} <= ids
    assert library.resolve(a.id) == new.id and library.resolve(longer.id) == longer.id
    assert "加法" not in dataset_label(new, "zh")

    method["v"] = "additive"                                # 取不到复权因子退回加法：不替换等比的
    newer = fetch_to_library("akshare", "510300", "2025-02-01", "2025-10-15", adjust="hfq", asset="etf")
    assert {new.id, newer.id} <= {m.id for m in library.list_datasets()}
    assert [m.id for m in newer.merged] == [longer.id]     # 同为加法、区间重叠：与 longer 拼成一份，不与等比的 new 拼
    assert newer.start == "2025-01-02" and library.resolve(longer.id) == newer.id
    method["v"] = "ratio"                                   # 再下载一次等比：两份都被替换，旧 id 一路指到最新
    latest = fetch_to_library("akshare", "510300", "2025-01-02", "2025-10-20", adjust="hfq", asset="etf")
    assert {m.id for m in library.list_datasets()} == {latest.id, qfq.id}
    assert library.resolve(a.id) == latest.id and library.resolve(new.id) == latest.id


def test_sort_by_symbol_stable_across_updates():
    metas = [
        library.DatasetMeta(id="id4", name="科创50", symbol="588000", source="akshare", freq="1d", adjust="hfq", created="2026-12-03"),
        library.DatasetMeta(id="id3", name="自定义", symbol="AAPL", source="csv", freq="1d", adjust="", created="2026-12-02"),
        library.DatasetMeta(id="id2", name="创业板", symbol="159915", source="akshare", freq="1d", adjust="hfq", created="2026-12-01"),
        library.DatasetMeta(id="id1", name="沪深300", symbol="000300", source="akshare", freq="1d", adjust="hfq", created="2026-12-03"),
        library.DatasetMeta(id="id5", name="沪深300ETF", symbol="510300", source="akshare", freq="1d", adjust="hfq", created="2026-11-30"),
    ]
    ordered = [m.symbol for m in library.sort_by_symbol(metas)]
    assert ordered == ["000300", "159915", "510300", "588000", "AAPL"]


def test_rule_mult_and_dd_from_high_atr_validation():
    from simplequant.rules import describe_ind, make_ind, validate
    from ui.shared import clean

    good = {
        "buy": {"logic": "all", "conditions": [
            {"left": make_ind("volume"), "op": ">", "right": {**make_ind("vol_ma", period=20), "mult": 2.0}}]},
        "sell": {"logic": "any", "conditions": [
            {"left": make_ind("dd_from_high_atr", period=14), "op": ">", "right": {"value": 2}}]},
    }
    assert validate(good) == []
    assert describe_ind({**make_ind("vol_ma", period=20), "mult": 2.0}, "zh") == "2×均量(20)"
    assert describe_ind({**make_ind("vol_ma", period=20), "mult": 1.0}, "zh") == "均量(20)"
    assert "持仓最高点回撤(ATR倍数)(14)" in describe_ind(make_ind("dd_from_high_atr", period=14), "zh")

    # mult <= 0 或非数值应报错
    for bad_m in (0, -1.5, True, "2"):
        bad = {"buy": {"logic": "all", "conditions": [
            {"left": make_ind("close"), "op": ">", "right": {**make_ind("sma", period=20), "mult": bad_m}}]}}
        assert validate(bad)

    # dd_from_high_atr 属于持仓指标：不允许上穿/下穿，不允许连续 N 根 K 线
    assert validate({"buy": good["buy"], "sell": {"conditions": [
        {"left": make_ind("dd_from_high_atr", period=14), "op": "cross_above", "right": {"value": 2}}]}})
    assert validate({"buy": good["buy"], "sell": {"conditions": [
        {"left": make_ind("dd_from_high_atr", period=14), "op": ">", "right": {"value": 2}, "days": 2}]}})
    assert validate({"buy": good["buy"], "sell": {"conditions": [
        {"left": {"ind": "dd_from_high_atr", "params": {"period": 0}}, "op": ">", "right": {"value": 2}}]}})

    # clean() 应去掉默认的 mult=1，保留非 1 的倍数
    cleaned = clean({
        "buy": {"logic": "all", "conditions": [
            {"_id": "a", "left": make_ind("close"), "op": ">", "right": {**make_ind("sma", period=20), "mult": 1.0}},
            {"_id": "b", "left": make_ind("volume"), "op": ">", "right": {**make_ind("vol_ma", period=20), "mult": 1.5}},
        ]},
        "sell": {"logic": "any", "conditions": []},
    })
    assert "mult" not in cleaned["buy"]["conditions"][0]["right"]
    assert cleaned["buy"]["conditions"][1]["right"]["mult"] == 1.5

