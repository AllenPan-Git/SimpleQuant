from types import SimpleNamespace

import pandas as pd
import pytest
from nicegui import ui

from simplequant import strategies
from simplequant.engine import BrokerConfig
from simplequant.stocks import effective_max_single_pct, run_selection
from simplequant.stocks.selection import _plan_rank_buys
from test_stocks import make_panel


@pytest.mark.parametrize(("top_n", "explicit", "expected"), [
    (1, None, 95), (2, None, 47.5), (4, None, 47.5), (10, None, 19),
    (4, 0, 47.5), (4, 35, 35), (4, 100, 95), (4, -5, 0),
])
def test_effective_cap(top_n, explicit, expected):
    assert effective_max_single_pct(95, top_n, explicit) == expected


def candidate(name, price, can_buy=True):
    return {"name": name, "price": price, "can_buy": can_buy}


def test_first_round_buys_by_rank_and_second_round_fills_largest_gap():
    candidates = [candidate(name, price) for name, price in zip("ABCD", (65, 22, 20, 30))]
    orders, events = _plan_rank_buys(20_000, 16_100, 100, 4, None, 100, 0.01, [], candidates)
    # 首轮后现金只够再补一手。C 的仓位缺口大于 B，且再买一手仍低于等权目标。
    assert orders == [("A", 100, 65), ("B", 100, 22), ("C", 200, 20), ("D", 100, 30)]
    assert events == []


@pytest.mark.parametrize(("cash", "cap", "front", "log_key", "log_args"), [
    (20_000, 25, candidate("A", 65), "sel.rank_skip_cap", {"cost": 6500, "cap": 5000}),
    (5_000, None, candidate("A", 50), "sel.rank_skip_cash", {"cost": 5000}),
    (20_000, None, candidate("A", 20, False), "sel.buy_blocked", {}),
])
def test_unbuyable_front_rank_is_replaced(cash, cap, front, log_key, log_args):
    candidates = [front, candidate("B", 30), candidate("C", 15)]
    orders, events = _plan_rank_buys(20_000, cash, 100, 2, cap, 100, 0.01, [], candidates)
    assert [name for name, _, _ in orders] == ["B", "C"]
    assert events == [(log_key, {"name": "A", **log_args})]


@pytest.mark.parametrize("top_up", [False, True])
def test_top_up_undervalued_kept_position(top_up):
    kept = [{**candidate("A", 10), "value": 1000}, {**candidate("B", 10, False), "value": 1000}]
    orders, events = _plan_rank_buys(20_000, 18_000, 100, 4, None, 100, 0.01, kept,
                                    [candidate("C", 20), candidate("D", 30)], top_up=top_up)
    assert orders == [("C", 200, 20), ("D", 100, 30)] + ([("A", 400, 10)] if top_up else [])
    assert events == []


def test_fewer_buyable_candidates_do_not_raise_equal_target():
    orders, events = _plan_rank_buys(20_000, 20_000, 100, 4, None, 100, 0.01, [], [candidate("A", 20)])
    assert orders == [("A", 200, 20)]
    assert events == []


BASE = {"kind": "selection", "universe": "hs300", "top_n": 4, "rebalance": 3, "position_pct": 100,
        "factors": [{"key": "ep", "weight": 1, "direction": 1}]}
BROKER = BrokerConfig(cash=20_000, commission=0, min_commission=0, stamp_duty=0, slippage=0)


def ranked_panel(days=5):
    panel = make_panel(n=6, days=days)
    for field in ("open", "high", "low", "close", "raw_open", "raw_close", "raw_preclose"):
        panel[field].iloc[:, :] = [65, 120, 21, 24, 25, 30]
    panel["pe"].iloc[:, :] = [10, 12, 14, 16, 18, 20]
    panel.can_buy.iloc[:, :] = True
    panel.can_sell.iloc[:, :] = True
    return panel


def test_implicit_and_explicit_equal_are_identical():
    panel = ranked_panel()
    implicit = run_selection(panel, BASE, BROKER)
    explicit = run_selection(panel, {**BASE, "allocation": "equal"}, BROKER)
    for field in ("equity", "orders", "trades"):
        pd.testing.assert_frame_equal(getattr(implicit, field), getattr(explicit, field))
    for field in ("metrics", "logs", "pending", "positions", "schedule"):
        assert getattr(implicit, field) == getattr(explicit, field)


def test_run_selection_loads_backup_feeds_and_buys_expensive_leader():
    panel = ranked_panel(days=3)
    leader, too_expensive, third, fourth, backup, _ = panel.codes
    equal = run_selection(panel, BASE, BROKER)
    rank = run_selection(panel, {**BASE, "allocation": "rank"}, BROKER)
    assert equal.orders["symbol"].tolist() == [third, fourth]
    assert rank.orders["symbol"].tolist() == [leader, third, fourth, backup]
    assert rank.orders["size"].tolist() == [100, 200, 200, 100]
    assert rank.schedule.picks[panel.calendar[0]] == [leader, too_expensive, third, fourth]
    assert [(key, kw["name"]) for _, key, kw in rank.logs if key == "sel.rank_skip_cap"] == [
        ("sel.rank_skip_cap", too_expensive),
    ]


def test_keep_buffer_preserves_an_actual_backup_holding():
    panel = ranked_panel()
    leader, too_expensive, third, fourth, backup, challenger = panel.codes
    # 第二期挑战者进入前四。第一期因第二名过贵而实际买入的替补仍排在前六。
    panel["pe"].loc[panel.calendar[3]:, challenger] = 13
    spec = {**BASE, "allocation": "rank"}
    no_buffer = run_selection(panel, spec, BROKER)
    with_buffer = run_selection(panel, {**spec, "keep_n": 6}, BROKER)
    assert list(no_buffer.orders.iloc[4:][["symbol", "side"]].itertuples(index=False, name=None)) == [
        (fourth, "sell"), (backup, "sell"), (challenger, "buy"),
    ]
    assert with_buffer.orders["symbol"].tolist() == [leader, third, fourth, backup]
    assert with_buffer.schedule.picks[panel.calendar[3]] == [leader, too_expensive, third, fourth]


def test_pending_matches_planner_and_next_open_at_same_prices():
    panel = ranked_panel(days=4)
    next_day = panel.calendar[-1] + pd.offsets.BDay()
    start = panel.calendar[-1]
    spec = {**BASE, "allocation": "rank"}
    pending = run_selection(panel, spec, BROKER, start=start, next_days=[next_day]).pending
    items = [candidate(code, panel["raw_close"].loc[start, code]) for code in panel.codes]
    orders, _ = _plan_rank_buys(20_000, 20_000, 100, 4, None, 100, 0.01, [], items)
    assert pending == [{"symbol": name, "side": "buy", "size": size, "ref_price": price,
                        "reason": ("sel.reason_picked", {})} for name, size, price in orders]
    opened = run_selection(ranked_panel(days=5), spec, BROKER, start=start).orders
    assert opened["time"].tolist() == [next_day] * len(orders)
    assert list(opened[["symbol", "size", "price"]].itertuples(index=False, name=None)) == orders


@pytest.mark.parametrize(("lang", "auto", "explicit"), [
    ("zh", "【资金分配】排名优先（单只上限自动 50%）", "【资金分配】排名优先（单只上限 35%）"),
    ("en", "【Allocation】Rank priority (auto cap 50%)", "【Allocation】Rank priority (single cap 35%)"),
])
def test_rank_description_and_equal_compatibility(lang, auto, explicit):
    base = strategies.describe(BASE, lang)
    assert strategies.describe({**BASE, "allocation": "equal", "max_single_pct": 35}, lang) == base
    rank = {**BASE, "allocation": "rank"}
    assert strategies.describe(rank, lang) == f"{base}\n{auto}"
    assert strategies.describe({**rank, "max_single_pct": 35}, lang) == f"{base}\n{explicit}"


@pytest.mark.nicegui_main_file("tests/gui_main.py")
async def test_rank_controls_and_spec_round_trip(user, monkeypatch):
    from gui import state
    from gui.pages.selection.backtest import _backtest_form, apply_spec, current_spec
    from gui.pages.selection.common import sp_state
    from simplequant import llm

    monkeypatch.setattr(state, "STATE", {})
    monkeypatch.setattr(llm, "load_config", lambda: None)
    monkeypatch.setattr(strategies, "list_strategies", lambda: {})
    panel = ranked_panel()
    sp = sp_state()
    start = str(panel.calendar[0].date())
    ctx = SimpleNamespace(panel=panel, start=start, end=str(panel.calendar[-1].date()), panel_start=start,
                          lo=None, changed=lambda: None)

    @ui.page("/rank-allocation-test")
    def page():
        _backtest_form(sp, ctx, lambda: None)

    await user.open("/rank-allocation-test")
    user.find(marker="sp_advanced").elements.pop().set_value(True)
    allocation = user.find(marker="sp_allocation").elements.pop()
    assert allocation.value == "equal"
    await user.should_not_see(marker="sp_max_single_pct")
    allocation.set_value("rank")
    cap = user.find(marker="sp_max_single_pct").elements.pop()
    assert cap.props["placeholder"] == "自动（19%）"
    user.find(marker="sp_top_n").elements.pop().set_value(4)
    assert cap.props["placeholder"] == "自动（47.5%）"
    with user.scope(marker="sp_advanced"):
        user.find(ui.slider).elements.pop().set_value(80)
    assert cap.props["placeholder"] == "自动（40%）"
    assert current_spec(sp)["allocation"] == "rank"
    assert "max_single_pct" not in current_spec(sp)
    cap.set_value(35)
    saved = current_spec(sp)
    assert saved["max_single_pct"] == 35.0
    cap.set_value(None)
    assert "max_single_pct" not in current_spec(sp)
    allocation.set_value("equal")
    await user.should_not_see(marker="sp_max_single_pct")
    assert "allocation" not in current_spec(sp)
    apply_spec(sp, saved)
    assert current_spec(sp) == saved
    apply_spec(sp, BASE)
    assert sp["allocation"] == "equal" and sp["max_single_pct"] is None
