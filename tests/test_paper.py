"""
本地模拟盘
核心：逐日推进（每次只给到当天为止的数据）的结果，必须与一次性回测完全一致
"""

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from conftest import make_prices
from test_stocks import make_panel, SPEC
from simplequant import strategies
from simplequant.engine import run_backtest, BrokerConfig
from simplequant.paper import account as account_mod
from simplequant.paper import create_account, run_account, list_accounts, load_account, delete_account
from simplequant.paper.calendar import next_trading_days
from simplequant.stocks import run_selection


@pytest.fixture(autouse=True)
def tmp_paper_root(tmp_path, monkeypatch):
    monkeypatch.setattr(account_mod, "PAPER_ROOT", tmp_path / "paper")


def truncate_panel(panel, d):
    import copy
    p = copy.copy(panel)
    p.fields = {k: v.loc[:d] for k, v in panel.fields.items()}
    for attr in ("member", "tradable", "is_st", "listed_days", "can_buy", "can_sell"):
        setattr(p, attr, getattr(panel, attr).loc[:d])
    p.benchmark = panel.benchmark.loc[:d]
    return p


def keys(df):
    return [(pd.Timestamp(r.time), r.symbol, r.side, round(float(r.size), 2)) for r in df.itertuples()]


# ---------------- 多因子选股 ----------------
def test_selection_daily_progression_equals_full_backtest():
    panel = make_panel(days=300)
    cal = panel.calendar.append(pd.bdate_range(panel.calendar[-1] + pd.Timedelta(days=1), periods=40))
    start = panel.calendar[120].date().isoformat()
    broker = BrokerConfig(commission=0.00025, stamp_duty=0.0005)
    full = run_selection(panel, SPEC, broker, start=start, next_days=next_trading_days(cal, panel.calendar[-1]))

    acc = create_account("选股测试", SPEC, broker, start, universe="test")
    states = []
    cuts = list(range(120, 300, 7)) + [299]
    for i in cuts:
        states.append(run_account(acc, cal, panel=truncate_panel(panel, panel.calendar[i])))
    acc = load_account(acc.id)
    assert not any(s["divergence"] for s in states)
    assert keys(acc.fills()) == keys(full.orders) and len(full.orders) > 20
    nav = acc.nav()
    np.testing.assert_allclose(nav["value"].values, full.equity["value"].values, rtol=1e-9)
    assert acc.data_through == panel.calendar[-1].date().isoformat()


def test_selection_benchmark_history_rewritten_from_replay():
    """基准只取决于指数数据：换成全收益指数后，已记录的基准整列按重放结果重写，曲线不会在切换那天断开"""
    panel = make_panel(days=200)
    cal = panel.calendar.append(pd.bdate_range(panel.calendar[-1] + pd.Timedelta(days=1), periods=10))
    start = panel.calendar[50].date().isoformat()
    acc = create_account("基准测试", SPEC, BrokerConfig(), start, universe="test")
    run_account(acc, cal, panel=truncate_panel(panel, panel.calendar[150]))
    tr = panel.benchmark * np.linspace(1, 1.1, len(panel.benchmark))     # 含分红的指数涨得更多
    panel.benchmark = tr
    full = run_selection(panel, SPEC, BrokerConfig(), start=start)
    run_account(load_account(acc.id), cal, panel=panel)
    nav = load_account(acc.id).nav()
    np.testing.assert_allclose(nav["benchmark"].values, full.equity["benchmark"].values, rtol=1e-9)


def test_selection_signal_on_month_end_is_executed_next_day():
    panel = make_panel(days=300)
    cal = panel.calendar.append(pd.bdate_range(panel.calendar[-1] + pd.Timedelta(days=1), periods=40))
    start = panel.calendar[120].date().isoformat()
    acc = create_account("信号测试", SPEC, BrokerConfig(), start, universe="test")
    month_ends = pd.Series(panel.calendar, index=panel.calendar).groupby(panel.calendar.to_period("M")).last()
    d = next(x for x in month_ends if x > panel.calendar[150])
    i = panel.calendar.get_loc(d)
    run_account(acc, cal, panel=truncate_panel(panel, panel.calendar[i - 1]))      # 月末前一天：没有新信号
    s0 = acc.state()
    s = run_account(acc, cal, panel=truncate_panel(panel, d))                     # 月末收盘：生成调仓信号
    assert s["execute_on"] == panel.calendar[i + 1].date().isoformat()
    assert len(s["signals"]) > len(s0["signals"])
    buys = {x["symbol"] for x in s["signals"] if x["side"] == "buy"}
    assert all(x["size"] % 100 == 0 and x["reason"][0].startswith("sel.") for x in s["signals"])
    run_account(acc, cal, panel=truncate_panel(panel, panel.calendar[i + 1]))     # 次日：按信号成交
    fills = acc.fills()
    next_day = fills[pd.to_datetime(fills["time"]) == panel.calendar[i + 1]]
    assert buys and buys == set(next_day.loc[next_day["side"] == "buy", "symbol"])


def test_selection_before_first_rebalance_is_flat():
    panel = make_panel(days=300)
    cal = panel.calendar.append(pd.bdate_range(panel.calendar[-1] + pd.Timedelta(days=1), periods=40))
    mid_month = next(d for d in panel.calendar[200:] if d.day == 10 or d.day == 11)
    acc = create_account("新开户", SPEC, BrokerConfig(cash=500_000), mid_month.date().isoformat(), universe="test")
    s = run_account(acc, cal, panel=truncate_panel(panel, mid_month))
    assert s["signals"] == [] and s["value"] == pytest.approx(500_000) and acc.fills().empty


# ---------------- 单标的策略 ----------------
def test_single_asset_daily_progression_equals_full_backtest():
    prices = {"510300": make_prices(n=400)}
    cal = prices["510300"].index.append(pd.bdate_range(prices["510300"].index[-1] + pd.Timedelta(days=1), periods=40))
    spec = {"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20}}
    start = prices["510300"].index[150].date().isoformat()
    full = run_backtest(prices, *strategies.resolve(spec), BrokerConfig(), trade_start=start)
    assert (pd.to_datetime(full.orders["time"]) > pd.Timestamp(start)).all()

    acc = create_account("均线测试", spec, BrokerConfig(), start,
                         assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    df = prices["510300"]
    for i in list(range(150, 400, 9)) + [399]:
        s = run_account(acc, cal, prices={"510300": df.iloc[:i + 1]})
        assert not s["divergence"]
    assert keys(acc.fills()) == keys(full.orders) and len(full.orders) > 4
    np.testing.assert_allclose(acc.nav()["value"].values, full.equity["value"].values, rtol=1e-9)



def test_selection_dca_pending_signals(tmp_paper_root):
    from simplequant.paper import PaperAccount
    from simplequant.engine import BrokerConfig
    broker = BrokerConfig(cash=100_000, contribution=10_000, contribution_freq="monthly")
    spec = {"kind": "selection", "universe": "hs300", "factors": [{"key": "ep", "weight": 1.0}], "top_n": 5, "rebalance": "monthly", "position_pct": 95}
    acc = PaperAccount(id="test_dca_id", name="sel_dca", kind="selection", universe="hs300", spec=spec, broker=broker, start="2023-01-01")
    assert acc.broker.contribution == 10_000


def test_dca_account_daily_progression_equals_full_backtest():
    """定投账户：每月追加资金、估值定投的储备利息，逐日推进与一次性回测一致；净值记录带累计投入"""
    df = make_prices(n=400)
    df["pe"] = np.linspace(10, 20, 400) + np.sin(np.arange(400) / 20) * 3
    prices = {"510300": df}
    cal = df.index.append(pd.bdate_range(df.index[-1] + pd.Timedelta(days=1), periods=40))
    spec = {"kind": "template", "template": "value_dca", "params": {"years": 1}}
    broker = BrokerConfig(cash=20_000, contribution=3_000)
    start = df.index[260].date().isoformat()
    full = run_backtest(prices, *strategies.resolve(spec), broker, trade_start=start)
    acc = create_account("定投测试", spec, broker, start,
                         assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    for i in list(range(260, 400, 7)) + [399]:
        s = run_account(acc, cal, prices={"510300": df.iloc[:i + 1]})
        assert not s["divergence"]
    nav = acc.nav()
    assert keys(acc.fills()) == keys(full.orders) and len(full.orders) > 4
    np.testing.assert_allclose(nav["value"].values, full.equity["value"].values, rtol=1e-9)
    np.testing.assert_allclose(nav["invested"].values, full.equity["invested"].values)
    assert s["metrics"]["invested"] == pytest.approx(nav["invested"].iloc[-1])

def test_single_asset_signal_and_divergence_detection():
    df = make_prices(n=300)
    cal = df.index.append(pd.bdate_range(df.index[-1] + pd.Timedelta(days=1), periods=40))
    spec = {"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20}}
    acc = create_account("信号", spec, BrokerConfig(), df.index[100].date().isoformat(),
                         assets=[{"source": "akshare", "symbol": "X", "asset": "etf", "name": "X"}])
    # 找到一个会产生信号的日子
    signal_day = None
    for i in range(100, 300):
        s = run_account(acc, cal, prices={"X": df.iloc[:i + 1]})
        if s["signals"]:
            signal_day = i
            break
    assert signal_day is not None
    sig = s["signals"][0]
    assert sig["reason"][0] in ("reason.ma_up", "reason.ma_down") and sig["size"] > 0
    run_account(acc, cal, prices={"X": df.iloc[:signal_day + 2]})
    last_fill = acc.fills().iloc[-1]
    assert pd.Timestamp(last_fill["time"]) == df.index[signal_day + 1] and last_fill["side"] == sig["side"]

    # 数据被修订（如复权口径变化：已成交那天的价格变了）：已记录的账本不改写，但给出不一致提示
    ledger_before = acc.fills().copy()
    revised = df.copy()
    revised.iloc[:signal_day + 2, :4] *= 1.3
    s3 = run_account(acc, cal, prices={"X": revised.iloc[:signal_day + 5]})
    assert s3["divergence"] == "paper.divergence"
    pd.testing.assert_frame_equal(acc.fills().iloc[:len(ledger_before)].reset_index(drop=True),
                                  ledger_before.reset_index(drop=True))


# ---------------- 其它 ----------------
def test_account_storage():
    acc = create_account("甲", {"kind": "template", "template": "buy_hold", "params": {}}, BrokerConfig(), "2024-01-02",
                         assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    assert [a.id for a in list_accounts()] == [acc.id]
    back = load_account(acc.id)
    assert back.kind == "single" and back.broker["cash"] == 100_000
    delete_account(back)
    assert list_accounts() == []


def test_dividend_does_not_create_odd_lot_shares():
    """持有期间分红（后复权因子变大、真实价格不变）：股数仍是买入时的整手，卖出股数等于买入股数"""
    p = make_panel(days=300)
    for f in ("open", "high", "low", "close"):
        p.fields[f] = p.fields[f].copy()
        p.fields[f].iloc[200:] *= 1.05            # 第 200 天起后复权价 +5%（相当于 5% 的分红）
    res = run_selection(p, SPEC)
    for sym, g in res.orders.groupby("symbol"):
        sizes = g.sort_values("time")[["side", "size"]].values.tolist()
        for (s1, n1), (s2, n2) in zip(sizes, sizes[1:]):
            if s1 == "buy" and s2 == "sell":
                assert n1 == n2, sym
    assert (res.orders["size"] % 100 == 0).all()
    assert all(x["size"] % 100 == 0 for x in res.positions)
    # 市值包含分红：比"股数 × 真实价格"略高
    assert any(x["market_value"] > x["size"] * x["price"] * 1.01 for x in res.positions)


def test_single_refresh_drops_unfinished_intraday_bar(monkeypatch):
    """盘中获取数据：数据源返回了当天尚未走完的 K 线，必须丢掉"""
    from simplequant.paper import runner
    today = pd.Timestamp("2026-09-29")
    df = make_prices(n=60, start=pd.bdate_range(end=today, periods=60)[0])
    assert df.index[-1] == today

    class FakeSource:
        def fetch(self, symbol, start, end, **kw):
            return df
    monkeypatch.setitem(runner.SOURCES, "fake", FakeSource())
    monkeypatch.setattr(runner, "load_calendar", lambda: df.index)
    monkeypatch.setattr(runner, "latest_expected_day", lambda cal: pd.Timestamp("2026-09-28"))
    acc = create_account("盘中", {"kind": "template", "template": "buy_hold", "params": {}}, BrokerConfig(), "2026-08-03",
                         assets=[{"source": "fake", "symbol": "X", "name": "X"}])
    prices = runner.refresh_single_data(acc)
    assert prices["X"].index[-1] == pd.Timestamp("2026-09-28")
    assert runner.load_single_data(acc)["X"].index[-1] == pd.Timestamp("2026-09-28")


def test_display_calendar_without_cache_does_not_fetch(monkeypatch, tmp_path):
    from simplequant.paper import calendar

    def unexpected_fetch(path):
        pytest.fail("display-only calendar tried to fetch")

    monkeypatch.setattr(calendar, "refresh_calendar", unexpected_fetch)
    days = calendar.load_calendar(tmp_path / "calendar.parquet", refresh_if_stale=False)
    assert len(days) and all(days.dayofweek < 5)


def test_latest_expected_day():
    import datetime as dt
    from simplequant.paper.calendar import latest_expected_day
    cal = pd.to_datetime(["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08"])
    assert latest_expected_day(cal, dt.datetime(2026, 9, 29, 14, 0)).date() == dt.date(2026, 9, 28)   # 盘中
    assert latest_expected_day(cal, dt.datetime(2026, 9, 29, 18, 30)).date() == dt.date(2026, 9, 29)  # 收盘后
    assert latest_expected_day(cal, dt.datetime(2026, 10, 3, 10, 0)).date() == dt.date(2026, 9, 30)   # 国庆假期


def _acc(name="甲", through="2026-09-29", status="active"):
    acc = create_account(name, {"kind": "template", "template": "buy_hold", "params": {}}, BrokerConfig(), "2026-09-01",
                         assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    acc.data_through, acc.status = through, status
    acc.save()
    return acc


def test_health_issues():
    """首页提示：没有定时任务、上次运行失败、落后超过 1 个交易日；暂停的账户不检查"""
    import datetime as dt
    from simplequant.paper import health
    cal = pd.to_datetime(["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09"])
    fresh, behind, failed = _acc("新", "2026-09-30"), _acc("旧", "2026-09-28"), _acc("错", "2026-09-30")
    failed.save_error("ValueError: boom")
    paused = _acc("停", "2026-09-01", status="paused")
    holiday = dt.datetime(2026, 10, 3, 10, 0)
    assert health.lag_days(fresh, cal, holiday) == 0 and health.lag_days(behind, cal, holiday) == 2
    # 10-08 收盘后、定时任务运行前：落后 1 个交易日，不提示
    assert health.lag_days(fresh, cal, dt.datetime(2026, 10, 8, 18, 30)) == 1
    found = health.issues(list_accounts(), cal, task_on=False, now=holiday)
    kinds = sorted((k, kw.get("name")) for k, kw in found)
    assert kinds == [("failed", "错"), ("no_task", None), ("stale", "旧")]
    assert next(kw for k, kw in found if k == "failed")["message"] == "ValueError: boom"
    assert health.issues([fresh], cal, task_on=True, now=holiday) == []
    assert health.issues([paused], cal, task_on=False, now=holiday) == []       # 只有暂停的账户：不提示
    assert health.lag_days(_acc("未运行", ""), cal, holiday) == 0


def test_account_rows_status_and_order():
    """模拟账户一览：状态、待执行交易、定投按累计投入算收益、组合账户不计不足一手的调整；
    排序为 需要处理 → 有待执行交易 → 其他 → 暂停；一个账户读坏了不影响其它行"""
    import datetime as dt
    from ui.shared import account_rows, pending_trades
    cal = pd.to_datetime(["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09"])
    now = dt.datetime(2026, 10, 3, 10, 0)
    sig = {"symbol": "510300", "side": "buy", "size": 1000, "ref_price": 4.0}

    def run(acc, value, signals=(), **extra):
        acc.save_state({"as_of": acc.data_through, "execute_on": "2026-10-08", "signals": list(signals),
                        "value": value, **extra})
        return acc

    quiet = run(_acc("无信号", "2026-09-30"), 110_000)
    busy = run(_acc("有信号", "2026-09-30"), 90_000, [sig, sig])
    dca = run(_acc("定投", "2026-09-30"), 60_000)
    dca.save_nav(pd.DataFrame({"value": [60_000.0], "cash": [0.0], "benchmark": [1.0], "invested": [50_000.0]},
                              index=pd.to_datetime(["2026-09-30"])))
    stale = run(_acc("落后", "2026-09-28"), 100_000)
    failed = run(_acc("失败", "2026-09-30"), 100_000)
    failed.save_error("ValueError: boom")
    paused = run(_acc("暂停", "2026-09-30", status="paused"), 100_000, [sig])
    waiting = _acc("未运行", "")
    pending = run(_acc("待发布", "2026-09-30"), 100_000, data_pending="2026-10-08")
    pf = run(_acc("组合", "2026-09-30"), 100_000, [{**sig, "size": 30, "lot": 100}, {**sig, "lot": 100}])
    pf.kind = "portfolio"
    broken = _acc("坏了", "2026-09-30")
    (broken.dir / "state.json").write_text("{not json", encoding="utf-8")

    rows = account_rows(list_accounts(), cal, now)
    by = {r["name"]: r for r in rows}
    assert by["无信号"]["status"] == "ok" and by["无信号"]["trades"] == 0
    assert by["无信号"]["ret"] == pytest.approx(0.1)          # BrokerConfig 默认 10 万
    assert by["有信号"]["trades"] == 2 and by["有信号"]["execute_on"] == "2026-10-08"
    assert by["定投"]["ret"] == pytest.approx(0.2)            # 按累计投入 5 万算
    assert by["落后"]["status"] == "stale" and by["落后"]["lag"] == 2
    assert by["失败"]["status"] == "failed" and by["失败"]["error"] == "ValueError: boom"
    assert by["暂停"]["status"] == "paused" and by["暂停"]["trades"] == 0      # 暂停后不执行上次的信号
    assert by["未运行"]["status"] == "waiting" and by["未运行"]["value"] is None
    assert by["待发布"]["status"] == "data_pending"
    assert by["坏了"]["status"] == "unreadable" and by["坏了"]["value"] is None
    order = [r["name"] for r in rows]
    group = {n: 0 for n in ("落后", "失败", "坏了")} | {"有信号": 1} | {"暂停": 3}
    ranks = [group.get(n, 2) for n in order]
    assert ranks == sorted(ranks) and order[-1] == "暂停"
    # 组合账户：不足一手（30 股）的调整不计入
    assert account_rows([pf], cal, now)[0]["trades"] == 1
    # 侧栏的待执行交易合计（只读 state）与一览表各行相加一致
    assert pending_trades(list_accounts()) == sum(r["trades"] for r in rows) > 0
    assert pending_trades([pf]) == 1
    # 没有交易日历时不判断是否过期
    assert account_rows([stale], None)[0]["status"] == "ok"


def test_run_all_records_and_clears_error(monkeypatch):
    """运行失败时记下原因；下次成功后清除"""
    from simplequant.paper import runner
    acc = _acc()
    cal = pd.to_datetime(["2026-09-29"])
    monkeypatch.setattr(runner, "load_calendar", lambda: cal)
    monkeypatch.setattr(runner, "load_single_data", lambda a: {})
    monkeypatch.setattr(runner, "with_rates", lambda a, prices, refresh: prices)

    def boom(*a, **kw):
        raise ValueError("no data")
    monkeypatch.setattr(runner, "run_account", boom)
    assert runner.run_all([acc], store=object(), refresh=False, log=lambda m: None)[acc.id] == "ValueError: no data"
    err = load_account(acc.id).error()
    assert err["message"] == "ValueError: no data" and err["time"]
    monkeypatch.setattr(runner, "run_account", lambda *a, **kw: {"as_of": "2026-09-29", "value": 1.0, "signals": [],
                                                                  "execute_on": "2026-09-30"})
    assert runner.run_all([acc], store=object(), refresh=False, log=lambda m: None)[acc.id] == ""
    assert load_account(acc.id).error() == {}


def test_next_trading_days_skips_holidays_and_falls_back():
    cal = pd.to_datetime(["2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09"])
    nd = next_trading_days(cal, "2026-09-30", 3)
    assert list(nd.strftime("%m-%d")) == ["10-08", "10-09", "10-12"]      # 日历之外用工作日近似


def test_schedule_commands(monkeypatch):
    from simplequant.paper import schedule
    monkeypatch.setattr(schedule, "SYSTEM", "windows")
    calls = []

    class R:
        returncode, stdout, stderr = 0, "SUCCESS", ""
    monkeypatch.setattr(schedule.subprocess, "run", lambda args, **kw: calls.append(args) or R())
    assert schedule.create_task("18:45")[0]
    sch_args = next(c for c in calls if c and c[0] == "schtasks")
    assert sch_args[:3] == ["schtasks", "/Create", "/F"] and "18:45" in sch_args and schedule.TASK_NAME in sch_args
    assert str(schedule.BAT) in sch_args[sch_args.index("/TR") + 1]
    assert any(c and c[0] == "powershell" and "StartWhenAvailable" in " ".join(c) for c in calls)
    schedule.delete_task()
    assert calls[-1][:2] == ["schtasks", "/Delete"]


class _FakeRun:
    """记录 subprocess.run 的调用；crontab 内容存在 self.cron"""

    def __init__(self, ok=lambda args: True):
        self.calls, self.cron, self.ok = [], None, ok

    def __call__(self, args, **kw):
        self.calls.append(args)
        out = ""
        if args[:2] == ["crontab", "-l"]:
            ok = self.cron is not None
            out = self.cron or ""
        elif args[:2] == ["crontab", "-"]:
            self.cron, ok = kw["input"], True
        else:
            ok = self.ok(args)

        class R:
            returncode, stdout, stderr = (0 if ok else 1), out, ""
        return R()


def test_schedule_launchd(monkeypatch, tmp_path):
    import plistlib
    from simplequant.paper import schedule
    monkeypatch.setattr(schedule, "SYSTEM", "macos")
    monkeypatch.setattr(schedule.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501, raising=False)
    fake = _FakeRun()
    monkeypatch.setattr(schedule.subprocess, "run", fake)
    assert schedule.backend() == "launchd" and not schedule.task_exists()
    assert schedule.create_task("18:45") == (True, "")
    plist = plistlib.loads((tmp_path / "Library/LaunchAgents/com.simplequant.paperdaily.plist").read_bytes())
    assert plist["ProgramArguments"] == ["/bin/sh", str(schedule.SH)]
    assert plist["StartCalendarInterval"][0] == {"Weekday": 1, "Hour": 18, "Minute": 45}
    assert len(plist["StartCalendarInterval"]) == 5
    assert ["launchctl", "bootstrap", "gui/501"] == fake.calls[-1][:3]
    assert schedule.task_exists()
    schedule.delete_task()
    assert not schedule.task_exists()


def test_schedule_systemd(monkeypatch, tmp_path):
    from simplequant.paper import schedule
    monkeypatch.setattr(schedule, "SYSTEM", "linux")
    monkeypatch.setattr(schedule.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(schedule, "FROZEN", True)
    monkeypatch.setattr(schedule.sys, "executable", "/opt/Simple Quant%/SimpleQuant")
    fake = _FakeRun()
    monkeypatch.setattr(schedule.subprocess, "run", fake)
    assert schedule.backend() == "systemd"
    assert schedule.create_task("19:05") == (True, "")
    d = tmp_path / "systemd" / "user"
    assert 'ExecStart="/opt/Simple Quant%%/SimpleQuant" "--paper"' in (d / "simplequant-paper.service").read_text()
    assert "OnCalendar=Mon..Fri *-*-* 19:05:00" in (d / "simplequant-paper.timer").read_text()
    assert ["systemctl", "--user", "enable", "simplequant-paper.timer"] in fake.calls
    schedule.delete_task()
    assert not (d / "simplequant-paper.timer").exists()


def test_schedule_cron_fallback(monkeypatch):
    from simplequant.paper import schedule
    monkeypatch.setattr(schedule, "SYSTEM", "linux")
    monkeypatch.setattr(schedule.shutil, "which", lambda name: "/usr/bin/" + name)
    fake = _FakeRun(ok=lambda args: args[0] != "systemctl")       # 没有 systemd 用户实例
    fake.cron = "0 1 * * * other-job\n"
    monkeypatch.setattr(schedule.subprocess, "run", fake)
    assert schedule.backend() == "cron" and not schedule.task_exists()
    assert schedule.create_task("19:00")[0] and schedule.create_task("19:30")[0]     # 第二次替换，不重复
    lines = fake.cron.splitlines()
    assert lines[0] == "0 1 * * * other-job" and len(lines) == 2
    assert lines[1].startswith("30 19 * * 1-5 /bin/sh ") and lines[1].endswith(schedule.CRON_MARK)
    assert schedule.task_exists()
    schedule.delete_task()
    assert fake.cron.splitlines() == ["0 1 * * * other-job"]
    assert not schedule.create_task("7pm")[0]


def _fake_cash_div_setup(monkeypatch, fund_div):
    """不复权 10 元，第 5 天每份分红 0.5 元；前复权价恒为 9.5"""
    from simplequant.paper import runner
    from simplequant.data import cash_dividend as cd
    idx = pd.bdate_range("2026-09-01", periods=15)
    raw = pd.DataFrame({c: [10.0] * 5 + [9.5] * 10 for c in ("open", "high", "low", "close")}, index=idx)
    raw["volume"] = 1e6
    qfq = raw.copy()
    qfq.iloc[:5, :4] = 9.5

    class FakeSource:
        def fetch(self, symbol, start, end, adjust="qfq", **kw):
            return (qfq if adjust else raw).copy()
    monkeypatch.setitem(runner.SOURCES, "fake", FakeSource())
    monkeypatch.setattr(runner, "load_calendar", lambda: idx)
    monkeypatch.setattr(runner, "latest_expected_day", lambda cal: idx[-1])
    monkeypatch.setattr(cd, "fund_dividends", fund_div)
    acc = create_account("现金分红", {"kind": "template", "template": "buy_hold", "params": {}},
                         BrokerConfig(dividend="cash"), idx[0].date().isoformat(),
                         assets=[{"source": "fake", "symbol": "510300", "asset": "etf", "name": "510300"}])
    return runner, acc, idx, raw


def test_single_cash_dividend_account(monkeypatch):
    """现金分红账户：行情换成不复权价 + 分红、最新价格等于真实价格，分红到账"""
    runner, acc, idx, raw = _fake_cash_div_setup(
        monkeypatch, lambda s: pd.DataFrame({"ex_date": [idx[5]], "cash": [0.5], "bonus": [0.0], "reserve": [0.0]}))
    prices = runner.refresh_single_data(acc)
    df = prices["510300"]
    assert "div_keep" in df.columns and df["close"].iloc[-1] == pytest.approx(9.5)
    assert runner.dividend_notes(acc) == {"skipped": {}, "patched": {}}
    s = run_account(acc, idx, prices=runner.load_single_data(acc))
    assert s["metrics"]["dividend_cash"] > 0 and s["metrics"]["dividend_tax"] == 0     # ETF 免税
    pos = s["positions"][0]
    assert pos["size"] % 100 == 0 and pos["price"] == pytest.approx(9.5)


def test_single_cash_dividend_falls_back_to_qfq(monkeypatch):
    from simplequant.data import cash_dividend as cd

    def fail(symbol):
        raise cd.Unsupported("no_dividends")
    runner, acc, idx, raw = _fake_cash_div_setup(monkeypatch, fail)
    df = runner.refresh_single_data(acc)["510300"]
    assert "div_keep" not in df.columns
    assert runner.dividend_notes(acc)["skipped"] == {"510300": "no_dividends"}
    s = run_account(acc, idx, prices=runner.load_single_data(acc))
    assert "dividend_cash" not in s["metrics"]


def test_adjust_method_new_accounts_ratio_old_accounts_additive():
    """新开的账户用等比复权；改为等比之前开设的账户（account.json 没有这个字段）保持加法，不改写已有成交"""
    import json
    acc = create_account("复权测试", {"kind": "template", "template": "sma_cross", "params": {}}, BrokerConfig(),
                         "2024-01-02", assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    assert acc.adjust_method == "ratio"
    assert acc.fetch_kwargs("etf") == {"asset": "etf", "ratio": True}
    assert acc.fetch_kwargs("", "baostock") == {"with_raw": True}
    path = acc.dir / "account.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["adjust_method"]
    path.write_text(json.dumps(data), encoding="utf-8")
    old = load_account(acc.id)
    assert old.adjust_method == "additive" and old.fetch_kwargs("etf") == {"asset": "etf", "ratio": False}


def _fake_run(monkeypatch, runner, seen=None):
    """run_all 里推进账户的部分换成假的（不下载、不回测），记下推进了哪些账户"""
    cal = pd.to_datetime(["2026-09-29"])
    monkeypatch.setattr(runner, "load_calendar", lambda: cal)
    monkeypatch.setattr(runner, "load_single_data", lambda a: {})
    monkeypatch.setattr(runner, "with_rates", lambda a, prices, refresh: prices)

    def fake(acc, *a, **kw):
        if seen is not None:
            seen.append(acc.id)
        return {"as_of": "2026-09-29", "value": 1.0, "signals": [], "execute_on": "2026-09-30"}
    monkeypatch.setattr(runner, "run_account", fake)


def test_run_all_waits_for_other_run(monkeypatch):
    """另一处（定时任务 / 窗口里的按钮）正在更新时先等它做完，不同时跑；等完后账户以文件为准：等待期间被暂停的不推进"""
    import threading
    import time
    from simplequant.paper import runner
    monkeypatch.setattr(runner, "LOCK_POLL", 0.02)
    a, b = _acc(), _acc()
    seen, logs, out = [], [], {}
    _fake_run(monkeypatch, runner, seen)
    with runner.run_lock():                                  # 另一处正在更新（另开一次文件，与另一个进程一样互斥）
        t = threading.Thread(target=lambda: out.update(runner.run_all([a, b], store=object(), refresh=False,
                                                                       log=logs.append)))
        t.start()
        time.sleep(0.3)
        assert t.is_alive() and not seen                     # 在等
        assert any("waiting" in m and "等它完成" in m for m in logs)
        paused = load_account(b.id)
        paused.status = "paused"                             # 等待期间另一处把 b 暂停了
        paused.save()
    t.join(5)
    assert not t.is_alive() and seen == [a.id] and set(out) == {a.id}
    with runner.run_lock() as waited:                        # 用完已释放，没人占用时不用等
        assert waited is False


def test_run_all_gives_up_after_wait_limit(monkeypatch):
    """另一处的更新一直不结束：等到上限后放弃本次，不推进任何账户"""
    from simplequant.paper import runner
    monkeypatch.setattr(runner, "LOCK_POLL", 0.02)
    monkeypatch.setattr(runner, "LOCK_WAIT_LIMIT", 0.1)
    seen, logs = [], []
    _fake_run(monkeypatch, runner, seen)
    acc = _acc()
    with runner.run_lock():
        assert runner.run_all([acc], store=object(), refresh=False, log=logs.append) == {}
    assert not seen and "本次跳过" in logs[-1]
    assert runner.run_all([acc], store=object(), refresh=False, log=logs.append) == {acc.id: ""}


def test_refresh_selection_data_only_needed_codes(tmp_path):
    """选股账户每天只更新用得到的股票：开始日减预热期那天（按不晚于它的最近一次快照）及以后在股票池里的；
    更早就调出的不再更新。另一个开始日更早的账户要的范围更大，同一次运行里再补一次"""
    from types import SimpleNamespace
    from simplequant.paper import runner
    from simplequant.stocks.selection import panel_warmup_days
    snaps = {"2025-06-30": ["A", "B", "C"], "2025-09-01": ["A", "B", "D"], "2025-12-01": ["A", "D", "E"]}
    uni = pd.DataFrame([(pd.Timestamp(d), c) for d, cs in snaps.items() for c in cs], columns=["date", "code"])
    calls = []

    class FakeStore:
        root = tmp_path

        def update_universe(self, name, start, end, progress=None):
            return uni

        def update_index(self, *a):
            pass

        def update(self, codes, *a, **kw):
            calls.append(("prices", list(codes)))

        def update_dividends(self, codes, *a, **kw):
            calls.append(("div", list(codes)))

    spec = {"kind": "selection", "universe": "hs300", "factors": [{"key": "dy", "weight": 1.0, "direction": 1}],
            "top_n": 2, "rebalance": "monthly", "weighting": "manual"}
    assert panel_warmup_days(spec) == 400
    acc = SimpleNamespace(universe="hs300", start="2026-10-30", spec=spec)      # 面板从 2025-09-25 起：C 已调出
    cal = pd.bdate_range("2026-01-01", "2026-12-31")
    done = set()
    runner.refresh_selection_data(acc, FakeStore(), done, calendar=cal)
    assert calls == [("prices", ["A", "B", "D", "E"]), ("div", ["A", "B", "D", "E"])]
    runner.refresh_selection_data(acc, FakeStore(), done, calendar=cal)        # 同样的范围这次运行里不再更新
    assert len(calls) == 2
    early = SimpleNamespace(universe="hs300", start="2026-08-03", spec=spec)   # 面板从 2025-06-29 起：快照还没到
    runner.refresh_selection_data(early, FakeStore(), done, calendar=cal)
    assert calls[2:] == [("prices", ["A", "B", "C", "D", "E"]), ("div", ["A", "B", "C", "D", "E"])]
    assert runner.selection_codes(uni, pd.Timestamp("2025-01-01")) == ["A", "B", "C", "D", "E"]   # 早于第一次快照
    # 进度：按这个账户要做的几步（成分股、指数、日线、分红）折成账户内的比例
    seen = []
    runner.refresh_selection_data(acc, FakeStore(), set(), calendar=cal,
                                  progress=lambda f, key, i, n: seen.append((round(f, 2), key)))
    assert seen == [(0, "universe"), (.25, "index"), (.5, "stocks"), (.75, "div")]


def test_run_all_progress(monkeypatch):
    """run_all 的进度：(已完成账户数含当前比例, 账户总数, 账户名, 步骤键, i, n)；暂停的账户不算；下载占 90%、运行策略占 10%"""
    from simplequant.paper import runner
    seen = []
    _fake_run(monkeypatch, runner, [])
    accs = [_acc("甲"), _acc("乙", status="paused"), _acc("丙")]

    def fake_single(acc, progress=None):
        report = runner.steps(progress, ["prices"])
        report("prices", 1, 2)
        return {}
    monkeypatch.setattr(runner, "refresh_single_data", fake_single)
    runner.run_all(accs, store=object(), log=lambda m: None,
                   progress=lambda d, total, name, key, i, n: seen.append((round(d, 2), total, name, key)))
    assert seen == [(0, 2, "甲", "prices"), (.45, 2, "甲", "prices"), (.9, 2, "甲", "run"),
                    (1, 2, "丙", "prices"), (1.45, 2, "丙", "prices"), (1.9, 2, "丙", "run")]


def test_run_all_updates_local_library(monkeypatch, tmp_path, _no_library_sync):
    """模拟盘更新（下载了数据）之后顺便更新本地数据库；只运行策略、或等过另一处时不做。开关存在 paper/options.json，默认开"""
    from simplequant.paper import runner, library_sync
    from simplequant.paper import account as acc_mod
    import simplequant.data as data_mod
    monkeypatch.setattr(acc_mod, "PAPER_ROOT", tmp_path)
    _fake_run(monkeypatch, runner)
    monkeypatch.setattr(runner, "refresh_single_data", lambda acc, progress=None: {})
    calls, seen = [], []
    monkeypatch.setattr(library_sync, "sync", lambda log, progress=None: calls.append(progress) or None)
    runner.run_all([_acc("甲")], store=object(), refresh=False, log=lambda m: None)
    assert calls == []
    runner.run_all([_acc("甲")], store=object(), log=lambda m: None,
                   progress=lambda d, total, name, key, i, n: seen.append((d, total, key, i, n)))
    assert len(calls) == 1
    calls[0](3, 5)
    assert seen[-1] == (1, 1, "library", 3, 5)

    # 真实的 sync：开关、日志
    monkeypatch.setattr(library_sync, "sync", _no_library_sync)
    m = SimpleNamespace(name="510300 沪深300ETF", end="2026-11-17")
    monkeypatch.setattr(data_mod, "update_library", lambda progress=None: [
        (m, "updated", m), (m, "latest", m), (m, "mismatch", m), (m, "failed", "timeout")])
    logs = []
    assert library_sync.enabled() and len(library_sync.sync(logs.append)) == 4
    assert "1 updated, 1 already up to date, 1 not matching, 1 failed" in logs[1]
    assert any("2026-11-17 的新旧价格不一致" in x for x in logs) and any("timeout" in x for x in logs)
    library_sync.set_enabled(False)
    assert not library_sync.enabled() and library_sync.sync(logs.append) is None
    assert json.loads((tmp_path / "options.json").read_text(encoding="utf-8")) == {"update_library": False}


def test_selection_pending_skips_zero_lot_buys():
    """选股明日信号：单只目标资金不足买 1 手时不生成 0 股买入信号（普通模式与定投模式一致）"""
    panel = make_panel(days=300)
    # 拉高其中一只的股价，使 5 万资金分 10 只时买不起 1 手
    for f in ("open", "high", "low", "close", "raw_open", "raw_high", "raw_low", "raw_close"):
        if f in panel.fields:
            panel.fields[f] = panel.fields[f].copy()
            panel.fields[f].iloc[:, 0] *= 20.0
    cal = panel.calendar.append(pd.bdate_range(panel.calendar[-1] + pd.Timedelta(days=1), periods=10))
    month_ends = pd.Series(panel.calendar, index=panel.calendar).groupby(panel.calendar.to_period("M")).last()
    d = next(x for x in month_ends if x > panel.calendar[150])
    start = panel.calendar[120].date().isoformat()
    sub = truncate_panel(panel, d)

    for broker in (BrokerConfig(cash=50_000), BrokerConfig(cash=50_000, contribution=1_000)):
        res = run_selection(sub, {**SPEC, "top_n": 10}, broker, start=start, allow_empty=True,
                            next_days=next_trading_days(cal, d))
        buys = [x for x in res.pending if x["side"] == "buy"]
        assert all(x["size"] >= 100 for x in buys)


def test_refresh_selection_data_raises_on_mass_errors(monkeypatch, tmp_path):
    """可转债 / 选股日线大面积更新失败时必须报错，不能静默继续并标记为已更新"""
    from simplequant.paper import runner
    from simplequant.stocks import universe as uni_mod

    acc = SimpleNamespace(universe="cb", start="2026-10-16",
                          spec={"kind": "selection", "universe": "cb", "factors": [], "top_n": 10})
    cal = pd.bdate_range("2026-10-01", "2026-11-30")
    monkeypatch.setattr(runner, "latest_expected_day", lambda c: pd.Timestamp("2026-11-30"))
    monkeypatch.setattr(uni_mod, "update", lambda *a, **kw: {f"110{i:03d}": "timeout" for i in range(25)})
    done = set()
    with pytest.raises(RuntimeError, match="25"):
        runner.refresh_selection_data(acc, store=None, done=done, calendar=cal)
    assert "cb" not in done


def test_load_selection_panel_trims_unpublished_tail(monkeypatch):
    """基准指数已到最新一天但所有个股/个债日线都还没有当天数据时，截断到最后一个有行情的交易日"""
    from simplequant.paper import runner
    from simplequant.stocks import universe as uni_mod

    panel = make_panel(days=120)
    last_day = panel.calendar[-1]
    prev_day = panel.calendar[-2]
    panel_missing = truncate_panel(panel, last_day)
    panel_missing.tradable = panel_missing.tradable.copy()
    panel_missing.tradable.loc[last_day] = False

    built_ends = []

    def fake_build(u, start, end, store, *, spec):
        assert spec == acc.spec
        built_ends.append(end)
        return panel_missing if end == last_day.date().isoformat() else truncate_panel(panel, pd.Timestamp(end))

    monkeypatch.setattr(uni_mod, "load_benchmark", lambda u, s: panel.benchmark.to_frame("close"))
    monkeypatch.setattr(uni_mod, "build", fake_build)
    acc = SimpleNamespace(universe="cb", start=panel.calendar[60].date().isoformat(),
                          spec={"kind": "selection", "universe": "cb", "factors": [], "top_n": 5})
    out = runner.load_selection_panel(acc, store=None)
    assert out.calendar[-1] == prev_day
    assert built_ends == [last_day.date().isoformat(), prev_day.date().isoformat()]


def test_refresh_selection_data_cb_progress_includes_sse_conv(monkeypatch):
    """可转债模拟盘更新时上报 sse_conv 等全部 5 个步骤，且界面文案均已配置"""
    from simplequant.i18n import TEXT
    from simplequant.paper import runner
    from simplequant.stocks import universe as uni_mod
    import ui.texts  # noqa: F401 - 确保注册界面文案

    acc = SimpleNamespace(universe="cb", start="2026-10-16",
                          spec={"kind": "selection", "universe": "cb", "factors": [], "top_n": 10})
    cal = pd.bdate_range("2026-10-01", "2026-11-30")
    monkeypatch.setattr(runner, "latest_expected_day", lambda c: pd.Timestamp("2026-11-30"))

    def fake_update(u, first, today, workers=4, progress=None):
        for step in ("list", "info", "index", "daily", "sse_conv"):
            progress(step, 1, 2)
            progress(step, 2, 2)
        return {}

    monkeypatch.setattr(uni_mod, "update", fake_update)
    seen = []
    done = set()
    runner.refresh_selection_data(
        acc, store=None, done=done, calendar=cal,
        progress=lambda f, key, i, n: seen.append((f, key, i, n)),
    )

    assert "cb" in done
    keys = [k for _, k, _, _ in seen]
    assert keys == [
        "cb_list", "cb_list",
        "cb_info", "cb_info",
        "cb_index", "cb_index",
        "cb_daily", "cb_daily",
        "cb_sse_conv", "cb_sse_conv",
    ]
    fracs = [f for f, _, _, _ in seen]
    assert all(0.0 <= f <= 1.0 for f in fracs)
    assert fracs == sorted(fracs)
    assert fracs[-1] == pytest.approx(1.0)
    for key in ("cb_list", "cb_info", "cb_index", "cb_daily", "cb_sse_conv"):
        assert f"pp.step_{key}" in TEXT


def test_steps_unknown_key_does_not_raise():
    """steps() 遇到未登记的步骤键时兜底，不抛出 ValueError"""
    from simplequant.paper import runner

    seen = []
    report = runner.steps(lambda f, key, i, n: seen.append((f, key, i, n)), ["a"])
    report("unknown", 1, 2)
    assert seen == [(0.5, "unknown", 1, 2)]
