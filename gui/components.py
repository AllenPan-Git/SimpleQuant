"""各页面共用的设置区块与展示组件：数据选择、资金与费率、指标卡片、可信度检查、模拟账户一览等"""

import copy
import datetime as dt
from dataclasses import dataclass, field

import pandas as pd
from nicegui import ui

from simplequant.data import library
from simplequant.data.ratio_adjust import is_additive
from simplequant.engine import BrokerConfig, COST_PRESETS
from simplequant.rules import INDICATORS, required_columns, macro_columns, requires_of
from simplequant.rules.schema import BARS_PER_YEAR
from gui import state
from gui.common import t, p, lang
from gui.widgets import section, notice
from ui import shared
from ui.shared import TILE_ROWS, TILE_HELP, DCA_TILE_ROWS, DCA_TILE_HELP, fmt_metric, dataset_label

DENSE = "outlined dense options-dense"


# ---------------- 数据 ----------------
@dataclass
class DataPick:
    """数据选择区块的当前值（控件改动时原地更新，并调用 on_change）"""
    ids: list = field(default_factory=list)
    start: dt.date | None = None
    end: dt.date | None = None
    error: str = ""
    freqs: set = field(default_factory=set)
    union: bool = False           # 批量回测：区间取各标的数据的并集（每个标的只用自己有数据的部分）
    refresh: object = None        # 切换 union 后调用，重新计算可选区间
    set_ids: object = None        # set_ids(ids)：在下拉框里换选数据（与手动选择一样触发 on_change）

    @property
    def date_range(self):
        return (self.start, self.end) if self.ids and not self.error and self.start and self.end else None

    def snapshot(self):
        return DataPick(ids=list(self.ids), start=self.start, end=self.end, error=self.error,
                        freqs=set(self.freqs), union=self.union)

    def signature(self, broker: BrokerConfig) -> tuple:
        return (tuple(self.ids), self.date_range, broker)


def data_selector(by_id: dict, key: str, on_change) -> DataPick:
    """选数据 + 日期区间；key 区分页面（其他页面可在 state.STATE[f"{key}_ids"] 预选数据）"""
    lg = lang()
    ids = [library.resolve(i) for i in state.STATE.get(f"{key}_ids", [next(iter(by_id))])]   # 被新下载替换的改用新数据
    ids = [i for i in dict.fromkeys(ids) if i in by_id]
    pick = DataPick(ids=ids)

    with section(t("bt.data"), "storage"):
        sel = ui.select({i: dataset_label(m, lg) for i, m in by_id.items()}, label=t("bt.pick_assets"),
                        value=ids, multiple=True).props(DENSE + " use-chips").classes("w-full").mark(f"{key}_ids")
        with ui.row().classes("w-full items-start gap-3"):
            start = ui.input(t("data.start")).props("outlined dense type=date").classes("w-44").mark(f"{key}_start")
            end = ui.input(t("data.end")).props("outlined dense type=date").classes("w-44").mark(f"{key}_end")
            span = ui.label().classes("sq-muted text-sm self-center")
        err = ui.label().classes("text-negative text-sm")

    saved_range = state.STATE.get(f"{key}_range")

    def bounds():
        if not pick.ids:
            return None, None
        if pick.union:
            return (min(dt.date.fromisoformat(by_id[i].start) for i in pick.ids),
                    max(dt.date.fromisoformat(by_id[i].end) for i in pick.ids))
        return (max(dt.date.fromisoformat(by_id[i].start) for i in pick.ids),
                min(dt.date.fromisoformat(by_id[i].end) for i in pick.ids))

    def refresh(reset_range: bool):
        lo, hi = bounds()
        pick.freqs = {by_id[i].freq for i in pick.ids}
        pick.error = ""
        if len(pick.freqs) > 1:
            pick.error = t("bt.mixed_freq")
        elif pick.ids and lo >= hi:
            pick.error = t("bt.no_overlap")
        if lo and hi and lo < hi:
            if reset_range or not pick.start:
                pick.start, pick.end = lo, hi
            pick.start, pick.end = max(pick.start, lo), min(pick.end, hi)
            start.props(f"min={lo} max={hi}")
            end.props(f"min={lo} max={hi}")
            start.value, end.value = str(pick.start), str(pick.end)
            span.text = t("gui.available", lo=lo, hi=hi)
        err.text = pick.error
        err.set_visibility(bool(pick.error))
        state.STATE[f"{key}_ids"] = list(pick.ids)
        if pick.start:
            state.STATE[f"{key}_range"] = (pick.start, pick.end)

    def on_ids(e):
        pick.ids = list(e.value or [])
        refresh(reset_range=True)
        on_change()

    def on_date(e, which):
        try:
            d = dt.date.fromisoformat(e.value)
        except (TypeError, ValueError):
            setattr(pick, which, None)
            on_change()
            return
        lo, hi = bounds()
        if lo and hi:
            d = min(max(d, lo), hi)
        setattr(pick, which, d)
        if len(pick.freqs) <= 1:
            pick.error = t("bt.no_overlap") if pick.start and pick.end and pick.start > pick.end else ""
            err.text = pick.error
            err.set_visibility(bool(pick.error))
        if pick.start and pick.end:
            state.STATE[f"{key}_range"] = (pick.start, pick.end)
        on_change()

    def on_union():
        refresh(reset_range=True)
        on_change()

    pick.refresh = on_union
    pick.set_ids = sel.set_value
    pick.union = state.STATE.get(f"{key}_mode") == "batch" and len(pick.ids) > 1
    if saved_range and pick.ids:
        pick.start, pick.end = saved_range
    refresh(reset_range=not (saved_range and pick.ids))
    sel.on_value_change(on_ids)
    start.on_value_change(lambda e: on_date(e, "start"))
    end.on_value_change(lambda e: on_date(e, "end"))
    return pick


def load_prices(by_id: dict, pick: DataPick, warm: bool = False) -> dict:
    """warm：保留区间开始前的全部数据（预热指标用，交易起点见 warm_start）"""
    names = shared.asset_names(by_id, pick.ids, lang())
    frames = {names[i]: library.load(i) for i in pick.ids}
    if warm:
        end = pd.Timestamp(pick.end) + pd.Timedelta(days=1)
        return {name: df[df.index < end] for name, df in frames.items()}
    return shared.slice_prices(frames, pick.date_range)


def _pct_uses(spec: dict | None) -> list:
    """规则里用到历史百分位（pe_pct / pb_pct / erp_pct）的条件两侧；估值定投模板按同样的格式给出"""
    if spec and spec.get("kind") == "template" and spec.get("template") == "value_dca":
        years = (spec.get("params") or {}).get("years", 5)
        return [{"ind": "pe_pct", "params": {"years": years}}]
    if not spec or spec.get("kind") != "rule":
        return []
    return [s for side in ("buy", "sell") for c in (spec["rule"].get(side) or {}).get("conditions", [])
            for s in (c["left"], c["right"]) if s.get("ind") in ("pe_pct", "pb_pct", "erp_pct")]


def warm_start(pick: DataPick, spec: dict | None) -> pd.Timestamp | None:
    """
    规则用到估值历史百分位时，区间开始前的数据只用来预热指标（百分位要回看好几年，只用区间内的数据算会缺一大段），
    交易与收益从区间起点算；返回这个交易起点，其他情况返回 None（行情照常截到区间内）
    """
    return pd.Timestamp(pick.start) if _pct_uses(spec) and pick.date_range else None


def prepare_prices(by_id: dict, pick: DataPick, broker: BrokerConfig, spec: dict | None = None) -> tuple[dict, dict, dict]:
    """
    回测用的行情；现金分红模式下换成「不复权价 + 分红」计算的行情（可能要联网下载，放在后台线程调用）。
    规则用到利率条件时并入利率数据；用到估值历史百分位时带上区间开始前的数据（交易起点用 warm_start）。
    返回 (行情, 没能改用现金分红的 {名称: 原因}, 按复权价补上分红的 {名称: 日期})
    """
    prices = with_rates(load_prices(by_id, pick, warm_start(pick, spec) is not None), spec)
    if broker.dividend != "cash":
        return prices, {}, {}
    from simplequant.data import cash_dividend
    names = shared.asset_names(by_id, pick.ids, lang())
    prices, skipped, patched = cash_dividend.prepare([(names[i], by_id[i], prices[names[i]]) for i in pick.ids])
    return with_rates(prices, spec), skipped, patched


def rates_needed(spec: dict | None) -> set:
    return macro_columns(spec["rule"]) if spec and spec.get("kind") == "rule" else set()


def with_rates(prices: dict, spec: dict | None) -> dict:
    """规则用到利率 / 信用利差时，把它们并入各标的行情；本机没有利率数据时报错（请先在数据页下载）"""
    cols = rates_needed(spec)
    if not cols:
        return prices
    from simplequant.bonds.rates import RatesStore, attach
    st = RatesStore()
    if not st.ready():
        raise ValueError(t("rates.need"))
    return attach(prices, cols, st.load())


def dividend_notices(skipped: dict, patched: dict):
    """现金分红模式下：哪些标的仍按分红再投资、哪些补了分红数据"""
    zh = lang() == "zh"
    sep, lst = ("；", "、") if zh else ("; ", ", ")
    if skipped:
        items = sep.join(f"{n}（{t('cd.reason_' + r)}）" if zh else f"{n} ({t('cd.reason_' + r)})"
                         for n, r in skipped.items())
        notice(t("cd.skipped", items=items), "info", "warning")
    if patched:
        items = sep.join(f"{n}{'：' if zh else ': '}{lst.join(map(str, ds))}" for n, ds in patched.items())
        notice(t("cd.patched", items=items), "info", "info")


# ---------------- 资金与费率 ----------------
def broker_settings(key: str, default_preset: str = "etf", default_cash: int = 100_000, show_t1: bool = True,
                    show_dividend: bool = False, show_contribution: bool = False,
                    contribution_help: str = "bt.contribution_help", on_change=None):
    """返回一个函数，调用时按当前控件值生成 BrokerConfig；show_contribution：显示定投的每期追加资金；
    on_change：任一控件改了之后调用（页面上的设置摘要跟着变）"""
    saved = state.STATE.setdefault(f"{key}_broker", {"cash": default_cash, "preset": default_preset, "t1": True,
                                                    "slippage": 5.0, "custom": {}})
    saved.setdefault("dividend", "reinvest")
    saved.setdefault("limit", True)
    saved.setdefault("contribution", 0)
    saved.setdefault("contribution_freq", "monthly")
    saved.setdefault("cash_yield", 0)
    presets = list(COST_PRESETS)
    with section(t("bt.costs"), "account_balance"):
        with ui.row().classes("w-full items-center gap-3"):
            # 下限 1000 元：定投常见的小额起步（如初始 2000、每月 2000）
            cash = ui.number(t("bt.cash"), value=saved["cash"], min=1_000, max=100_000_000, step=1_000,
                             precision=0, format="%.0f").props("outlined dense").classes("w-48")
            preset = ui.select({k: p(COST_PRESETS[k]["label"]) for k in presets}, label=t("bt.cost_preset"),
                               value=saved["preset"]).props(DENSE).classes("w-48")
            cy = ui.number(t("bt.cash_yield"), value=saved["cash_yield"], min=0, max=20, step=0.5, precision=2)                 .props("outlined dense").classes("w-44").tooltip(t("bt.cash_yield_help")).mark(f"{key}_cash_yield")
            t1 = ui.switch(t("bt.t1"), value=saved["t1"]).tooltip(t("bt.t1_help")) if show_t1 else None
            limit = ui.switch(t("bt.limit"), value=saved["limit"]).tooltip(t("bt.limit_help")).mark(f"{key}_limit") if show_t1 else None
        add = freq = None
        if show_contribution:
            with ui.row().classes("w-full items-center gap-3"):
                add = ui.number(t("bt.contribution"), value=saved["contribution"], min=0, max=10_000_000, step=500,
                                precision=0, format="%.0f").props("outlined dense").classes("w-48")                     .mark(f"{key}_contribution")
                freq = ui.select({"monthly": t("bt.contrib_monthly"), "weekly": t("bt.contrib_weekly")},
                                 label=t("bt.contrib_freq"), value=saved["contribution_freq"])                     .props(DENSE).classes("w-36")
                ui.icon("help_outline").classes("sq-muted").tooltip(t(contribution_help))                     .props("max-width=420px")
        div = None
        if show_dividend:
            with ui.row().classes("w-full items-center gap-3"):
                ui.label(t("bt.dividend")).classes("text-sm")
                div = ui.radio({"reinvest": t("bt.div_reinvest"), "cash": t("bt.div_cash")}, value=saved["dividend"])                     .props("inline dense").mark(f"{key}_dividend")
                ui.icon("help_outline").classes("sq-muted").tooltip(t("bt.dividend_help"))                     .props("max-width=420px")
        with ui.expansion(t("bt.cost_detail")).classes("w-full").props("dense"):
            with ui.row().classes("w-full gap-3"):
                comm = ui.number(t("bt.commission"), min=0, max=30, step=0.1).props("outlined dense").classes("w-40")
                minc = ui.number(t("bt.min_comm"), min=0, max=20, step=1).props("outlined dense").classes("w-40")
                stamp = ui.number(t("bt.stamp"), min=0, max=20, step=0.5).props("outlined dense").classes("w-40")
                slip = ui.number(t("bt.slippage"), value=saved["slippage"], min=0, max=100, step=1) \
                    .props("outlined dense").classes("w-40")

    def fill_costs():
        """换费率预设时填入该预设的默认值（改过的保留在 custom[预设] 里）"""
        c = COST_PRESETS[preset.value]
        mine = saved["custom"].get(preset.value, {})
        comm.value = mine.get("commission", round(c["commission"] * 1e4, 4))
        minc.value = mine.get("min_commission", c["min_commission"])
        stamp.value = mine.get("stamp_duty", round(c["stamp_duty"] * 1e4, 4))

    def remember(_=None):
        saved.update(cash=cash.value or default_cash, preset=preset.value, slippage=slip.value or 0,
                     t1=t1.value if t1 else True, dividend=div.value if div else "reinvest",
                     limit=limit.value if limit else True, cash_yield=cy.value or 0)
        if add:
            saved.update(contribution=add.value or 0, contribution_freq=freq.value)
        saved["custom"][preset.value] = {"commission": comm.value or 0, "min_commission": minc.value or 0,
                                         "stamp_duty": stamp.value or 0}
        if on_change:
            on_change()

    fill_costs()
    preset.on_value_change(lambda e: (fill_costs(), remember()))
    for el in (cash, comm, minc, stamp, slip, cy) + ((t1, limit) if t1 else ()) + ((div,) if div else ())             + ((add, freq) if add else ()):
        el.on_value_change(remember)

    def make() -> BrokerConfig:
        return BrokerConfig(cash=float(cash.value or default_cash), commission=(comm.value or 0) / 1e4,
                            min_commission=float(minc.value or 0), stamp_duty=(stamp.value or 0) / 1e4,
                            slippage=(slip.value or 0) / 1e4, t_plus_1=t1.value if t1 else True,
                            dividend=div.value if div else "reinvest", price_limit=limit.value if limit else True,
                            contribution=float(add.value or 0) if add else 0.0,
                            contribution_freq=freq.value if freq else "monthly",
                            cash_yield=(cy.value or 0) / 100)

    def load(broker: dict):
        """把保存策略时记下的资金与费率（asdict(BrokerConfig)）填回控件和页面记住的设置"""
        from gui.plan_io import restore_broker
        restore_broker(key, {"broker": broker}, saved)
        want = copy.deepcopy(saved)          # 下面每改一个控件都会 remember()，先把目标值复制出来
        costs = want["custom"][want["preset"]]
        cash.value, preset.value = want["cash"], want["preset"]
        comm.value, minc.value, stamp.value = costs["commission"], costs["min_commission"], costs["stamp_duty"]
        slip.value = want["slippage"]
        cy.value = want.get("cash_yield", 0)
        if t1:
            t1.value, limit.value = want["t1"], want["limit"]
        if div:
            div.value = want["dividend"]
        if add:
            add.value, freq.value = want["contribution"], want["contribution_freq"]
        remember()
    make.load = load
    return make


def unadjusted_warning(by_id: dict, ids: list) -> str | None:
    """选了不复权数据：除权日价格下跳会产生假信号（聚宽实测 510300 多出两次假卖出）"""
    names = [by_id[i].name for i in ids if not by_id[i].adjust]
    return t("bt.unadjusted", names="、".join(names) if lang() == "zh" else ", ".join(names)) if names else None


def fallback_warning(by_id: dict, ids: list) -> str | None:
    """加法复权的数据（改为等比复权之前下载的，或下载时取不到复权因子）：涨跌幅被压缩，提示重新下载"""
    names = [by_id[i].name for i in ids if is_additive(by_id[i])]
    return t("bt.additive", names="、".join(names) if lang() == "zh" else ", ".join(names)) if names else None


def bench_label(universe: str, total_return: bool) -> str:
    """选股 / 模拟盘资产曲线的基准名：股票池是全收益指数，没下载到时退回价格指数（不含分红）"""
    from simplequant.stocks import UNIVERSES, universe as U
    if U.kind(universe) == "cb":
        return t("cb.bench_label")
    name = p(UNIVERSES[universe]["label"])
    return t("sp.bench_label", name=name) if total_return else t("sp.bench_label_price", name=name)


def percentile_warnings(by_id: dict, pick: DataPick, spec: dict) -> list[tuple[str, str]]:
    """
    规则用到估值历史百分位、区间开始前还有数据时：这些数据只用来预热（见 warm_start），先说明一句；
    区间开始前的估值数据不足回看年数的，再逐个提示。返回 [(文字, "info" / "warning")]
    """
    uses = _pct_uses(spec)
    if not uses or not pick.ids or not (pick.start and pick.end):
        return []
    try:
        years = max(int((s.get("params") or {}).get("years", 5)) for s in uses)
    except (TypeError, ValueError):
        years = 5
    cols = {c for s in uses for c in requires_of(s["ind"]) if not INDICATORS[c].get("macro")}
    rates_first = None                # 股债利差还要利率数据（2015 年起），比估值晚开始时从它算
    if any(INDICATORS[c].get("macro") for s in uses for c in requires_of(s["ind"])):
        from simplequant.bonds.rates import RatesStore
        rates = RatesStore().load()
        rates_first = rates.index.min() if len(rates) else None
    start = pd.Timestamp(pick.start)
    names, out, earlier = shared.asset_names(by_id, pick.ids, lang()), [], False
    for i in pick.ids:
        df = library.load(i)
        earlier = earlier or (len(df) > 0 and df.index[0] < start)
        have = sorted(cols & set(df.columns))
        first = df[have].dropna(how="all").index.min() if have else None
        if first is not None and rates_first is not None:
            first = max(first, rates_first)
        if first is None or pd.isna(first) or first >= start:
            continue          # 没有估值数据（missing_factor_warnings 会提示），或区间前没有估值数据（与原来一样）
        before = int(((df.index >= first) & (df.index < start)).sum())
        if before < years * BARS_PER_YEAR:
            out.append((t("bt.pct_short", name=names[i], years=years, before=f"{before / BARS_PER_YEAR:.1f}"),
                        "warning"))
    return ([(t("bt.pct_warm", start=f"{start:%Y-%m-%d}"), "info")] if earlier else []) + out


def rates_missing(spec: dict) -> bool:
    """规则用到利率 / 利差条件，但还没有中债利率数据"""
    if spec.get("kind") != "rule" or not macro_columns(spec["rule"]):
        return False
    from simplequant.bonds.rates import RatesStore
    return not RatesStore().ready()


def missing_factor_warnings(by_id: dict, ids: list, spec: dict) -> list[str]:
    """规则用到估值/换手因子，但所选数据没有对应列时的提示（缺利率不在这里提示，工作台就地更新）"""
    if spec.get("kind") != "rule":
        return []
    need, out = required_columns(spec["rule"]) - macro_columns(spec["rule"]), []
    for i in ids:
        lacking = sorted(need - set(library.load(i).columns))
        if lacking:
            names = ", ".join(p(INDICATORS[c]["label"]) for c in lacking)
            out.append(t("bt.missing_factor", name=by_id[i].name, cols=names))
    return out


# ---------------- 模拟账户一览 ----------------
_ACCT_COLS = "minmax(0, 1fr) 130px 100px 150px 150px"
_ACCT_STATUS_COLOR = {"failed": "var(--sq-red)", "unreadable": "var(--sq-red)", "stale": "var(--sq-gold)",
                      "data_pending": "var(--sq-gold)", "paused": "var(--sq-faint)"}


def accounts_table(accounts: list, on_open, calendar: pd.DatetimeIndex | None = None, rows: list | None = None,
                   selected: str | None = None):
    """模拟账户一览（首页、模拟盘页共用）：每行一个账户，点一行调用 on_open(账户 id)；selected 那一行高亮。
    已算好 shared.account_rows 时传 rows；calendar 为空时读本地交易日历（不联网），读不到时不判断数据是否过期"""
    if rows is None and calendar is None:
        try:
            from simplequant.paper import load_calendar
            calendar = load_calendar(refresh_if_stale=False)
        except Exception:  # noqa: BLE001
            calendar = None
    if rows is None:
        rows = shared.account_rows(accounts, calendar)
    with ui.column().classes("w-full gap-0").mark("acct_table"):
        with ui.element("div").classes("sq-acct-row w-full grid items-baseline pb-2 sq-rule-bottom") \
                .style(f"grid-template-columns: {_ACCT_COLS}"):
            for i, key in enumerate(("name", "value", "ret", "trades", "status")):
                ui.label(t(f"acct.col_{key}")).classes("sq-muted text-xs" + (" text-right" if i in (1, 2) else
                                                                               " pl-4" if i == 3 else ""))
        for r in rows:
            _account_line(r, on_open, r["id"] == selected)
    return rows


def _account_line(r: dict, on_open, selected: bool = False):
    st, ret = r["status"], r["ret"]
    with ui.element("div").classes("sq-acct-row w-full grid items-baseline py-3 sq-rule-bottom sq-hover-row"
                                   + (" sq-acct-sel" if selected else "")) \
            .style(f"grid-template-columns: {_ACCT_COLS}").on("click", lambda: on_open(r["id"])) \
            .mark(f"acct:{r['id']}"):
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(r["name"]).classes("sq-serif text-base sq-hover-title truncate")
            ui.label(t(f"acct.kind_{r['kind']}") if r["kind"] in ("single", "selection", "portfolio") else "") \
                .classes("sq-muted text-xs")
        ui.label(shared.num(r["value"], 0)).classes("sq-fig text-right")
        ui.label(("+" if ret is not None and ret >= 0 else "") + shared.pct(ret)) \
            .classes("sq-fig text-right " + ("" if ret is None else "sq-up" if ret >= 0 else "sq-down"))
        ui.label(t("acct.trades", n=r["trades"], d=r["execute_on"][5:]) if r["trades"] else t("acct.no_trades")) \
            .classes("text-sm pl-4" + ("" if r["trades"] else " sq-muted"))
        lbl = ui.label(t(f"acct.st_{st}", n=r["lag"])).classes("text-sm") \
            .style(f"color: {_ACCT_STATUS_COLOR.get(st, 'var(--sq-text2)')}")
        if r["error"]:
            lbl.tooltip(r["error"])


# ---------------- 结果 ----------------
def metric_tile(label: str, value: str, delta: str | None = None, help_text: str | None = None,
                delta_good: bool | None = None):
    """单个指标：上方一条细线 + 小字标签 + 大号数字（研究报告风格，不用卡片）"""
    with ui.column().classes("sq-tile gap-0 min-w-0") as card:
        ui.label(label).classes("sq-muted text-xs")
        ui.label(value).classes("sq-fig text-2xl")
        if delta:
            # A 股习惯：涨红跌绿，与图表一致
            ui.label(delta).classes("text-xs " + ("sq-muted" if delta_good is None else
                                                  "sq-up" if delta_good else "sq-down"))
    if help_text:
        card.tooltip(help_text)
    return card


def _fig_cell(k: str, m: dict, helps: dict):
    cls = None
    v = m.get(k)
    if k in ("total_return", "cagr", "excess_return", "xirr", "profit") and v == v and v is not None:
        cls = "sq-up" if v >= 0 else "sq-down"
    elif k == "max_drawdown":
        cls = "sq-down"
    with ui.element("div") as cell:
        ui.label(t("bt.report_excess") if k == "excess_return" else t(f"m.{k}")).classes("k")
        ui.label(fmt_metric(k, v)).classes("v " + (cls or ""))
    if k in helps:
        cell.tooltip(t(helps[k]))


def metric_tiles(m: dict, *, details: bool = False):
    """报告首行展示核心表现，其余指标在折叠区展示。"""
    dca = "invested" in m
    rows, helps = (DCA_TILE_ROWS, {**TILE_HELP, **DCA_TILE_HELP}) if dca else (TILE_ROWS, TILE_HELP)
    summary = ("total_return", "xirr", "excess_return", "max_drawdown") if dca else (
        "total_return", "cagr", "excess_return", "max_drawdown", "sharpe",
    )
    visible = [summary]
    columns = len(summary)
    if details:
        remaining = [k for row in rows for k in row if k not in summary]
        columns = 4 if dca else 3
        visible = [remaining[start:start + columns] for start in range(0, len(remaining), columns)]
    for i, row in enumerate(visible):
        with ui.element("div").classes("sq-figs" + (" sq-figs-details" if details else "")
                                       + (" sq-figs-sub" if i else "")) \
                .style(f"grid-template-columns: repeat({columns}, minmax(0, 1fr))") \
                .mark(f"report_metrics_row:{i}" if details else "report_metrics_summary"):
            for k in row:
                _fig_cell(k, m, helps)


def dd_duration_tile(m: dict):
    """最大回撤持续时间指标卡"""
    days = m.get("max_dd_duration")
    val = t("m.days_fmt", n=int(days)) if days is not None and days == days else "—"
    delta = t("m.dd_unrecovered") if m.get("max_dd_unrecovered") else None
    return metric_tile(t("m.max_dd_duration"), val, delta=delta, help_text=t("help.max_dd_duration"),
                       delta_good=False if delta else None)


def period_breakdown_section(equity: pd.DataFrame, *, risk_free: float = 0.02, benchmark_label: str | None = None):
    """分年度绩效表 + 滚动 12 个月收益折叠区（择时与选股回测共用）"""
    from simplequant.engine.results import rolling_12m_returns, yearly_stats
    from gui.widgets import df_table, plot
    from ui.charts import rolling_12m_chart

    with ui.expansion(t("bt.period_breakdown"), icon="calendar_month").props("header-class=px-0") \
            .classes("w-full sq-rule-bottom mt-4").mark("report_period_breakdown"):
        yr = yearly_stats(equity, risk_free=risk_free)
        ui.label(t("bt.yearly_title")).classes("sq-serif text-base font-semibold")
        if not yr.empty:
            tbl = pd.DataFrame({
                t("col.year"): yr["year"].astype(int),
                t("col.yearly_ret"): yr["return"].map(shared.pct),
                t("col.yearly_bench"): yr["benchmark_return"].map(shared.pct),
                t("col.yearly_excess"): yr["excess_return"].map(shared.pct),
                t("col.yearly_sharpe"): yr["sharpe"].map(lambda v: shared.num(v, 2)),
                t("col.yearly_dd"): yr["max_drawdown"].map(shared.pct),
                t("col.trading_days"): yr["trading_days"].astype(int),
            })
            df_table(tbl).mark("yearly_stats_table")
        ui.label(t("bt.yearly_note")).classes("sq-muted text-xs pt-1")

        ui.separator().classes("my-4")
        ui.label(t("bt.rolling_12m_title")).classes("sq-serif text-base font-semibold")
        roll = rolling_12m_returns(equity)
        if roll["series"].empty:
            ui.label(t("bt.rolling_12m_short")).classes("sq-muted text-sm")
        else:
            with ui.grid().classes("w-full gap-3 grid-cols-2 md:grid-cols-4 pt-2 pb-3"):
                metric_tile(t("bt.rolling_12m_pos"), shared.pct(roll["positive_ratio"]))
                metric_tile(t("bt.rolling_12m_med"), shared.pct(roll["median"]))
                metric_tile(t("bt.rolling_12m_max"), shared.pct(roll["max"]))
                metric_tile(t("bt.rolling_12m_min"), shared.pct(roll["min"]))
            plot(rolling_12m_chart(roll, lang(), benchmark_label))


CRED_STYLE = {"warn": ("warning", "warning"), "note": ("info", "info"), "ok": ("check_circle", "info")}


def credibility_box(findings: list[dict], pending: str | None = None):
    """可信度检查（engine/credibility.py 的结果）：浮点参数是比例，显示成百分数；pending：仍在进行的检查（显示在最后）"""
    if not findings and not pending:
        return
    with ui.column().classes("w-full gap-2").mark("credibility"):
        with ui.row().classes("w-full items-baseline gap-3"):
            ui.label(t("cred.title")).classes("font-semibold")
            ui.label(t("cred.caption")).classes("sq-muted text-xs")
        for f in sorted(findings, key=lambda f: list(CRED_STYLE).index(f["level"])):     # 问题排在前面
            args = {k: shared.pct(v, 1) if isinstance(v, float) else v for k, v in f["args"].items()}
            icon, kind = CRED_STYLE[f["level"]]
            notice(t(f["key"], **args), icon, kind)
        if pending:
            with ui.row().classes("items-center gap-2 px-1").mark("cred_pending"):
                ui.spinner(size="1.2em")
                ui.label(pending).classes("sq-muted text-sm")


def walkforward_results(res, labels: dict, metric: str, stitch_label: str, note: str, fmt_param=None):
    """滚动优化结果（参数优化页和选股页共用）；fmt_param(列名, 值) 把离散参数显示成文字"""
    from ui.charts import walkforward_chart, param_stability_chart
    from gui.widgets import plot, df_table
    lg = lang()
    m, bm = res.metrics, res.baseline_metrics
    ui.separator().classes("my-2")
    with ui.column().classes("gap-1"):
        ui.label(t("wf.results")).classes("text-xl font-semibold")
        ui.label(t("wf.caption", n=len(res.windows), start=f"{res.windows['test_start'].iloc[0]:%Y-%m-%d}",
                   end=f"{res.windows['test_end'].iloc[-1]:%Y-%m-%d}", stitch=stitch_label)).classes("sq-muted text-sm")
    diff = m["total_return"] - bm["total_return"]
    with ui.grid().classes("w-full gap-3 grid-cols-2 md:grid-cols-5"):
        metric_tile(t("wf.oos_return"), fmt_metric("total_return", m["total_return"]),
                    t("wf.vs_base", v=fmt_metric("total_return", diff)), None, diff >= 0)
        if "xirr" in m:                          # 定投：看资金加权的年化
            metric_tile(t("m.xirr"), fmt_metric("xirr", m["xirr"]))
        else:
            metric_tile(t("m.cagr"), fmt_metric("cagr", m["cagr"]))
        metric_tile(t("m.sharpe"), fmt_metric("sharpe", m["sharpe"]))
        metric_tile(t("m.max_drawdown"), fmt_metric("max_drawdown", m["max_drawdown"]))
        metric_tile(t("wf.wfe"), "—" if res.wfe != res.wfe else f"{res.wfe:.0%}", None, t("wf.wfe_help"))
    good = res.wfe == res.wfe and res.wfe >= 0.5 and m["total_return"] >= bm["total_return"]
    notice(t("wf.verdict_good" if good else "wf.verdict_bad"), "lightbulb", "info" if good else "warning")
    with ui.card().classes("w-full p-2 gap-1"):
        plot(walkforward_chart(res.equity, res.windows, lg))
        ui.label(note).classes("sq-muted text-xs px-2")

    params, windows = res.params.copy(), res.windows.copy()
    if fmt_param:
        for c in labels:
            params[c] = params[c].map(lambda v, c=c: fmt_param(c, v))
            windows[c] = windows[c].map(lambda v, c=c: fmt_param(c, v))
    with ui.row().classes("w-full gap-4 items-start no-wrap max-md:flex-wrap"):
        with ui.card().classes("gap-1 p-3").style("flex: 2; min-width: 320px"):
            ui.label(t("wf.stability")).classes("font-semibold")
            plot(param_stability_chart(params, labels, lg))
            ui.label(t("wf.stability_note")).classes("sq-muted text-xs")
        with ui.card().classes("gap-2 p-3").style("flex: 3; min-width: 360px"):
            ui.label(t("wf.windows")).classes("font-semibold")
            tbl = windows
            for c in ("train_start", "train_end", "test_start", "test_end"):
                tbl[c] = tbl[c].dt.date
            tbl = tbl.drop(columns=["window", "train_cagr"])
            for c in ("test_return", "test_cagr", "test_max_drawdown"):
                tbl[c] = tbl[c].map(lambda v: fmt_metric("total_return", v))
            tbl["train_metric"] = tbl["train_metric"].map(lambda v: fmt_metric(metric, v))
            df_table(tbl.rename(columns={**labels, **{c: t(f"wf.col_{c}") for c in tbl.columns if c not in labels},
                                         "train_metric": t("wf.col_train_metric", m=t(f"m.{metric}"))}))
    for n in res.notes:
        ui.label(n).classes("sq-muted text-xs")


# ---------------- 策略进度（新版界面：设置 → 回测 → 验证 → 模拟盘） ----------------
def strategy_progress(steps: list[dict], on_click=None, mark: str = "prog"):
    """四格进度条：完成的打勾，工作台当前步骤或首页建议下一步使用浅红底。
    steps 由 shared.progress_steps 算好；给了 on_click(key) 时每格可点，跳到工作台对应的位置。
    每格 mark 为 {mark}:{key}；小字状态在前，悬停显示全文"""
    with ui.element("div").classes("sq-pipe sq-progress").style(f"grid-template-columns: repeat({len(steps)}, minmax(0, 1fr))") \
            .mark(mark):
        for s in steps:
            classes = [name for name, show in (("ok", s["done"]), ("next", s["next"]),
                                               ("current", s["current"]), ("sq-progress-link", on_click)) if show]
            cell = ui.element("div").classes(" ".join(classes)).mark(f"{mark}:{s['key']}")
            cell.props["title"] = s["title"]
            if s["current"]:
                cell.props["aria-current"] = "step"
            if on_click:
                cell.on("click", lambda k=s["key"]: on_click(k))
            with cell:
                ui.label(s["k"]).classes("k")
                ui.label(s["v"]).classes("v" + (f" sq-{s['tone']}" if s["tone"] else ""))
