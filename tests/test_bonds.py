"""
可转债：条款解析、日线合并、付息复权、涨跌幅、强赎 / 退市卖出、每手 10 张、选股条件
数据用合成的（不联网）；下载流程用替身接口跑一遍
"""

import numpy as np
import pandas as pd
import pytest

from simplequant.bonds.store import CBStore, parse_coupons, merge_daily, process_info
from simplequant.bonds.panel import (build_cb_panel, coupon_events, adj_factor, rating_score, cb_filters,
                                     CB_DEFAULT_FILTERS, FIRST_DAY_UP)
from simplequant.engine import BrokerConfig
from simplequant.stocks import run_selection, factors_for, FACTORS
from simplequant.stocks.selection import eligible_mask


# ---------------- 条款与日线 ----------------
@pytest.mark.parametrize("text, expect", [
    ("本次发行可转债票面利率:第一年为0.2%、第二年为0.5%、第三年为1.0%、第四年为1.5%、第五年为1.8%、第六年为2.0%。",
     [0.2, 0.5, 1.0, 1.5, 1.8, 2.0]),
    ("第一年0.30%、第二年0.50%、第三年1.00%、第四年1.50%、第五年1.80%、第六年2.00%。", [0.3, 0.5, 1.0, 1.5, 1.8, 2.0]),
    ("第一年至第六年分别为0.3%、0.5%、1.0%、1.5%、1.8%、2.0%", [0.3, 0.5, 1.0, 1.5, 1.8, 2.0]),
    ("第1年0.4%，第2年0.6%，第3年1.0%，第4年1.5%，第5年2.0%", [0.4, 0.6, 1.0, 1.5, 2.0]),
    ("票面利率为1.0%", None), (None, None),
])
def test_parse_coupons(text, expect):
    assert parse_coupons(text) == expect


def test_process_info_uses_coupon_years_for_maturity():
    """提前赎回的转债东方财富 BOND_EXPIRE 是实际存续年数（如 4.663），到期日按票面利率的年数算"""
    raw = {"SECURITY_CODE": "111001", "SECURITY_NAME_ABBR": "测试转债", "VALUE_DATE": "2021-11-12 00:00:00",
           "BOND_EXPIRE": "4.663", "INTEREST_RATE_EXPLAIN": "第一年0.3%、第二年0.5%、第三年1.0%、第四年1.5%、第五年1.8%、第六年2.0%",
           "EXECUTE_REASON_SH": "4", "NOTICE_DATE_SH": "2026-06-03 00:00:00", "DELIST_DATE": "2026-07-07 00:00:00"}
    out = process_info(raw)
    assert out["term_years"] == pytest.approx(4.663)
    assert out["coupons"] == "0.3,0.5,1,1.5,1.8,2"
    assert out["maturity"] == pd.Timestamp("2027-11-12")
    assert out["redeem_reason"] == "4" and out["redeem_notice"] == pd.Timestamp("2026-06-03")


def test_merge_daily_keeps_em_only_days_as_untradable():
    sina = pd.DataFrame({"date": ["2024-01-03", "2024-01-04"], "open": [101, 102], "high": [103, 104],
                         "low": [100, 101], "close": [102, 103], "volume": [1000, 2000]})
    value = pd.DataFrame({"DATE": ["2024-01-01 00:00:00", "2024-01-02 00:00:00", "2024-01-03 00:00:00",
                                   "2024-01-04 00:00:00"],
                          "FCLOSE": [None, 100.5, 102.0, 103.0], "PUREBONDVALUE": [90, 90, 90.1, 90.2],
                          "SWAPVALUE": [80, 81, 82, 83], "SWAPPRICE": [10, 10, 10, 9.5], "SYFE": [None, None, 5e8, 5e8]})
    df = merge_daily(sina, value)
    assert list(df.index.strftime("%m-%d")) == ["01-02", "01-03", "01-04"]      # 上市前（收盘价为空）去掉
    assert df.loc["2024-01-02", "sina"] == 0 and df.loc["2024-01-02", "raw_open"] == 100.5
    assert df.loc["2024-01-04", "conv_price"] == 9.5 and df.loc["2024-01-04", "remain_size"] == 5.0


# ---------------- 付息复权 ----------------
def test_coupon_events_and_adj_factor():
    cal = pd.bdate_range("2021-01-01", "2024-12-31")
    row = {"coupons": "0.5,1,1.5,2", "value_date": pd.Timestamp("2021-03-13")}       # 2022-03-13 是周日
    ev = coupon_events(row, cal, cal[-1])
    assert [d.strftime("%Y-%m-%d") for d, _ in ev] == ["2022-03-14", "2023-03-13", "2024-03-13"]
    assert [c for _, c in ev] == pytest.approx([0.4, 0.8, 1.2])                 # 扣 20% 税；最后一年不算
    close = pd.Series(110.0, index=cal)
    f = adj_factor(close, ev)
    assert f.loc["2022-03-11"] == 1.0
    assert f.loc["2022-03-14"] == pytest.approx(110 / 109.6)
    # 只算退市前的付息
    assert len(coupon_events(row, cal, pd.Timestamp("2023-01-01"))) == 1


def test_rating_score():
    assert rating_score("AAA") > rating_score("AA+") > rating_score("AA-") > rating_score("A+") > rating_score("CCC")
    assert rating_score(None) == 0


# ---------------- 合成数据：面板与回测 ----------------
CAL = pd.bdate_range("2022-06-01", "2023-06-30")


def _daily(start, end, base, drift=0.0, seed=0):
    days = CAL[(CAL >= pd.Timestamp(start)) & (CAL <= pd.Timestamp(end))]
    rng = np.random.default_rng(seed)
    close = base * np.exp(np.cumsum(rng.normal(drift, 0.01, len(days))))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.002, len(days)))
    df = pd.DataFrame({"raw_open": open_, "raw_high": np.maximum(open_, close) * 1.003,
                       "raw_low": np.minimum(open_, close) * 0.997, "raw_close": close,
                       "volume": 1e5, "bond_value": 95.0, "conv_value": close / 1.2, "conv_price": 10.0,
                       "remain_size": np.nan, "sina": 1.0}, index=days)
    df.index.name = "date"
    return df


BONDS = {
    # 代码: (上市, 最后交易日, 起价, 名称, 赎回原因, 赎回公告, 退市日)
    "113001": ("2022-06-01", "2023-06-30", 105, "甲转债", "", None, None),
    "113002": ("2022-06-01", "2023-01-20", 120, "乙转债", "4", "2023-01-05", "2023-01-30"),   # 强赎
    "123003": ("2022-06-01", "2023-06-30", 110, "丙转债", "", None, None),
    "123004": ("2022-09-15", "2023-06-30", 100, "丁转债", "", None, None),                    # 上市晚
    "113005": ("2022-06-01", "2023-06-30", 140, "戊转债", "", None, None),                    # 高价
}


@pytest.fixture
def store(tmp_path):
    st = CBStore(tmp_path / "cb")
    lst, info = [], []
    for i, (c, (lst_d, last, base, name, reason, notice, delist)) in enumerate(BONDS.items()):
        _daily(lst_d, last, base, seed=i).to_parquet(st._path(c))
        lst.append({"code": c, "name": name, "stock_code": f"60000{i}", "stock_name": "", "rating": "AA",
                    "listing_date": pd.Timestamp(lst_d), "issue_size": 5.0 + i})
        info.append({"code": c, "name": name, "stock_code": f"60000{i}", "listing_date": pd.Timestamp(lst_d),
                     "delist_date": pd.Timestamp(delist) if delist else pd.NaT, "value_date": pd.Timestamp("2021-06-15"),
                     "term_years": 6.0, "pay_day": "06-15", "coupon_text": "", "rating": "AA", "issue_size": 5.0 + i,
                     "redeem_reason": reason, "redeem_notice": pd.Timestamp(notice) if notice else pd.NaT,
                     "redeem_price": np.nan, "init_conv_price": 10.0, "coupons": "0.3,0.5,1,1.5,1.8,2",
                     "maturity": pd.Timestamp("2027-06-15")})
    pd.DataFrame(lst).to_parquet(st.root / "list.parquet")
    pd.DataFrame(info).to_parquet(st.root / "info.parquet")
    pd.DataFrame({"open": 300.0, "close": np.linspace(300, 320, len(CAL))}, index=CAL).to_parquet(st.root / "index.parquet")
    return st


def test_panel_basics(store):
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    assert p.kind == "cb" and p.lot_size == 10 and set(p.codes) == set(BONDS)
    # 强赎：公告日（2023-01-05）的下一个交易日起必须卖出；公告当天起不再入选
    assert p.exit_dates["113002"] == pd.Timestamp("2023-01-06")
    assert not p.exit.loc["2023-01-05", "113002"] and p.exit.loc["2023-01-06", "113002"]
    assert p.member.loc["2023-01-04", "113002"] and not p.member.loc["2023-01-05", "113002"]
    assert not p.can_buy.loc["2023-01-06", "113002"] and p.can_sell.loc["2023-01-06", "113002"]
    # 上市前不在范围内
    assert not p.member.loc["2022-09-14", "123004"] and p.member.loc["2022-09-15", "123004"]
    # 2022-06-15 付息（第一年 0.3%，税后 0.24）→ 复权因子
    assert p["adj_factor"].loc["2022-06-14", "113001"] == 1.0
    assert p["adj_factor"].loc["2022-06-15", "113001"] > 1.0
    # 双低 = 价格 + 溢价率
    prem = (p["raw_close"] / p["conv_value"] - 1) * 100
    pd.testing.assert_frame_equal(p["double_low"], p["raw_close"] + prem, check_names=False)


def test_first_day_and_post_2022_limits(store):
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    d = pd.Timestamp("2022-09-15")
    assert p.can_buy.loc[d, "123004"]                 # 首日开盘 100 < 157.3
    raw = p["raw_open"].copy()
    raw.loc[d, "123004"] = FIRST_DAY_UP
    from simplequant.bonds.panel import _limits
    first = pd.DataFrame(False, index=raw.index, columns=raw.columns)
    first.loc[d, "123004"] = True
    ok_buy, _ = _limits(raw, p["raw_preclose"], first)
    assert not ok_buy.loc[d, "123004"]                # 开盘即触及首日上限：买不进
    # 2022-08-01 之前没有涨跌幅限制
    raw2 = p["raw_open"].copy()
    raw2.loc["2022-07-01", "113001"] = p["raw_preclose"].loc["2022-07-01", "113001"] * 1.3
    ok_buy, _ = _limits(raw2, p["raw_preclose"], first)
    assert ok_buy.loc["2022-07-01", "113001"]
    raw2.loc["2022-08-02", "113001"] = p["raw_preclose"].loc["2022-08-02", "113001"] * 1.2
    ok_buy, _ = _limits(raw2, p["raw_preclose"], first)
    assert not ok_buy.loc["2022-08-02", "113001"]


def test_filters(store):
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    f = cb_filters({"max_price": 130, "min_amount": None, "min_remain_years": None, "max_premium": None})
    m = eligible_mask(p, f)
    high = p["raw_close"]["113005"] > 130
    assert not (m["113005"] & high).any()
    assert CB_DEFAULT_FILTERS["exclude_st"] is False and CB_DEFAULT_FILTERS["max_price"] == 130


SPEC = {"kind": "selection", "universe": "cb", "factors": [{"key": "cb_double_low", "weight": 1, "direction": -1}],
        "top_n": 3, "rebalance": "monthly", "position_pct": 95,
        "filters": {"max_price": None, "min_amount": None, "min_remain_years": None}}


def test_selection_sells_called_bond_and_uses_lot_10(store):
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    spec = {**SPEC, "top_n": 5}                     # 全部 5 只都持有：113002 一直在名单里，直到强赎
    res = run_selection(p, spec, BrokerConfig(cash=100_000, commission=0.00005, min_commission=0, stamp_duty=0))
    o = res.orders
    assert (o["size"] % 10 == 0).all() and (o["size"] % 100 != 0).any()
    sells = o[(o["symbol"] == "113002") & (o["side"] == "sell")]
    assert pd.Timestamp("2023-01-06") in set(pd.to_datetime(sells["time"]).dt.normalize())
    # 卖出后不再持有，也不再买入
    later = o[(o["symbol"] == "113002") & (pd.to_datetime(o["time"]) > pd.Timestamp("2023-01-06"))]
    assert later.empty
    assert any(k == "sel.exit_sell" for _, k, _ in res.logs)


def test_pending_includes_exit_for_paper(store):
    """模拟盘：强赎公告在最后一天发布时，明天开盘的委托里有卖出"""
    p = build_cb_panel(store, "2022-06-01", "2023-01-05")
    assert p.exit_dates["113002"] == pd.Timestamp("2023-01-06")
    spec = {**SPEC, "top_n": 5}
    res = run_selection(p, spec, BrokerConfig(cash=100_000), next_days=pd.DatetimeIndex(["2023-01-06"]))
    assert any(x["symbol"] == "113002" and x["side"] == "sell" and x["reason"][0] == "sel.reason_exit"
               for x in res.pending)


def test_cb_factors_registered():
    keys = factors_for("cb")
    assert "cb_double_low" in keys and "ret20" in keys and "turn20" in keys and "ep" not in keys
    assert "cb_double_low" not in factors_for("stock")
    assert FACTORS["cb_double_low"]["direction"] == -1


def test_size_neutralization_uses_issue_size(store, monkeypatch):
    from simplequant.stocks import factors as F
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    used = []
    real = F.compute
    monkeypatch.setattr(F, "compute", lambda panel, key: used.append(key) or real(panel, key))
    F.factor_zscores(p, "cb_double_low", p.eligible(False, 0), {"size": True})
    assert used == ["cb_double_low", "cb_issue_size"]
    assert np.isfinite(real(p, "cb_issue_size").iloc[-1]).all()


# ---------------- 下载流程（替身接口） ----------------
def test_store_update_flow(tmp_path):
    days = pd.bdate_range("2024-01-01", "2024-03-29")
    calls = {"daily": 0, "value": []}

    def f_list():
        return pd.DataFrame({"code": ["113100", "123200"], "name": ["A转债", "B转债"], "stock_code": ["600100", "000200"],
                             "stock_name": ["", ""], "listing_date": pd.to_datetime(["2024-01-02", "2024-01-02"]),
                             "issue_size": [5.0, 3.0], "rating": ["AA", "AA-"]})

    def f_info(code):
        return process_info({"SECURITY_CODE": code, "SECURITY_NAME_ABBR": code, "LISTING_DATE": "2024-01-02",
                             "VALUE_DATE": "2023-12-20", "INTEREST_RATE_EXPLAIN": "第一年0.3%、第二年0.5%"})

    def f_daily(code):
        calls["daily"] += 1
        return pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "open": 100.0, "high": 101.0, "low": 99.0,
                             "close": 100.5, "volume": 1000})

    def f_value(code, since=None):
        calls["value"].append(since)
        d = days if since is None else days[days >= pd.Timestamp(since)]
        return pd.DataFrame({"DATE": d.strftime("%Y-%m-%d"), "FCLOSE": 100.5, "PUREBONDVALUE": 95.0,
                             "SWAPVALUE": 90.0, "SWAPPRICE": 10.0, "SYFE": None})

    def f_index(start, end):
        return pd.DataFrame({"open": 400.0, "close": 401.0}, index=pd.DatetimeIndex(days, name="date"))

    st = CBStore(tmp_path / "cb", fetchers={"list": f_list, "info": f_info, "daily": f_daily, "value": f_value,
                                            "index": f_index})
    errs = st.update_all("2023-01-01", "2024-03-29", workers=2)
    assert errs == {} and st.ready() and st.has("113100") and st.has("123200")
    assert calls["value"] == [None, None]
    assert len(st.load("113100")) == len(days)
    # 已更新到 end：再次运行不重下
    st.update(st.wanted("2023-01-01"), "2024-03-29")
    assert calls["daily"] == 2
    # 下一个交易日：增量（东方财富从最后日期往前 10 天起取）
    st.update(st.wanted("2023-01-01"), "2024-04-01")
    assert calls["daily"] == 4 and calls["value"][-1] == "2024-03-19"
    assert len(st.load("113100")) == len(days)


def test_update_all_uses_paginated_bond_report_for_terms(tmp_path, monkeypatch):
    from simplequant.bonds import store as S

    calls = []

    class Response:
        def __init__(self, page):
            self.page = page

        def raise_for_status(self):
            pass

        def json(self):
            row = dict.fromkeys(S.INFO_FIELDS)
            row.update(SECURITY_CODE=f"11300{self.page}", SECURITY_SHORT_NAME="正股",
                       EXECUTE_REASON_SH=4 if self.page == 2 else None)
            return {"result": {"pages": 2, "data": [row]}}

    def get(url, *, params, timeout):
        assert url == S.EM_REPORT_URL
        calls.append(params["pageNumber"])
        return Response(params["pageNumber"])

    monkeypatch.setattr("requests.get", get)
    st = CBStore(tmp_path / "cb", fetchers={"index": lambda *_: _idx(pd.bdate_range("2024-01-01", periods=2))})
    monkeypatch.setattr(st, "update", lambda *_, **__: {})

    assert st.update_all("2024-01-01", "2024-01-02") == {}
    assert calls == [1, 2]
    assert st.load_list()["stock_name"].tolist() == ["正股", "正股"]
    assert st.load_info()["redeem_reason"].to_dict() == {"113001": "", "113002": "4"}


# ---------------- 指数：中证官网缺最近几天时用备用来源补 ----------------
def _idx(days, close=400.0):
    return pd.DataFrame({"open": close - 1, "close": close}, index=pd.DatetimeIndex(days, name="date"))


def test_index_backup_fills_recent_days_only_when_overlap_agrees(monkeypatch):
    from simplequant.bonds import store as S
    days = pd.bdate_range("2024-03-01", "2024-03-15")
    monkeypatch.setattr(S, "expected_index_day", lambda end, now=None: days[-1])
    calls = []

    def backup(close):
        def fn(start, end):
            calls.append((start, end))
            return _idx(days, close).loc[start:end]
        return fn

    def broken(start, end):
        raise ConnectionError("down")

    main = lambda s, e: _idx(days[:-2])                                           # noqa: E731 - 缺最后两天
    # 主来源已到最新一天：不访问备用来源
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=lambda s, e: _idx(days), backups=[("b", backup(400.0))])
    assert out.index[-1] == days[-1] and calls == []
    # 缺两天、重合日一致：补上，且只从主来源最后一天往前若干天取到应有的那天
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=main, backups=[("b", backup(400.0))])
    assert list(out.index) == list(days) and calls == [("2024-02-27", "2024-03-15")]
    # 重合日对不上：不补；第一个备用来源连不上时用下一个
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=main, backups=[("b", backup(410.0))])
    assert out.index[-1] == days[-3]
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=main, backups=[("x", broken), ("b", backup(400.0))])
    assert out.index[-1] == days[-1]
    # 主来源连不上：整段用备用来源；都连不上才报错
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=broken, backups=[("b", backup(400.0))])
    assert list(out.index) == list(days)
    with pytest.raises(ConnectionError):
        S.fetch_index("2024-03-01", "2024-03-15", primary=broken, backups=[("x", broken)])
    # 备用来源里晚于「此刻应有的那天」的行（盘中未收盘的当天）不取
    monkeypatch.setattr(S, "expected_index_day", lambda end, now=None: days[-2])
    out = S.fetch_index("2024-03-01", "2024-03-15", primary=main, backups=[("b", backup(400.0))])
    assert out.index[-1] == days[-2]


def test_expected_index_day_waits_for_evening(monkeypatch):
    import datetime as dt
    from simplequant.bonds import store as S
    from simplequant.paper import calendar as C
    monkeypatch.setattr(C, "load_calendar", lambda *a, **k: pd.bdate_range("2024-01-01", "2024-12-31"))
    assert S.expected_index_day("2024-12-31", dt.datetime(2024, 3, 15, 14, 0)) == pd.Timestamp("2024-03-14")
    assert S.expected_index_day("2024-12-31", dt.datetime(2024, 3, 15, 19, 0)) == pd.Timestamp("2024-03-15")
    assert S.expected_index_day("2024-12-31", dt.datetime(2024, 3, 17, 19, 0)) == pd.Timestamp("2024-03-15")   # 周日
    assert S.expected_index_day("2024-03-08", dt.datetime(2024, 3, 15, 19, 0)) == pd.Timestamp("2024-03-08")


def test_update_index_keeps_older_rows_when_source_starts_later(tmp_path):
    days = pd.bdate_range("2024-01-01", "2024-03-29")
    parts = [_idx(days[:40]), _idx(days[30:], 405.0)]
    st = CBStore(tmp_path / "cb", fetchers={"index": lambda s, e: parts.pop(0)})
    st.root.mkdir(parents=True, exist_ok=True)
    first = st.update_index("2024-01-01", "2024-03-29")
    out = st.update_index("2024-01-01", "2024-03-29")          # 节假日会被交易日历去掉，所以不直接和 days 比
    assert out.index.is_monotonic_increasing and out.index.is_unique
    assert out.index[0] == first.index[0] and out.index[-1] == days[-1]
    assert (out.loc[:days[29], "close"] == 400.0).all() and (out.loc[days[30]:, "close"] == 405.0).all()
    assert len(st.load_index()) == len(out)


# ---------------- 模拟盘：逐日运行与一次性回测一致 ----------------
def test_cb_paper_daily_progression_equals_full_backtest(store, tmp_path, monkeypatch):
    from simplequant.paper import account as account_mod, create_account, run_account, load_account
    from simplequant.paper.calendar import next_trading_days
    monkeypatch.setattr(account_mod, "PAPER_ROOT", tmp_path / "paper")
    spec = {**SPEC, "top_n": 3, "rebalance": 10}
    broker = BrokerConfig(cash=200_000, commission=0.00005, min_commission=0, stamp_duty=0)
    full_panel = build_cb_panel(store, "2022-06-01", "2023-06-30")
    cal = full_panel.calendar.append(pd.bdate_range("2023-07-03", periods=40))
    start = "2022-08-01"
    full = run_selection(full_panel, spec, broker, start=start,
                         next_days=next_trading_days(cal, full_panel.calendar[-1]))
    acc = create_account("转债", spec, broker, start, universe="cb")
    states = []
    days = full_panel.calendar[full_panel.calendar >= pd.Timestamp(start)]
    for d in list(days[::9]) + [days[-1]]:
        states.append(run_account(acc, cal, panel=build_cb_panel(store, "2022-06-01", d.date().isoformat())))
    acc = load_account(acc.id)
    assert not any(s["divergence"] for s in states)
    got = [(pd.Timestamp(r.time), r.symbol, r.side, r.size) for r in acc.fills().itertuples()]
    want = [(pd.Timestamp(r.time), r.symbol, r.side, r.size) for r in full.orders.itertuples()]
    assert got == want and len(want) > 10
    assert any(s == "113002" and side == "sell" and t == pd.Timestamp("2023-01-06") for t, s, side, _ in want)


def test_every_cb_factor_computes(store):
    from simplequant.bonds.store import SSE_CONV_COLS
    pd.DataFrame(columns=SSE_CONV_COLS).to_parquet(store.root / "sse_conv.parquet")
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    from simplequant.stocks import compute
    for key in factors_for("cb"):
        if FACTORS[key].get("custom"):
            continue
        v = compute(p, key)
        assert v.shape == p["close"].shape
        assert v.iloc[-1].notna().sum() >= 3, key


def test_call_days_counts_trigger_days_and_filters(store):
    """强赎触发天数 = 近 30 个交易日里转股价值 ≥ 130 且当天有交易的天数；条件 max_call_days 按它排除"""
    from simplequant.bonds.panel import CALL_TRIGGER, CALL_WINDOW
    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    hit = (p["conv_value"] >= CALL_TRIGGER) & p.tradable
    want = hit.astype(float).rolling(CALL_WINDOW, min_periods=1).sum().where(p["raw_close"].notna())
    pd.testing.assert_frame_equal(p["call_days"], want, check_names=False)
    assert p["call_days"].max().max() > 0
    m = eligible_mask(p, cb_filters({"max_price": None, "min_amount": None, "min_remain_years": None,
                                     "max_call_days": 10}))
    assert not (m & (p["call_days"] > 10)).any().any()
    assert "cb_call_days" in factors_for("cb") and "cb_call_days" not in factors_for("stock")


def test_update_uses_batch_values_for_recent_incremental(tmp_path):
    """近期增量更新（≥5 只）优先调用一次 values_since 批量拉取，不再逐只调单债 value 接口"""
    codes = [f"11300{i}" for i in range(1, 6)]
    st0 = CBStore(tmp_path / "cb")
    for c in codes:
        _daily("2023-06-01", "2023-06-29", 105).to_parquet(st0._path(c))
    pd.DataFrame([{"code": c, "delist_date": pd.NaT, "coupons": "", "coupon_text": None} for c in codes]) \
        .to_parquet(st0.root / "info.parquet")
    st0._save_manifest({c: "2023-06-29" for c in codes})

    batch_calls, single_calls = [], []

    def fake_daily(c):
        return pd.DataFrame({"date": ["2023-06-29", "2023-06-30"], "open": [105.0, 106.0],
                             "high": [106.0, 107.0], "low": [104.0, 105.0], "close": [105.0, 106.5],
                             "volume": [1000.0, 2000.0]})

    def fake_batch(since):
        batch_calls.append(since)
        return {c: pd.DataFrame({"DATE": ["2023-06-30 00:00:00"], "FCLOSE": [106.5], "PUREBONDVALUE": [96.0],
                                 "SWAPVALUE": [88.0], "SWAPPRICE": [10.0], "SYFE": [5e8]}) for c in codes}

    def fake_single(c, since):
        single_calls.append((c, since))
        raise AssertionError("should not call single-bond value when batch succeeded")

    st = CBStore(tmp_path / "cb", fetchers={"daily": fake_daily, "value": fake_single, "values_since": fake_batch})
    errs = st.update(codes, "2023-06-30", workers=2)
    assert errs == {}
    assert batch_calls == ["2023-06-19"]
    assert single_calls == []
    df = st.load("113001")
    assert df.index[-1] == pd.Timestamp("2023-06-30")
    assert df.loc["2023-06-30", "conv_value"] == pytest.approx(88.0)


def test_cb_value_request_ignores_eastmoney_quote_pause(monkeypatch):
    from simplequant.bonds import store as S

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"result": {"data": [{"ZCODE": "113001", "FCLOSE": 106.5}], "pages": 1}}

    def get(url, **kwargs):
        assert url == S.EM_URL
        return Response()

    monkeypatch.setattr("requests.get", get)
    S.net.pause("eastmoney", "行情接口连接中断")

    assert S.fetch_values_since("2023-06-30")["113001"].iloc[0]["FCLOSE"] == 106.5
    assert S.net.paused("eastmoney") is not None


# ---------------- 上交所转股统计与换手率 ----------------
def test_parse_sse_conv_rows_new_and_legacy():
    from simplequant.bonds.store import parse_sse_conv_rows
    new_df = parse_sse_conv_rows([
        {"BOND_CODE": "113050", "TRADE_DATE_CVS": "2024-06-03", "TOT_CONV_RATE": "12.5"},
        {"BOND_CODE": "123001", "TRADE_DATE_CVS": "2024-06-03", "TOT_CONV_RATE": "10.0"},   # 非沪市过滤
        {"BOND_CODE": "113050", "TRADE_DATE_CVS": "bad-date", "TOT_CONV_RATE": "12.5"},
    ], legacy=False)
    assert len(new_df) == 1
    assert new_df.iloc[0]["code"] == "113050"
    assert new_df.iloc[0]["date"] == pd.Timestamp("2024-06-03")
    assert new_df.iloc[0]["conv_rate"] == pytest.approx(12.5)

    old_df = parse_sse_conv_rows([
        {"CVTBOND_CODE": "110034", "TRADING_DATE": "2021-12-31", "ZG_PERCENT": "7.09"},
    ], legacy=True)
    assert len(old_df) == 1
    assert old_df.iloc[0]["code"] == "110034" and old_df.iloc[0]["conv_rate"] == pytest.approx(7.09)


def test_update_sse_conv_caches_past_years_and_excludes_from_zip(tmp_path):
    import datetime as dt
    import io
    import zipfile
    from simplequant.bonds.store import PACK_EXCLUDED, SSE_CONV_COLS

    cur_year = dt.date.today().year
    past_year = cur_year - 1
    calls = []

    def fake_year(y):
        calls.append(y)
        return pd.DataFrame([{"code": "113001", "date": pd.Timestamp(f"{y}-06-15"), "conv_rate": 25.0}])

    st = CBStore(tmp_path / "cb", fetchers={"sse_conv_year": fake_year})
    assert st.update_sse_conv(f"{past_year}-01-01", f"{cur_year}-12-31") == {}
    assert calls == [past_year, cur_year]
    assert st.has_sse_conv()
    assert list(st.load_sse_conv().columns) == SSE_CONV_COLS

    # 第二次增量：已完结的历史年份不再重复请求，只拉当年
    calls.clear()
    assert st.update_sse_conv(f"{past_year}-01-01", f"{cur_year}-12-31") == {}
    assert calls == [cur_year]

    # export_zip 必须显式排除 sse_conv 相关文件
    raw_zip = st.export_zip()
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as z:
        names = set(z.namelist())
    assert PACK_EXCLUDED.isdisjoint(names)


def test_cb_turnover_and_turn20_selection(store):
    # 没有 sse_conv 时，沪市不拿 issue_size 静默替代，保持 NaN；深市按 issue_size 补上市初期
    p_no_sse = build_cb_panel(store, "2022-06-01", "2023-06-30")
    assert p_no_sse["remain_size"]["113001"].isna().all()
    assert p_no_sse["turnover"]["113001"].isna().all()
    assert p_no_sse["remain_size"]["123003"].notna().all()
    assert p_no_sse["turnover"]["123003"].notna().any()

    # 写入 sse_conv：113001 转股前 0% -> 2022-09-01 转股 50% -> 2023-03-01 转股 100%（防除零）
    sse_df = pd.DataFrame([
        {"code": "113001", "date": pd.Timestamp("2022-09-01"), "conv_rate": 50.0},
        {"code": "113001", "date": pd.Timestamp("2023-03-01"), "conv_rate": 100.0},
    ])
    sse_df.to_parquet(store.root / "sse_conv.parquet", compression="zstd")

    # 123003 模拟上市初期 SYFE 为 NaN，2022-10-03 起有 6.0 亿，测试上市初期填充与 ffill
    d_sz = store.load("123003")
    d_sz.loc[d_sz.index >= pd.Timestamp("2022-10-03"), "remain_size"] = 6.0
    d_sz.to_parquet(store._path("123003"))

    p = build_cb_panel(store, "2022-06-01", "2023-06-30")
    # 113001 的 issue_size = 5.0 亿，volume = 1e5 张
    assert p["remain_size"].loc["2022-07-01", "113001"] == pytest.approx(5.0)
    assert p["turnover"].loc["2022-07-01", "113001"] == pytest.approx(1e5 / (5.0 * 1e4))   # 2.0%
    assert p["remain_size"].loc["2022-10-03", "113001"] == pytest.approx(2.5)
    assert p["turnover"].loc["2022-10-03", "113001"] == pytest.approx(1e5 / (2.5 * 1e4))   # 4.0%
    assert pd.isna(p["remain_size"].loc["2023-03-01", "113001"])
    assert pd.isna(p["turnover"].loc["2023-03-01", "113001"])

    # 123003（issue_size = 7.0 亿）在 2022-10-03 前填 7.0，之后为 6.0
    assert p["remain_size"].loc["2022-07-01", "123003"] == pytest.approx(7.0)
    assert p["remain_size"].loc["2022-10-03", "123003"] == pytest.approx(6.0)

    assert "turn20" in factors_for("cb")
    res = run_selection(p, {"factors": [{"key": "turn20", "weight": 1.0}],
                            "filters": cb_filters({"max_price": None, "min_amount": None, "min_remain_years": None}),
                            "top_n": 2, "rebalance": "monthly", "cost": BrokerConfig()})
    assert len(res.trades) > 0
