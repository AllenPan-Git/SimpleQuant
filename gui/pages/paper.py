"""第 6 页：模拟盘"""

import datetime as dt

import pandas as pd
from nicegui import run, ui

from simplequant import strategies
from simplequant.allocation import KINDS
from simplequant.data import library
from simplequant.engine.results import nav_of
from simplequant.i18n import render
from simplequant.paper import list_accounts, delete_account, create_account, run_all, load_calendar
from simplequant.paper import account as account_mod
from simplequant.paper import notify, runner, schedule
from simplequant.paper.calendar import latest_expected_day
from simplequant.stocks import UNIVERSES, universe as U
from simplequant.strategies import TEMPLATES
from simplequant.strategies.code_strategy import explain_error
from gui import state, paper_job
from gui.common import t, p, lang
from gui.components import accounts_table, broker_settings, metric_tile, dividend_notices, bench_label
from gui.plan_io import restore_broker
from gui.layout import frame, page_title
from gui.widgets import df_table, fmt_table, plot, notice, download_btn, hint
from ui.charts import equity_chart
from ui.shared import pct, num, account_rows, lots as _lots

DENSE = "outlined dense options-dense"


def label(symbol: str) -> str:
    return symbol if "." not in symbol else symbol.split(".")[-1]


def page():
    PP = state.STATE.setdefault("pp", {"kind": "single", "strategy": None, "assets": [], "sel": None,
                                       "mode": "now", "past": str(dt.date.today() - dt.timedelta(days=180)),
                                       "name": "", "account": None, "task_time": "19:00"})
    opened = state.STATE.pop("pp_open", None)       # 资产配置页刚创建的组合账户，或首页账户一览点的那一行
    if opened:
        PP["account"] = opened
    if handoff := state.STATE.pop("pp_handoff", None):
        spec = handoff["spec"]
        kind = "selection" if spec.get("kind") == "selection" else "single"
        choice_key = "sel" if kind == "selection" else "strategy"
        PP.update(kind=kind, mode="now", name=handoff["name"], draft=handoff,
                  assets=list(dict.fromkeys(library.resolve(i) for i in handoff["ids"])),
                  past=str(dt.date.today() - dt.timedelta(days=180)))
        PP[choice_key] = "" if kind == "selection" else "backtest"
        for key in ("pp_single_from", "pp_selection_from", "pp_selection_cb_from"):
            PP.pop(key, None)
    with frame("/paper"):
        page_title("/paper", t("pp.intro_short"), t("pp.intro"))
        accounts = list_accounts()
        calendar = _display_calendar() if accounts else None

        def run_accounts(accounts, refresh=True):
            """在后台开始更新（见 gui/paper_job.py）：离开页面也照常做完，回到本页仍能看到进度；
            结束时 frame() 弹结果、本页的进度区重画页面。已经在更新时返回 False。
            开始时不重画：重画要读账户文件，后台正在改写时可能读到 0 字节的文件；按钮绑定了 JOB.running，自动变灰"""
            if not paper_job.JOB.start(run_all, accounts, refresh):
                ui.notify(t("pp.busy"), type="warning")
                return False
            return True

        def redraw():
            nonlocal accounts, calendar
            accounts = list_accounts()
            calendar = _display_calendar() if accounts else None
            overview.refresh()
            new_account.refresh()
            body.refresh()

        def open_account(acc_id):
            PP["account"] = acc_id
            overview.refresh()
            body.refresh()

        # ---------------- 全部账户 ----------------
        @ui.refreshable
        def overview():
            _overview(PP, accounts, calendar, run_accounts, open_account)
        overview()
        with ui.row().classes("items-center gap-2 sq-muted text-sm"):
            ui.icon("schedule", size="16px")
            task_status = ui.label(t("pp.task_checking")).mark("pp_task_status")
        paper_job.Panel(on_finish=lambda job: redraw())

        # ---------------- 新建账户 ----------------
        @ui.refreshable
        def new_account():
            exp = ui.expansion(t("pp.new"), icon="add_circle", value=not accounts or bool(PP.get("draft"))) \
                .classes("w-full q-card").mark("pp_new")
            _load_expansion(exp, lambda: _new_account_form(PP, run_accounts, redraw))
        new_account()

        # ---------------- 选中账户的详情 ----------------
        @ui.refreshable
        def body():
            acc = next((a for a in accounts if a.id == PP["account"]), None)
            if acc is not None:
                _account_view(acc, calendar, run_accounts, redraw)
        body()

        _schedule_box(PP, task_status)
        _notify_box()


def _new_account_form(PP, run_accounts, redraw):
    lg = lang()
    saved, brokers = strategies.list_strategies(), strategies.strategy_brokers()
    form = ui.column().classes("w-full gap-3")
    info = {}

    def draw():
        form.clear()
        with form:
            ui.radio({k: t(f"pp.kind_{k}") for k in ("single", "selection", "portfolio")}, value=PP["kind"],
                     on_change=lambda e: (PP.__setitem__("kind", e.value), draw())).props("inline").mark("pp_kind")
            if PP["kind"] == "portfolio":
                notice(t("pf.create_hint"), "info")
                ui.button(t("pf.go_allocation"), on_click=lambda: ui.navigate.to("/allocation")) \
                    .props("flat no-caps dense color=primary icon-right=arrow_forward").classes("self-start") \
                    .mark("pp_go_allocation")
                return
            spec, universe, assets, ok = None, "", [], True
            draft = PP.get("draft")
            if PP["kind"] == "single":
                opts = {f"saved:{n}": t("bt.opt_saved", name=n) for n, s in saved.items()
                        if strategies.runnable_on_single_assets(s)}
                opts.update({f"tpl:{k}": t("bt.opt_template", name=p(v.label)) for k, v in TEMPLATES.items()})
                if draft and strategies.runnable_on_single_assets(draft["spec"]):
                    opts = {"backtest": t("pp.from_backtest"), **opts}
                if PP["strategy"] not in opts:
                    PP["strategy"] = next(iter(opts))
                choice = PP["strategy"]
                if choice == "backtest":
                    spec = draft["spec"]
                elif choice.startswith("saved:"):
                    spec = saved[choice[6:]]
                else:
                    spec = {"kind": "template", "template": choice[4:], "params": {}}
                ui.select(opts, label=t("bt.pick_strategy"), value=choice,
                          on_change=lambda e: (PP.__setitem__("strategy", e.value), draw())) \
                    .props(DENSE).classes("w-full").mark("pp_strategy")
                metas = library.sort_by_symbol([m for m in library.list_datasets() if m.freq == "1d" and m.source in ("akshare", "baostock")])
                by_id = {m.id: m for m in metas}
                if choice == "backtest" and any(i not in by_id for i in PP["assets"]):
                    PP["assets"] = []
                    draft["reselect_assets"] = True
                if choice == "backtest" and draft.get("reselect_assets"):
                    notice(t("pp.confirm_assets"), "info", "warning")
                PP["assets"] = [i for i in PP["assets"] if i in by_id]
                ui.select({i: f"{m.name} · {m.source}" for i, m in by_id.items()}, label=t("pp.assets"),
                          value=PP["assets"], multiple=True,
                          on_change=lambda e: (PP.__setitem__("assets", list(e.value or [])), draw())) \
                    .props(DENSE + " use-chips").classes("w-full").tooltip(t("pp.assets_help")).mark("pp_assets")
                assets = [{"source": by_id[i].source, "symbol": by_id[i].symbol,
                           "asset": by_id[i].extra.get("asset", ""), "name": by_id[i].name} for i in PP["assets"]]
                assets = list({(a["source"], a["symbol"]): a for a in reversed(assets)}.values())[::-1]  # 同一标的只算一次
                if not metas:
                    notice(t("pp.no_daily_data"), "info")
                ok = bool(assets) and len(assets) >= strategies.min_assets(spec)
            else:
                sel = {n: s for n, s in saved.items() if s.get("kind") == "selection"}
                opts = {n: n for n in sel}
                if draft and draft["spec"].get("kind") == "selection":
                    opts = {"": t("pp.from_backtest"), **opts}
                if not opts:
                    notice(t("pp.no_selection"), "info")
                    ui.button(t("nav.go_selection"), on_click=lambda: ui.navigate.to("/selection")) \
                        .props("flat no-caps dense color=primary icon-right=arrow_forward").classes("self-start")
                    ok = False
                else:
                    if PP["sel"] not in opts:
                        PP["sel"] = next(iter(opts))
                    ui.select(opts, label=t("pp.selection_strategy"), value=PP["sel"],
                              on_change=lambda e: (PP.__setitem__("sel", e.value), draw())) \
                        .props(DENSE).classes("w-full").mark("pp_sel")
                    choice = PP["sel"]
                    spec = draft["spec"] if choice == "" else sel[choice]
                    universe = spec["universe"]
                    if not U.ready(universe):
                        notice(t("pp.need_universe", name=p(UNIVERSES[universe]["label"])), "warning", "warning")
                        ok = False
            from_backtest = spec is not None and choice == ("backtest" if PP["kind"] == "single" else "")
            if spec:
                ui.label(strategies.describe(spec, lg)).classes("sq-code w-full")
                if from_backtest:
                    notice(t("pp.confirm_backtest"), "info")

            with ui.row().classes("w-full items-center gap-6"):
                with ui.column().classes("gap-0"):
                    ui.label(t("pp.start_mode")).classes("text-xs sq-muted")

                    def on_mode(e):
                        PP["mode"] = e.value
                        past.set_enabled(e.value == "past")
                    ui.radio({m: t(f"pp.start_{m}") for m in ("now", "past")}, value=PP["mode"],
                             on_change=on_mode).props("inline dense").mark("pp_mode")
                past = ui.input(t("pp.start_date"), value=PP["past"],
                                on_change=lambda e: PP.__setitem__("past", e.value)) \
                    .props("outlined dense type=date").classes("w-44").tooltip(t("pp.start_date_help")).mark("pp_past")
                past.set_enabled(PP["mode"] == "past")
            single = PP["kind"] == "single"
            cb = not single and U.kind(universe) == "cb"
            bkey = "pp_" + PP["kind"] + ("_cb" if cb else "")
            preset0, cash0 = ("etf" if single else "bond" if cb else "stock"), (100_000 if single else 1_000_000)
            # 换到一个记有资金与费率的已保存策略时，先填上它的；之后手动改的保留到再换策略
            choice = PP["strategy"] if single else PP["sel"]
            chosen = (choice[6:] if choice.startswith("saved:") else None) if single else choice
            if PP.get(f"{bkey}_from") != choice:
                broker = draft["broker"] if from_backtest else brokers.get(chosen)
                if broker:
                    restore_broker(bkey, {"broker": broker},
                               {"cash": cash0, "preset": preset0, "t1": True, "slippage": 5.0, "custom": {}})
            PP[f"{bkey}_from"] = choice
            make_broker = broker_settings(bkey, default_preset=preset0, default_cash=cash0, show_t1=single,
                                          show_dividend=single,   # 选股账户的分红处理跟随选股策略
                                          show_contribution=True,
                                          contribution_help=None if single else "sp.contribution_help")
            with ui.row().classes("w-full items-end gap-3"):
                name = ui.input(t("pp.name"), value=PP["name"], placeholder=t("pp.name_ph")) \
                    .props("outlined dense").classes("grow").mark("pp_name")
                btn = ui.button(t("pp.create"), icon="add", on_click=lambda: create()).props("unelevated no-caps") \
                    .mark("pp_create")

            def can():
                btn.set_enabled(bool(ok and spec and (name.value or "").strip()))
            name.on_value_change(lambda e: (PP.__setitem__("name", e.value or ""), can()))
            can()
            info.update(spec=spec, universe=universe, assets=assets, make_broker=make_broker, btn=btn)

    def create():
        name = PP["name"].strip()
        if not name:
            return
        if paper_job.JOB.running:
            ui.notify(t("pp.busy"), type="warning")
            return
        spec, universe, assets = info["spec"], info["universe"], info["assets"]
        broker, kind, mode = info["make_broker"](), PP["kind"], PP["mode"]
        info["btn"].disable()
        try:
            if mode == "past":
                start = PP["past"]
            elif kind == "selection":
                start = U.load_benchmark(universe).index[-1].date().isoformat()
            else:
                start = dt.date.today().isoformat()   # 先占位：下载数据后改成最新数据日
            acc = create_account(name, spec, broker, start, assets=assets, universe=universe,
                                 start_on_latest=mode == "now" and kind == "single")
            PP["account"] = acc.id
            PP["name"] = ""
            PP.pop("draft", None)
            # 选股使用本地数据；「从现在开始」由运行器下载首次行情并确定起始日。
            if run_accounts([acc], refresh=kind == "single" and mode == "past"):
                return          # 更新做完后进度区重画页面（这时才显示新账户）
        except Exception as e:  # noqa: BLE001
            msg = explain_error(e, lang())
            ui.notify(msg if msg != str(e) else f"{type(e).__name__}: {e}", type="negative", multi_line=True)
            info["btn"].enable()
            return
        redraw()

    draw()


def _display_calendar():
    try:
        return load_calendar(refresh_if_stale=False)
    except (OSError, ValueError):
        return None


def _load_expansion(exp, draw):
    loaded = False

    def ensure(opened):
        nonlocal loaded
        if opened and not loaded and not exp.is_deleted:
            with exp:
                draw()
            loaded = True

    exp.on_value_change(lambda e: ensure(e.value))
    ensure(exp.value)


def _load_tabs(panels, builders):
    def ensure(e):
        if e.value in builders and not panels.is_deleted:
            panel, draw = builders[e.value]
            with panel:
                draw()
            del builders[e.value]

    panels.on_value_change(ensure)


def _overview(PP, accounts, calendar, run_accounts, open_account):
    """页面顶部：全部账户一览（点一行在下面显示该账户）和「更新全部账户」；没有账户时不显示"""
    if not accounts:
        PP["account"] = None
        return
    rows = account_rows(accounts, calendar)
    if PP["account"] not in {r["id"] for r in rows}:
        PP["account"] = rows[0]["id"]      # 首次打开或刚删掉选中的账户：选最需要处理的那个

    def run_every():
        run_accounts(list_accounts())

    with ui.element("div").classes("sq-sec").style("align-items: center"):
        ui.label(t("pp.accounts_head")).classes("sq-h2")
        paper_job.while_idle(ui.button(t("pp.run_all"), icon="sync", on_click=run_every).props("outline no-caps") \
            .mark("pp_run_all"))
    accounts_table(accounts, open_account, rows=rows, selected=PP["account"])


def _account_view(acc, calendar, run_accounts, redraw):
    lg = lang()
    st = acc.state()
    expected = latest_expected_day(calendar) if calendar is not None else None
    stale = expected is not None and (not acc.data_through or pd.Timestamp(acc.data_through) < expected)
    paused = acc.status != "active"

    def run_this():
        run_accounts([acc])

    def toggle_pause():
        acc.status = "active" if acc.status != "active" else "paused"
        acc.save()
        redraw()

    async def ask_delete():
        with ui.dialog() as dlg, ui.card():
            ui.label(t("pp.delete_confirm", name=acc.name))
            with ui.row().classes("w-full justify-end"):
                ui.button(t("gui.cancel"), on_click=lambda: dlg.submit(False)).props("flat no-caps")
                ui.button(t("pp.delete_yes"), on_click=lambda: dlg.submit(True)) \
                    .props("unelevated no-caps color=negative").mark("pp_delete_yes")
        ok = await dlg
        if not dlg.is_deleted:      # 更新恰好做完、页面重画时对话框已随之删掉
            dlg.delete()
        if ok:
            delete_account(acc)
            redraw()

    # 标题行：账户名 + 类型，右侧只放「更新并运行」；暂停 / 恢复、删除收进「⋯」菜单
    with ui.element("div").classes("sq-sec flex-wrap gap-x-4 gap-y-2").style("align-items: center"):
        with ui.row().classes("items-baseline gap-x-3 gap-y-0 min-w-0"):
            ui.label(acc.name).classes("sq-h2").mark("pp_detail_name")
            ui.label(t(f"pp.kind_{acc.kind}") + (" · " + t("pp.paused") if paused else "")) \
                .classes("sq-muted text-sm")
        with ui.row().classes("items-center gap-2 no-wrap"):
            button_text = t("pp.retry_init") if acc.start_on_latest else t("pp.run_this")
            b1 = ui.button(button_text, icon="refresh", on_click=run_this).props("unelevated no-caps") \
                .mark("pp_run_this")
            if paused:
                b1.disable()                             # 暂停的账户运行时会被跳过
            else:
                paper_job.while_idle(b1)
            with ui.button(icon="more_horiz").props("outline").tooltip(t("pp.more")).mark("pp_more"):
                with ui.menu():
                    ui.menu_item(t("pp.resume") if paused else t("pp.pause"), on_click=toggle_pause) \
                        .mark("pp_pause")
                    ui.separator()
                    ui.menu_item(t("pp.delete"), on_click=ask_delete).classes("text-negative").mark("pp_delete")
    if paused:
        notice(t("pp.paused_note"), "pause_circle", "info").mark("pp_paused_note")

    err = acc.error()
    if acc.start_on_latest and err:
        notice(t("pp.init_failed", message=err.get("message", "").replace("`", "'")),
               "error", "error").mark("pp_failed")
    elif err:
        notice(t("pp.failed", time=err.get("time", ""), message=err.get("message", "").replace("`", "'")),
               "error", "error").mark("pp_failed")
    if stale:
        notice(t("pp.stale", through=acc.data_through or "—", expected=expected.date()), "update", "warning")
    if st.get("divergence"):
        notice(t("pp.divergence"), "rule", "warning")
    if not st:
        notice(t("pp.init_pending") if acc.start_on_latest else t("pp.not_run"), "info")
        return

    # ---------------- 概况 ----------------
    nav = acc.nav()
    cash0 = acc.broker["cash"]
    value = st["value"]
    m = st.get("metrics") or {}
    dca = "invested" in nav
    day_pnl = float(nav["value"].iloc[-1] - nav["value"].iloc[-2]) if len(nav) > 1 else 0.0
    if dca and len(nav) > 1:                          # 当天到账的追加资金不算盈亏
        day_pnl -= float(nav["invested"].iloc[-1] - nav["invested"].iloc[-2])
    with ui.grid().classes("w-full gap-3 grid-cols-2 md:grid-cols-6"):
        metric_tile(t("pp.value"), num(value, 0))
        if dca:                                       # 定投：相对累计投入
            metric_tile(t("pp.total_return"), pct(value / float(nav["invested"].iloc[-1]) - 1),
                        help_text=t("help.dca_return"))
        else:
            metric_tile(t("pp.total_return"), pct(value / cash0 - 1))
        metric_tile(t("pp.day_pnl"), num(day_pnl, 0))
        metric_tile(t("pp.n_positions"), str(len(st["positions"])))
        metric_tile(t("pp.data_through"), st["as_of"])
        metric_tile(t("pp.execute_on"), st["execute_on"], help_text=t("pp.execute_on_help"))
    cash_div = acc.broker.get("dividend") == "cash" or acc.spec.get("dividend") == "cash"
    b = acc.broker
    contrib = t("bt.chip_contribution", v=f"{b['contribution']:,.0f}",
                freq=t("bt.contrib_weekly") if b.get("contribution_freq") == "weekly" else t("bt.contrib_monthly"))         if b.get("contribution") else ""
    ui.label(t("pp.meta", start=acc.start, created=acc.created, last_run=acc.last_run or "—")
             + (" · " + t("bt.chip_cash_div") if cash_div else "")
             + (" · " + contrib if contrib else "")
             + (" · " + t("bt.chip_cash_yield", v=f"{b['cash_yield'] * 100:g}") if b.get("cash_yield") else "")
             + ("" if st.get("started") else " · " + t("pp.not_started"))).classes("sq-muted text-xs")
    if contrib and _contribution_due(st, b.get("contribution_freq")):
        notice(t("pp.contribution_due", date=st["execute_on"], v=f"{b['contribution']:,.0f}"),
               "savings", "info").mark("pp_contribution_due")
    if "dividend_cash" in m:
        ui.label(t("pp.dividends", cash=num(m["dividend_cash"], 0), tax=num(m["dividend_tax"], 0)))             .classes("sq-muted text-xs").mark("pp_dividends")
    notes = runner.dividend_notes(acc)
    if notes:
        dividend_notices(notes.get("skipped", {}), notes.get("patched", {}))
    if acc.kind == "portfolio":
        _portfolio_tabs(acc, st, nav, lg)
        return

    with ui.tabs().classes("w-full").props("align=left no-caps") as tabs:
        tab_sig = ui.tab("sig", t("pp.tab_signals"), icon="notifications_active")
        tab_pos = ui.tab("pos", t("pp.tab_positions"), icon="account_balance_wallet")
        tab_nav = ui.tab("nav", t("pp.tab_nav"), icon="show_chart")
        tab_fill = ui.tab("fill", t("pp.tab_fills"), icon="receipt_long")
    with ui.tab_panels(tabs, value=tab_sig).classes("w-full bg-transparent") as panels:
        with ui.tab_panel(tab_sig).classes("px-0 gap-2"):
            sig = st["signals"]
            _signal_header(st)
            if not sig:
                ui.label(t("pp.no_signals")).classes("sq-muted")
            else:
                df = pd.DataFrame([{
                    t("pp.col_code"): label(s["symbol"]), t("pp.col_name"): s["name"],
                    t("col.side"): t(f"side.{s['side']}"), t("pp.col_shares"): int(round(s["size"])),
                    t("pp.col_ref_price"): s["ref_price"], t("pp.col_est_value"): s["est_value"],
                    t("pp.col_reason"): render(*s["reason"], lang=lg) if s.get("reason") else ""} for s in sig])
                df_table(fmt_table(df, {t("pp.col_ref_price"): "{:.3f}", t("pp.col_est_value"): "{:,.0f}"}))
                download_btn(t("pp.download_signals"), lambda: df.to_csv(index=False).encode("utf-8-sig"),
                             f"signals_{acc.name}_{st['execute_on']}.csv", "text/csv")
            hint(t("pp.signals_note_short"), t("pp.signals_note"), classes="sq-muted text-xs")
        panel_pos = ui.tab_panel(tab_pos).classes("px-0 gap-2")

        def draw_pos():
            pos = st["positions"]
            if not pos:
                ui.label(t("pp.no_positions")).classes("sq-muted")
            else:
                dfp = pd.DataFrame([{
                    t("pp.col_code"): label(x["symbol"]), t("pp.col_name"): x["name"],
                    t("pp.col_shares"): int(round(x["size"])), t("pp.col_cost"): x["cost"],
                    t("pp.col_price"): x["price"], t("pp.col_value"): x["value"],
                    t("pp.col_pnl"): x["price"] / x["cost"] - 1 if x["cost"] else None,
                    t("pp.col_weight"): x["weight"]} for x in sorted(pos, key=lambda x: -x["value"])])
                df_table(fmt_table(dfp, {t("pp.col_cost"): "{:.3f}", t("pp.col_price"): "{:.3f}",
                                         t("pp.col_value"): "{:,.0f}", t("pp.col_pnl"): "{:.2%}",
                                         t("pp.col_weight"): "{:.1%}"}))
                download_btn(t("pp.download_positions"), lambda: dfp.to_csv(index=False).encode("utf-8-sig"),
                             f"positions_{acc.name}_{st['as_of']}.csv", "text/csv")
            ui.label(t("pp.cash", cash=num(st["cash"], 0))).classes("sq-muted text-xs")

        panel_nav = ui.tab_panel(tab_nav).classes("px-0")

        def draw_nav():
            if len(nav) >= 2:
                eq = nav.copy()
                unit = nav_of(eq)                     # 定投：回撤按扣除追加资金后的净值
                eq["drawdown"] = unit / unit.cummax() - 1
                bench = None
                if acc.kind == "selection":
                    bench = bench_label(acc.universe, U.total_return(acc.universe, eq.index[1:]) is not None)
                with ui.card().classes("w-full p-2"):
                    plot(equity_chart(eq, lg, bench))
            else:
                ui.label(t("pp.nav_soon")).classes("sq-muted")

        panel_fill = ui.tab_panel(tab_fill).classes("px-0")

        def draw_fill():
            fills = acc.fills()
            if fills.empty:
                ui.label(t("pp.no_fills")).classes("sq-muted")
            else:
                f = fills.sort_values("time", ascending=False).copy()
                f["side"] = f["side"].map(lambda s: t(f"side.{s}"))
                f["symbol"] = f["symbol"].map(label)
                f = f.rename(columns={c: t(f"col.{c}") for c in f.columns})
                df_table(fmt_table(f, {t("col.price"): "{:.3f}", t("col.value"): "{:,.0f}",
                                       t("col.commission"): "{:.2f}"}), rows_per_page=30)

    _load_tabs(panels, {"pos": (panel_pos, draw_pos),
                        "nav": (panel_nav, draw_nav),
                        "fill": (panel_fill, draw_fill)})


def _contribution_due(st: dict, freq: str | None) -> bool:
    """下一个交易日是不是新一期的第一个交易日（追加资金在那天开盘前到账）"""
    if not st.get("started"):
        return False
    code = "W" if freq == "weekly" else "M"
    return pd.Timestamp(st["execute_on"]).to_period(code) != pd.Timestamp(st["as_of"]).to_period(code)


def _portfolio_tabs(acc, st, nav, lg):
    """组合账户：信号（含再平衡）、各成分与对应持仓、资产曲线、再平衡记录"""
    sleeves = {s["id"]: s for s in acc.spec["sleeves"]}
    sname = {sid: p(s["name"]) for sid, s in sleeves.items()}
    reb = t(f"al.reb_{acc.spec['rebalance']}")
    if st.get("next_rebalance"):
        ui.label(t("pf.next_rebalance", reb=reb, date=st["next_rebalance"])).classes("sq-muted text-xs")
    else:
        ui.label(t("pf.reb_rule", reb=reb)).classes("sq-muted text-xs")
    if st.get("rebalance_due"):
        notice(t("pf.rebalance_due", as_of=st["as_of"], date=st["execute_on"]), "balance", "info").mark("pf_due")

    with ui.tabs().classes("w-full").props("align=left no-caps") as tabs:
        tab_sig = ui.tab("sig", t("pp.tab_signals"), icon="notifications_active")
        tab_pos = ui.tab("pos", t("pp.tab_positions"), icon="account_balance_wallet")
        tab_nav = ui.tab("nav", t("pp.tab_nav"), icon="show_chart")
        tab_reb = ui.tab("reb", t("pf.tab_rebalances"), icon="receipt_long")
    with ui.tab_panels(tabs, value=tab_sig).classes("w-full bg-transparent") as panels:
        with ui.tab_panel(tab_sig).classes("px-0 gap-2"):
            # 折算后不足一手的调整无法下单，不列出
            sig = [s for s in st["signals"] if _lots(s["size"], s.get("lot", 100))]
            small = len(st["signals"]) - len(sig)
            _signal_header(st)
            if not sig:
                ui.label(t("pp.no_signals")).classes("sq-muted")
            else:
                df = pd.DataFrame([{
                    t("pf.col_sleeve"): sname.get(s["sleeve"], s["sleeve"]),
                    t("pp.col_code"): label(s["symbol"]), t("pp.col_name"): p(s["name"]),
                    t("col.side"): t(f"side.{s['side']}"), t("pp.col_shares"): _lots(s["size"], s.get("lot", 100)),
                    t("pp.col_ref_price"): s["ref_price"],
                    t("pp.col_est_value"): _lots(s["size"], s.get("lot", 100)) * s["ref_price"],
                    t("pp.col_reason"): render(*s["reason"], lang=lg) if s.get("reason") else ""} for s in sig])
                df_table(fmt_table(df, {t("pp.col_ref_price"): "{:.3f}", t("pp.col_est_value"): "{:,.0f}"}))
                download_btn(t("pp.download_signals"), lambda: df.to_csv(index=False).encode("utf-8-sig"),
                             f"signals_{acc.name}_{st['execute_on']}.csv", "text/csv")
            if small:
                ui.label(t("pf.small_skipped", n=small)).classes("sq-muted text-xs").mark("pf_small")
            hint(t("pf.signals_note_short"), t("pf.signals_note"), classes="sq-muted text-xs")
        panel_pos = ui.tab_panel(tab_pos).classes("px-0 gap-2")

        def draw_pos():
            ui.label(t("pf.sleeves_title")).classes("font-semibold")
            dfs = pd.DataFrame([{
                t("pf.col_sleeve"): p(x["name"]), t("pf.col_kind"): p(KINDS[x["kind"]]),
                t("pf.col_target"): x["target"], t("pf.col_actual"): x["weight"], t("pp.col_value"): x["value"]}
                for x in st.get("sleeves", [])])
            df_table(fmt_table(dfs, {t("pf.col_target"): "{:.1%}", t("pf.col_actual"): "{:.1%}",
                                     t("pp.col_value"): "{:,.0f}"})).mark("pf_sleeves")
            ui.label(t("pf.holdings_title")).classes("font-semibold pt-2")
            pos = st["positions"]
            if not pos:
                ui.label(t("pp.no_positions")).classes("sq-muted")
            else:
                dfp = pd.DataFrame([{
                    t("pf.col_sleeve"): sname.get(x["sleeve"], x["sleeve"]),
                    t("pp.col_code"): label(x["symbol"]), t("pp.col_name"): p(x["name"]),
                    t("pp.col_shares"): _lots(x["size"], x.get("lot", 100)), t("pp.col_price"): x["price"],
                    t("pp.col_value"): x["value"], t("pp.col_weight"): x["weight"]}
                    for x in sorted(pos, key=lambda x: -x["value"])])
                df_table(fmt_table(dfp, {t("pp.col_price"): "{:.3f}", t("pp.col_value"): "{:,.0f}",
                                         t("pp.col_weight"): "{:.1%}"}))
                download_btn(t("pp.download_positions"), lambda: dfp.to_csv(index=False).encode("utf-8-sig"),
                             f"positions_{acc.name}_{st['as_of']}.csv", "text/csv")
            ui.label(t("pp.cash", cash=num(st["cash"], 0))).classes("sq-muted text-xs")

        panel_nav = ui.tab_panel(tab_nav).classes("px-0")

        def draw_nav():
            if len(nav) >= 2:
                eq = nav.copy()
                eq["drawdown"] = eq["value"] / eq["value"].cummax() - 1
                with ui.card().classes("w-full p-2"):
                    plot(equity_chart(eq, lg, t("pf.bench_label"), t("al.chart_portfolio")))
            else:
                ui.label(t("pp.nav_soon")).classes("sq-muted")

        panel_reb = ui.tab_panel(tab_reb).classes("px-0")

        def draw_reb():
            led = acc.rebalances()
            if led.empty:
                ui.label(t("pf.no_rebalances")).classes("sq-muted")
            else:
                f = led.sort_values("time", ascending=False, kind="stable")
                f = pd.DataFrame({t("col.time"): pd.to_datetime(f["time"]).dt.strftime("%Y-%m-%d"),
                                  t("pf.col_sleeve"): f["sleeve"].map(lambda s: sname.get(s, s)),
                                  t("pf.col_amount"): f["amount"], t("pf.col_cost"): f["cost"]})
                df_table(fmt_table(f, {t("pf.col_amount"): "{:+,.0f}", t("pf.col_cost"): "{:,.2f}"}),
                         rows_per_page=30)

    _load_tabs(panels, {"pos": (panel_pos, draw_pos),
                        "nav": (panel_nav, draw_nav),
                        "reb": (panel_reb, draw_reb)})


def _signal_header(st):
    ui.label(t("pp.signals_title", date=st["execute_on"])).classes("font-semibold")
    ui.label(t("pp.signals_data_through", date=st["as_of"])).classes("sq-muted text-xs")


def _schedule_box(PP, task_status):
    exp = ui.expansion(t("pp.schedule"), icon="schedule") \
        .classes("w-full q-card").mark("pp_schedule")
    exists = None
    loaded = False

    def show_status(value: bool):
        nonlocal exists
        exists = value
        task_status.text = t("pp.task_on" if value else "pp.task_off")
        if loaded:
            box.refresh()

    async def check_status():
        value = await run.io_bound(schedule.task_exists)
        if not task_status.is_deleted:
            show_status(value)

    @ui.refreshable
    def box():
        if exists is None:
            return
        with ui.row().classes("items-center gap-3"):
            at = ui.input(t("pp.task_time"), value=PP["task_time"],
                          on_change=lambda e: PP.__setitem__("task_time", e.value)) \
                .props("outlined dense type=time").classes("w-36")

            def create():
                ok, msg = schedule.create_task(at.value or "19:00")
                ui.notify(msg or t("pp.task_saved"), type="positive" if ok else "negative", multi_line=True)
                show_status(schedule.task_exists())

            def delete():
                ok, msg = schedule.delete_task()
                ui.notify(msg or t("pp.task_removed"), type="positive" if ok else "negative", multi_line=True)
                show_status(schedule.task_exists())
            ui.button(t("pp.task_create") if not exists else t("pp.task_update"), icon="alarm_add",
                      on_click=create).props("outline no-caps").mark("pp_task_create")
            if exists:
                ui.button(t("pp.task_delete"), icon="alarm_off", on_click=delete).props("outline no-caps") \
                    .mark("pp_task_delete")
        ui.label(schedule.task_command()).classes("sq-code w-full")
        log = account_mod.PAPER_ROOT / "daily.log"
        if log.exists():
            ui.label(t("pp.log")).classes("font-medium text-sm")
            ui.label("\n".join(log.read_text(encoding="utf-8").splitlines()[-20:])).classes("sq-code w-full")

    def draw():
        nonlocal loaded
        exp.props(f'caption="{t(f"pp.sched.{schedule.backend()}")}"')
        hint(t("pp.schedule_note_short"), t("pp.schedule_note"), classes="sq-muted text-sm")
        box()
        loaded = True

    _load_expansion(exp, draw)
    ui.timer(0, check_status, once=True)


def _notify_box():
    exp = ui.expansion(t("pp.notify_title"), icon="notifications") \
        .props(f'caption="{t("pp.notify_caption")}"') \
        .classes("w-full q-card").mark("pp_notify")

    def draw():
        cfg = notify.load_config()
        ui.label(t("pp.notify_intro")).classes("sq-muted text-sm mb-3")
        state_box = {"editing": not bool(cfg.email_token.strip()), "email": cfg.email_address, "code": ""}

        # 邮件通知（主推）
        @ui.refreshable
        def email_section():
            bound = bool(cfg.email_token.strip())
            with ui.column().classes("w-full gap-2 py-3").style(
                    "border-top: 1px solid var(--sq-border); border-bottom: 1px solid var(--sq-border2)"):
                with ui.row().classes("items-center justify-between w-full flex-wrap gap-2"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(t("pp.notify_email_title")).classes("font-medium text-sm")
                        status_txt = (t("pp.notify_email_bound", addr=notify.mask_email(cfg.email_address))
                                      if bound else t("pp.notify_email_unbound"))
                        ui.label(status_txt) \
                            .classes("text-xs px-2 py-0.5 rounded") \
                            .style("background: var(--sq-bg2); color: var(--sq-red)" if bound else
                                   "background: var(--sq-bg2); color: var(--sq-muted)") \
                            .mark("pp_email_status")
                    if bound:
                        with ui.row().classes("items-center gap-2"):
                            def start_change():
                                state_box["editing"] = not state_box["editing"]
                                email_section.refresh()

                            async def do_unbind():
                                old = cfg.email_token
                                ok, msg = await run.io_bound(notify.mail_unbind, old)
                                if not ok:
                                    ui.notify(t("pp.notify_email_unbind_failed", msg=msg), type="negative")
                                    return
                                cfg.email_token = ""
                                cfg.email_address = ""
                                cfg.email_enabled = False
                                notify.save_config(cfg)
                                state_box["editing"] = True
                                state_box["email"] = ""
                                state_box["code"] = ""
                                email_section.refresh()
                                ui.notify(t("pp.notify_email_unbound_ok"), type="info")

                            ui.button(t("pp.notify_email_change"), icon="edit", on_click=start_change) \
                                .props("outline no-caps").classes("px-3").mark("pp_email_change")
                            ui.button(t("pp.notify_email_unbind"), icon="link_off", on_click=do_unbind) \
                                .props("flat no-caps").classes("px-3").style("color: var(--sq-muted)").mark("pp_email_unbind")

                if bound:
                    ui.switch(t("pp.notify_email_enable"), value=cfg.email_enabled,
                              on_change=lambda e: setattr(cfg, "email_enabled", bool(e.value))) \
                        .props("dense").mark("pp_email_enable")

                if state_box["editing"]:
                    with ui.column().classes("w-full gap-2.5 mt-1"):
                        with ui.row().classes("items-center gap-3 flex-wrap w-full"):
                            email_in = ui.input(t("pp.notify_email_input"), value=state_box["email"],
                                                placeholder="name@qq.com",
                                                on_change=lambda e: state_box.__setitem__("email", (e.value or "").strip())) \
                                .props("outlined dense").classes("w-64").mark("pp_email_input")

                            async def do_send_code():
                                ok, msg = await run.io_bound(notify.mail_request_code, email_in.value or "")
                                if not email_in.is_deleted:
                                    ui.notify(t("pp.notify_email_code_sent") if ok else msg,
                                              type="positive" if ok else "negative")

                            ui.button(t("pp.notify_email_send_code"), icon="mail", on_click=do_send_code) \
                                .props("outline no-caps").classes("px-4").mark("pp_email_send_code")

                        with ui.row().classes("items-center gap-3 flex-wrap w-full"):
                            code_in = ui.input(t("pp.notify_email_code"), value=state_box["code"], placeholder="123456",
                                               on_change=lambda e: state_box.__setitem__("code", (e.value or "").strip())) \
                                .props("outlined dense").classes("w-40").mark("pp_email_code")

                            async def do_verify():
                                old_tok = cfg.email_token
                                ok, res = await run.io_bound(notify.mail_verify, email_in.value or "", code_in.value or "")
                                if email_in.is_deleted:
                                    return
                                if ok and isinstance(res, dict) and res.get("token"):
                                    cfg.email_token = res["token"]
                                    cfg.email_address = res.get("email") or (email_in.value or "").strip()
                                    cfg.email_enabled = True
                                    notify.save_config(cfg)
                                    state_box["editing"] = False
                                    state_box["code"] = ""
                                    email_section.refresh()
                                    ui.notify(t("pp.notify_email_bound_ok"), type="positive")
                                    if old_tok and old_tok != cfg.email_token:
                                        await run.io_bound(notify.mail_unbind, old_tok)
                                else:
                                    ui.notify(str(res), type="negative")

                            ui.button(t("pp.notify_email_verify"), icon="check", on_click=do_verify) \
                                .props("unelevated no-caps").classes("px-4").mark("pp_email_verify")

        email_section()

        # 系统桌面通知与推送时机
        with ui.column().classes("w-full gap-2 py-3"):
            ui.switch(t("pp.notify_desktop"), value=cfg.desktop,
                      on_change=lambda e: setattr(cfg, "desktop", bool(e.value))) \
                .props("dense").mark("pp_notify_desktop")
            ui.label(t("pp.notify_mode")).classes("text-xs sq-muted mt-1")
            ui.radio({"signals": t("pp.notify_mode_signals"), "always": t("pp.notify_mode_always")},
                     value=cfg.mode, on_change=lambda e: setattr(cfg, "mode", e.value)) \
                .props("dense").mark("pp_notify_mode")

        # 其他推送方式（默认折叠）
        with ui.expansion(t("pp.notify_webhook_more"), icon="webhook", value=cfg.webhook_enabled) \
                .classes("w-full mb-3").style("border: 1px solid var(--sq-border2)").mark("pp_notify_webhook_exp"):
            with ui.column().classes("w-full gap-2 p-2"):
                ui.switch(t("pp.notify_webhook_enable"), value=cfg.webhook_enabled,
                          on_change=lambda e: setattr(cfg, "webhook_enabled", bool(e.value))) \
                    .props("dense").mark("pp_webhook_enable")
                kind_opts = {k: t(f"pp.notify_kind_{k}") for k in
                             ("auto", "pushplus", "serverchan", "wecom", "feishu", "dingtalk", "bark", "generic")}
                ui.select(kind_opts, value=cfg.webhook_kind, label=t("pp.notify_webhook_kind"),
                          on_change=lambda e: setattr(cfg, "webhook_kind", e.value)) \
                    .props(DENSE).classes("w-64").mark("pp_webhook_kind")
                ui.input(t("pp.notify_webhook_url"), value=cfg.webhook_url,
                         password=True, password_toggle_button=True,
                         on_change=lambda e: setattr(cfg, "webhook_url", (e.value or "").strip())) \
                    .props("outlined dense").classes("w-full").mark("pp_webhook_url")
                ui.input(t("pp.notify_webhook_secret"), value=cfg.webhook_secret,
                         password=True, password_toggle_button=True,
                         on_change=lambda e: setattr(cfg, "webhook_secret", (e.value or "").strip())) \
                    .props("outlined dense").classes("w-full").mark("pp_webhook_secret")

        # 保存与测试按钮
        with ui.row().classes("items-center gap-3 pt-2"):
            def do_save():
                notify.save_config(cfg)
                ui.notify(t("pp.notify_saved"), type="positive")

            async def do_test():
                notify.save_config(cfg)
                if not cfg.any_enabled:
                    ui.notify(t("pp.notify_none_enabled"), type="warning")
                    return
                res = await run.io_bound(notify.send_test, cfg)
                ok_ch = [t(f"pp.notify_ch_{ch}") for ch, ok, _ in res if ok]
                bad_ch = [f"{t(f'pp.notify_ch_{ch}')}（{msg}）" for ch, ok, msg in res if not ok]
                if bad_ch:
                    ui.notify(t("pp.notify_test_partial", detail="；".join(bad_ch)), type="warning", multi_line=True)
                elif ok_ch:
                    ui.notify(t("pp.notify_test_ok", channels="、".join(ok_ch)), type="positive")

            ui.button(t("pp.notify_save"), icon="save", on_click=do_save) \
                .props("unelevated no-caps").classes("px-4").mark("pp_notify_save")
            ui.button(t("pp.notify_test"), icon="send", on_click=do_test) \
                .props("outline no-caps").classes("px-4").mark("pp_notify_test")

    _load_expansion(exp, draw)
