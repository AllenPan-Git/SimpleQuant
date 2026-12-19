"""择时回测的构件：设置条 setup_bar 与回测报告 report（结果按研究报告排版：结论段落 → 指标 → 图 → 明细，右侧给出下一步），
由择时工作台（gui/pages/timing.py）拼成一页"""

import datetime as dt
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import asdict
from types import SimpleNamespace

import pandas as pd
from nicegui import run, ui

from simplequant import telemetry
from simplequant import llm, strategies
from simplequant.strategies.code_strategy import explain_error
from simplequant.data.base import freq_label
from simplequant.engine import run_backtest, COST_PRESETS
from simplequant.engine.batch import run_batch, summarize
from simplequant.engine.credibility import check_backtest, check_phase
from simplequant.engine.phase import run_timing, timing_cycle, phases
from simplequant.engine.native_plot import render as render_native, MAX_BARS as NATIVE_MAX_BARS
from simplequant.export import PLATFORMS
from gui import state, history, support, routes, cloud_ui
from gui.plan_io import import_button, export_bytes, plan_filename, plan_check_notice
from simplequant import plan as plan_mod
from gui.common import t, p, lang
from gui.missing_data import rates_bar
from gui.components import (data_selector, broker_settings, prepare_prices,
                            metric_tiles, metric_tile, dd_duration_tile, period_breakdown_section,
                            missing_factor_warnings, rates_missing, dividend_notices,
                            unadjusted_warning, fallback_warning, percentile_warnings, warm_start, credibility_box)
from gui.widgets import df_table, fmt_table, plot, notice, download_btn
from ui.charts import equity_chart, strategy_chart, batch_scatter
from ui.shared import (export_script, export_filename, platform_export, orders_table, real_orders, trades_table,
                       logs_table, pct, num, asset_names, data_source_text, sources_line,
                       spec_key, timing_verify)


def report(BT: dict, exp_menu, to_verify, on_iterate=None, on_change_asset=None):
    """回测报告：分别回测是分布与明细，否则是完整报告；还没有结果时什么都不画。
    to_verify()：右侧「下一步」的验证（择时工作台切到「验证」标签）"""
    if BT.get("batch") is not None:
        _batch_results(BT)
    elif BT.get("result") is not None:
        _results(BT, exp_menu, to_verify, on_iterate=on_iterate, on_change_asset=on_change_asset)


def setup_bar(by_id: dict, BT: dict, strategy_part, sticky: bool = False, open_: bool | None = None) -> SimpleNamespace:
    """
    回测设置条与运行（择时工作台用）：设置收起时是一行摘要（数据 · 策略 · 区间 · 资金），右边是
    开始回测、导出、导入方案；下面是提示与「正在回测」。
    strategy_part(on_change, on_broker) 画出设置区里的「策略」一块，返回 {"spec", "label", "name"}（原地更新）；
    其中可以有 "errors"（有错时不能运行、导出）和 "full_check"（运行、保存前调用，返回 False 时取消）。
    sticky：右边的按钮跟着页面滚动（设置区很长时，择时工作台用），「正在回测」放在按钮下面；open_：设置区是否展开（默认没有结果时展开）。
    返回的对象：pick / strat / make_broker / setup / setup_row / save_name / exp_menu、check()、ready()、run()、
    chip_items()（摘要条各格 [(键, 值)]）；
    调用方可以替换这些回调（默认什么都不做）：.report()（运行开始时清空报告、结束时画出新报告）、.on_ran(ok)（回测结束）、
    .on_phase()（调仓日检验完成）、.on_check()（设置改动、提示重画之后）、.on_saved(name)（保存了策略）、.on_name(text)（改了策略名称）
    """
    noop = lambda *a: None  # noqa: E731
    bar = SimpleNamespace(report=noop, on_ran=noop, on_phase=noop, on_check=noop, on_saved=noop, on_name=noop)
    lg = lang()

    # ---------------- 设置：收起时显示为一行摘要（数据 · 策略 · 区间 · 资金） ----------------
    with ui.row().classes("sq-setup-row w-full items-start gap-3 no-wrap" + (" sq-setup-sticky" if sticky else "")) \
            as setup_row:
        setup = ui.expansion(value=BT.get("result") is None if open_ is None else open_) \
            .classes("grow min-w-0 sq-setup").mark("bt_setup")
        with setup.add_slot("header"):
            chips = ui.row().classes("sq-chip-row w-full items-stretch gap-0 no-wrap" + (" sq-chip-row-wrap" if sticky else ""))
        actions = ui.column().classes("sq-setup-actions gap-2 pt-2") if sticky \
            else ui.row().classes("items-center gap-2 no-wrap pt-2")
        with actions:
            with ui.element("div").classes("sq-setup-btns") if sticky else nullcontext():
                run_btn = ui.button(t("bt.run"), icon="play_arrow", on_click=lambda: run_in_setup()) \
                    .props("unelevated no-caps").mark("run")
                with ui.button(t("exp.menu"), icon="ios_share").props("outline no-caps") as exp_btn:
                    exp_menu = ui.menu().props("auto-close")
                import_button()
            if sticky:
                running, running_text = _running_row()
    with setup:
        with ui.column().classes("w-full gap-4 pt-3"):
            pick = data_selector(by_id, "bt", lambda: check())
            mode_row = ui.row().classes("w-full items-center gap-3 px-1")
            with mode_row:
                ui.label(t("bt.mode")).classes("text-sm")
                ui.radio({"portfolio": t("bt.mode_portfolio"), "batch": t("bt.mode_batch")},
                         value=state.STATE.get("bt_mode", "portfolio"), on_change=lambda e: on_mode(e.value)) \
                    .props("inline dense").mark("bt_mode")
                ui.icon("help_outline").classes("sq-muted").tooltip(t("bt.mode_help"))
            strat = strategy_part(lambda: (save_name.set_value(strat.get("name", "")), check()),
                                  lambda b: make_broker.load(b))
            make_broker = broker_settings("bt", show_dividend=True, show_contribution=True, on_change=lambda: check())
            with ui.row().classes("w-full items-end gap-3"):
                save_name = ui.input(t("bt.save_name"), value=strat.get("name", ""))                     .props("outlined dense").classes("grow").mark("bt_save_name")
                ui.button(t("bt.save_strategy"), icon="save", on_click=lambda: save_strategy())                     .props("outline no-caps").tooltip(t("bt.save_strategy_help")).mark("bt_save")
    setup.on_value_change(lambda _: draw_chips())
    save_name.on_value_change(lambda e: bar.on_name(e.value or ""))
    warnings = ui.column().classes("w-full gap-2")
    if not sticky:
        running, running_text = _running_row()

    def batch() -> bool:
        """分别回测：选了两个及以上标的，并选择了「分别回测」"""
        return state.STATE.get("bt_mode") == "batch" and len(pick.ids) > 1

    def full_check() -> bool:
        return strat["full_check"]() if strat.get("full_check") else True

    def save_strategy():
        """策略连同当前的资金与费率一起保存；之后在回测页选它时恢复"""
        name = (save_name.value or "").strip()
        if not name or strat.get("errors") or not full_check():
            return
        strategies.save_strategy(name, strat["spec"], broker=asdict(make_broker()))
        ui.notify(t("strat.saved", name=name), type="positive")
        bar.on_saved(name)

    def on_mode(v):
        state.STATE["bt_mode"] = v
        check()

    def chip_items() -> list[tuple[str, str]]:
        """摘要条的各格 [(键, 值)]：数据 · 策略 · 区间 · 资金"""
        b = state.STATE.get("bt_broker", {})
        preset = COST_PRESETS.get(b.get("preset"), {})
        items = [
            ("data", t("bt.chip_batch", n=len(pick.ids)) if batch()
             else " · ".join(asset_names(by_id, pick.ids, lang()).values()) or "—"),
            ("strategy", strat.get("name") or strat.get("label", "")),
            ("range", f"{pick.start} ~ {pick.end}" if pick.date_range else "—"),
            ("broker", t("bt.cash_wan", v=f"{(b.get('cash') or 0) / 1e4:g}")
             + (" · " + p(preset["label"]) if preset else "") + (" · T+1" if b.get("t1", True) else "")
             + (" · " + t("bt.chip_cash_div") if b.get("dividend") == "cash" else "")
             + (" · " + t("bt.chip_contribution", v=f"{b['contribution']:,.0f}",
                          freq=t("bt.contrib_weekly") if b.get("contribution_freq") == "weekly"
                          else t("bt.contrib_monthly"))
                if b.get("contribution") else "")
             + (" · " + t("bt.chip_cash_yield", v=f"{b['cash_yield']:g}") if b.get("cash_yield") else "")),
        ]
        return items

    def draw_chips():
        chips.clear()
        with chips:
            for k, v in chip_items():
                with ui.element("div").classes("sq-chip"):
                    ui.label(t(f"bt.chip_{k}")).classes("k")
                    ui.label(v).classes("v")
            ui.space()
            ui.label(t("bt.edit_setup")).classes("sq-muted text-xs self-center pr-2 whitespace-nowrap")

    def ready() -> bool:
        if strat.get("errors"):
            return False
        need = strategies.min_assets(strat["spec"])
        if batch():
            return need <= 1 and len(pick.freqs) == 1 and pick.date_range is not None
        return bool(pick.ids) and len(pick.freqs) == 1 and pick.date_range is not None and len(pick.ids) >= need

    def check():
        warnings.clear()
        mode_row.set_visibility(len(pick.ids) > 1)
        if pick.union != batch():
            pick.union = batch()
            pick.refresh()               # 重新计算可选区间，并再次调用 check()
            return
        need = strategies.min_assets(strat["spec"])
        with warnings:
            if batch() and need > 1:
                notice(t("bt.batch_need_single", n=need), "warning", "warning")
            elif pick.ids and len(pick.ids) < need:
                notice(t("bt.need_assets", n=need), "warning", "warning")
            if rates_missing(strat["spec"]):      # 就地更新利率，完成后重新检查
                rates_bar(on_done=check)
            for w in missing_factor_warnings(by_id, pick.ids, strat["spec"]):
                notice(w, "warning", "warning")
            if w := unadjusted_warning(by_id, pick.ids):
                notice(w, "warning", "warning")
            if w := fallback_warning(by_id, pick.ids):
                notice(w, "warning", "warning")
            for w, kind in percentile_warnings(by_id, pick, strat["spec"]):
                notice(w, kind, kind)
        ok = ready()
        run_btn.set_enabled(ok and not running.visible)
        exp_btn.set_enabled(ok)
        build_export_menu()
        draw_chips()
        bar.on_check()

    def build_export_menu():
        exp_menu.clear()
        if not ready():
            return
        spec, label = strat["spec"], strat["label"]
        stem = export_filename(label)[:-3]
        with exp_menu:
            if spec.get("kind") in ("template", "rule"):
                with ui.menu_item(on_click=export_plan).mark("plan_export"):
                    with ui.row().classes("items-center gap-2 no-wrap"):
                        ui.icon("description")
                        with ui.column().classes("gap-0"):
                            ui.label(t("plan.export"))
                            ui.label(t("plan.export_help")).classes("sq-muted text-xs max-w-[320px]")
                ui.separator()
            if batch():
                ui.label(t("plan.batch_only")).classes("sq-muted text-xs px-4 py-2 max-w-[360px]")
                return
            with ui.menu_item(on_click=lambda: ui.download.content(
                    export_script(spec, label, by_id, pick.ids, pick.date_range, make_broker(), lg),
                    export_filename(label), "text/x-python")):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("code")
                    ui.label(t("exp.button"))
            ui.separator()
            ui.label(t("exp.platform_note")).classes("sq-muted text-xs px-4 py-2 max-w-[360px]")
            for key, meta in PLATFORMS.items():
                data, why = platform_export(key, spec, label, by_id, pick.ids, pick.date_range, make_broker(), lg)
                item = ui.menu_item(on_click=lambda d=data, k=key: ui.download.content(
                    d, f"{stem}_{k}.py", "text/x-python"))
                with item:
                    with ui.column().classes("gap-0"):
                        with ui.row().classes("items-center gap-2 no-wrap"):
                            ui.icon("upload_file")
                            ui.label(p(meta["label"]))
                        if why:
                            ui.label(why).classes("text-warning text-xs max-w-[320px]")
                if data is None:
                    item.disable()
                item.tooltip(why or t(f"exp.help_{key}"))

    def signature():
        return (spec_key(strat["spec"]), pick.signature(make_broker()), batch())

    def export_plan():
        name = strat.get("name") or strat["label"].split("：")[-1].split(": ")[-1]
        res = BT.get("result")
        result = res.metrics if res is not None and BT.get("sig") == signature() else None
        try:
            data = export_bytes(name, strat["spec"], [by_id[i] for i in pick.ids], pick.date_range,
                                make_broker(), "batch" if batch() else "portfolio", result)
        except plan_mod.PlanError as e:
            ui.notify(t(e.key, **e.kw), type="warning")
            return
        ui.download.content(data, plan_filename(name), "application/json")
        if result is None:
            ui.notify(t("plan.exported_no_result"), multi_line=True)

    def sources(data):
        return {n: data_source_text(by_id[i], lang()) for i, n in asset_names(by_id, data.ids, lang()).items()}

    async def do_run():
        if running.visible or not ready() or not full_check():
            return
        spec, broker = deepcopy(strat["spec"]), make_broker()
        data = pick.snapshot()
        name, label = strat.get("name", ""), strat["label"]
        saved_broker = deepcopy(state.STATE.get("bt_broker", {}))
        run_setup = {k: v for k, v in chip_items() if k != "strategy"}
        plan_ctx = state.STATE.pop("bt_plan", None)        # 刚导入的方案：回测后与其中记录的结果核对
        is_sample = bool(state.STATE.pop("bt_sample_run", False))
        sig = signature()
        warm = warm_start(data, spec)                      # 用到估值百分位：区间前的数据只预热
        request = state.STATE["bt_request"] = object()
        run_btn.disable()
        running.set_visibility(True)
        BT.clear()                       # 先清掉上一份报告，免得新结果出来前又露出来
        bar.report()
        if sig[2]:
            await do_batch(spec, broker, warm, data, name or label, sig, request)
            return
        try:
            prices, skipped, patched = await run.io_bound(prepare_prices, by_id, data, broker, spec)
            cls, params = strategies.resolve(spec)
            res = await run.io_bound(run_backtest, prices, cls, params, broker, trade_start=warm,
                                     with_panels=True)
            if not current_request(request):
                return
            tuned = state.STATE.get("tuned") or {}          # 参数优化页「用最优参数回测」带过来的
            tried = tuned["n"] if tuned.get("spec") and spec_key(tuned["spec"]) == spec_key(spec) else 0
            BT.clear()
            BT.update(result=res, title=(label, list(prices), next(iter(data.freqs))), spec=spec,
                      broker=broker, name=name, div_notes=(skipped, patched),
                      checks=check_backtest(res.metrics, res.trades, tried, res.positions, res.prices), sig=sig,
                      sources=sources(data), run_setup=run_setup, is_sample=is_sample)
            if plan_ctx:
                BT["plan_check"] = (plan_mod.compare(plan_ctx.get("result"), res.metrics), plan_ctx)
            _remember(BT, by_id, data, saved_broker)
            if not setup.is_deleted:
                support.after_run()
                if signature() == sig:
                    setup.value = False
        except Exception as e:  # noqa: BLE001
            if not current_request(request):
                return
            BT.clear()
            if not setup.is_deleted:
                ui.notify(t("bt.failed", e=explain_error(e, lang())), type="negative", multi_line=True)
        finally:
            if not setup.is_deleted:
                running.set_visibility(False)
                run_btn.set_enabled(ready())
        phased = BT.get("result") is not None and len(prices) > 1 and timing_cycle(spec) > 1
        if phased:
            BT["phase_pending"] = {"n": 0, "of": len(phases(timing_cycle(spec)))}
        if not setup.is_deleted:
            bar.report()
        bar.on_ran(BT.get("result") is not None)
        if phased:
            await phase_check(BT["result"], prices, spec, broker, warm)

    async def phase_check(res, prices, spec, broker, warm):
        """调仓日检验：报告先显示，检验在后台进行，完成后补进可信度检查（_checks 会自己刷新）"""
        prog = BT["phase_pending"]
        try:
            rows = await run.io_bound(run_timing, prices, spec, broker, warm, lambda n, of: prog.update(n=n, of=of))
            found = check_phase(res.metrics, rows)
        except Exception as e:  # noqa: BLE001
            found = [{"level": "note", "key": "cred.phase_failed", "args": {"e": explain_error(e, lang())}}]
        if BT.get("result") is res:          # 期间没有重新回测
            BT["checks"] = BT.get("checks", []) + found
            BT.pop("phase_pending", None)
            history.mark_verify("bt", spec, entry_id=BT["history_id"], phase=True)
            if not setup.is_deleted:
                bar.on_phase()

    def current_request(request):
        return state.STATE.get("bt_request") is request

    async def do_batch(spec, broker, warm, data, name, sig, request):
        done = {"n": 0, "of": len(data.ids)}
        tick = ui.timer(0.3, lambda: running_text.set_text(t("bt.batch_running", n=done["n"], of=done["of"])))
        try:
            prices, skipped, patched = await run.io_bound(prepare_prices, by_id, data, broker, spec)
            df = await run.io_bound(run_batch, prices, spec, broker, None,
                                    lambda n, of: done.update(n=n, of=of), warm)
            if not current_request(request):
                return
            BT.clear()
            BT.update(batch=df, summary=summarize(df), spec=spec, broker=broker,
                      name=name, freq=next(iter(data.freqs)), sig=sig,
                      range=(data.start, data.end), div_notes=(skipped, patched),
                      ids={n: i for i, n in asset_names(by_id, data.ids, lang()).items()}, sources=sources(data),
                      time=dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
            if not setup.is_deleted and signature() == sig:
                setup.value = False
        except Exception as e:  # noqa: BLE001
            if not current_request(request):
                return
            BT.clear()
            if not setup.is_deleted:
                ui.notify(t("bt.failed", e=explain_error(e, lang())), type="negative", multi_line=True)
        finally:
            tick.cancel()
            if not setup.is_deleted:
                running_text.set_text(t("bt.running"))
                running.set_visibility(False)
                run_btn.set_enabled(ready())
        if not setup.is_deleted:
            bar.report()
        bar.on_ran(BT.get("batch") is not None)

    async def run_in_setup():
        # 「以最优参数回测」会重画发起操作的验证结果，运行期间使用常驻设置区的界面上下文。
        with setup_row:
            await do_run()

    bar.__dict__.update(pick=pick, strat=strat, make_broker=make_broker, setup=setup, setup_row=setup_row,
                        save_name=save_name, exp_menu=exp_menu, check=check, ready=ready, run=run_in_setup,
                        chip_items=chip_items, signature=signature)
    return bar


def _running_row():
    """「正在回测」：转圈 + 一行字（分别回测时显示进度）；先隐藏"""
    with ui.row().classes("items-center gap-2") as row:
        ui.spinner(size="sm")
        text = ui.label(t("bt.running")).classes("sq-muted text-sm")
    row.set_visibility(False)
    return row, text


def _batch_results(BT: dict):
    """批量回测的报告：结论段落 → 分布指标 → 散点图 → 逐个标的的明细"""
    lg = lang()
    df, s = BT["batch"], BT["summary"]
    with ui.column().classes("sq-report w-full gap-0 pt-2"):
        ui.label(t("bt.report_eyebrow", time=BT["time"])).classes("sq-eyebrow")
        ui.label(BT["name"]).classes("sq-title mt-1")
        ui.label(f"{t('bt.batch_title', n=s['n'])} · {BT['range'][0]} ~ {BT['range'][1]} · "
                 f"{freq_label(BT['freq'], lg)}").classes("sq-muted text-sm")
        if src := sources_line(BT.get("sources"), lg):
            ui.label(src).classes("sq-muted text-xs")
        if not s.get("ok"):
            with ui.column().classes("w-full pt-4"):
                notice(t("bt.batch_all_failed"), "error", "warning")
        else:
            ui.html(t("bt.batch_lede", n=s["ok"], beat=s["beat"], share=pct(s["beat_share"], 1),
                      med=pct(s["median_return"]), bmed=pct(s["median_benchmark"]),
                      low=pct(s["worst_decile"]), high=pct(s["best_decile"]))
                    + ("" if lg == "zh" else " ")
                    + t("bt.batch_lede_dd", share=pct(s["smaller_drawdown_share"], 1), dd=pct(s["median_drawdown"]),
                        bdd=pct(s["median_benchmark_drawdown"]))).classes("sq-lede my-5")
            with ui.row().classes("w-full gap-3"):
                metric_tile(t("bt.batch_beat"), pct(s["beat_share"], 1), f"{s['beat']} / {s['ok']}",
                            help_text=t("bt.batch_beat_help"))
                metric_tile(t("bt.batch_profit"), pct(s["profit_share"], 1),
                            t("bt.batch_vs_hold", v=pct(s["bench_profit_share"], 1)))
                metric_tile(t("bt.batch_median"), pct(s["median_return"]),
                            t("bt.batch_vs_hold", v=pct(s["median_benchmark"])))
                metric_tile(t("bt.batch_excess"), pct(s["median_excess"]), help_text=t("bt.batch_excess_help"))
                metric_tile(t("bt.batch_worst"), pct(s["worst_decile"]), help_text=t("bt.batch_worst_help"))
                metric_tile(t("bt.batch_dd"), pct(s["median_drawdown"]),
                            t("bt.batch_vs_hold", v=pct(s["median_benchmark_drawdown"])))
            with ui.column().classes("w-full pt-4 gap-2"):
                if any(BT.get("div_notes", ({}, {}))):
                    dividend_notices(*BT["div_notes"])
                if s["failed"]:
                    notice(t("bt.batch_failed", n=s["failed"]), "error_outline", "warning")
                if s["no_trades"]:
                    notice(t("bt.batch_no_trades", n=s["no_trades"]), "info")
                if s["lot_too_big"]:
                    notice(t("bt.batch_lot", n=s["lot_too_big"]), "savings", "warning")
                if s["holding"]:
                    notice(t("bt.batch_holding", n=s["holding"]), "info")
                notice(t("bt.batch_note"), "lightbulb")
            with ui.column().classes("w-full gap-1 pt-6"):
                plot(batch_scatter(df, lg))
                ui.html(f"<b>{t('bt.fig1')}</b>{t('bt.batch_fig')}").classes("sq-caption")

    with ui.element("div").classes("sq-sec"):
        ui.label(t("bt.details")).classes("sq-h2")
    names = list(df.loc[df["error"].isna(), "symbol"])
    if names:
        with ui.row().classes("w-full items-center gap-3"):
            one = ui.select(names, label=t("bt.batch_open"), value=names[0]).props("outlined dense").classes("w-72")
            ui.button(t("bt.batch_open_btn"), icon="open_in_new", on_click=lambda: _open_single(BT, one.value)) \
                .props("outline no-caps").mark("batch_open")
    tbl = _batch_table(df)
    df_table(tbl, rows_per_page=20)
    download_btn(t("bt.batch_download"), lambda: tbl.to_csv(index=False).encode("utf-8-sig"), "batch.csv", "text/csv")


def _batch_table(df: pd.DataFrame) -> pd.DataFrame:
    """按超额收益从高到低排列；出错的标的排在最后，只有备注"""
    df = df.assign(_x=df["excess_return"].astype(float)).sort_values("_x", ascending=False, na_position="last")

    def p2(v):
        return "" if pd.isna(v) else f"{v * 100:.2f}%"

    def span(a, b):
        return f"{pd.Timestamp(a):%Y-%m-%d} ~ {pd.Timestamp(b):%Y-%m-%d}" if pd.notna(a) and pd.notna(b) else ""
    return pd.DataFrame({
        t("bt.batch_col_symbol"): df["symbol"],
        t("bt.batch_col_range"): [span(a, b) for a, b in zip(df["start"], df["end"])],
        t("bt.batch_col_ret"): df["total_return"].map(p2),
        t("bt.batch_col_hold"): df["benchmark_return"].map(p2),
        t("bt.batch_col_excess"): df["excess_return"].map(p2),
        t("bt.batch_col_dd"): df["max_drawdown"].map(p2),
        t("bt.batch_col_hold_dd"): df["benchmark_max_drawdown"].map(p2),
        t("bt.batch_col_trades"): df["trades"].map(lambda v: "" if pd.isna(v) else str(int(v))),
        t("bt.batch_col_win"): df["win_rate"].map(p2),
        t("bt.batch_col_holding"): df["holding"].map(lambda v: t("bt.batch_yes") if v is True else ""),
        t("bt.batch_col_note"): df["error"].fillna(""),
    })


def _open_single(BT: dict, name: str | None):
    """对其中一个标的运行完整回测（区间、策略、费率沿用当前设置）"""
    if not name or name not in BT["ids"]:
        return
    S = state.STATE
    S["bt_ids"], S["bt_mode"], S["bt_autorun"] = [BT["ids"][name]], "portfolio", True
    S.pop("bt_range", None)
    spec = {"name": BT.get("name") or "", **BT["spec"]}
    BT.clear()
    from gui.layout import navigate
    navigate(routes.timing("backtest", spec=spec), refresh_same=True)


def _remember(BT: dict, by_id: dict, pick, saved_broker: dict):
    """记入首页「最近的报告」（只存摘要和重新运行所需的设置）"""
    from gui.pages.optimize import matching_results
    res = BT["result"]
    name = BT["name"] or BT["title"][0]
    data = " · ".join(asset_names(by_id, pick.ids, lang()).values())
    freq = next(iter(pick.freqs))
    entry = history.add("bt", name, f"{data} · {freq_label(freq, lang())} · {pick.start} ~ {pick.end}", res.metrics,
                restore={"spec": {"name": name, **BT["spec"]}, "ids": list(pick.ids),
                         "range": [str(pick.start), str(pick.end)],
                         "broker": saved_broker},
                data=data, strategy=name,
                verify=timing_verify(BT["spec"], BT, matching_results(BT["spec"], BT["sig"][1])))
    BT["time"], BT["history_id"] = entry["time"], entry["id"]


def _span(index) -> str:
    days = (index[-1] - index[0]).days
    months = round(days / 30.44)
    y, m = divmod(months, 12)
    if months < 1:
        return t("bt.span_d", d=days)
    if y == 0:
        return t("bt.span_m", m=m)
    return t("bt.span_y", y=y) if m == 0 else t("bt.span_ym", y=y, m=m)


def lede(res) -> str:
    """结论段落：先讲结果，再和买入持有比较（数字全部来自本次回测）"""
    m, eq = res.metrics, res.equity
    if "invested" in m:
        return _lede_dca(m, eq)
    bench_dd = float((eq["benchmark"] / eq["benchmark"].cummax() - 1).min())
    text = t("bt.lede", span=_span(eq.index), ret=pct(m["total_return"]), cagr=pct(m["cagr"]),
             bench=pct(m["benchmark_return"]), dd=pct(m["max_drawdown"]), bdd=pct(bench_dd), n=m["trades"])
    diff = (m["total_return"] - m["benchmark_return"]) * 100
    parts = [text, t("bt.lede_beat" if diff >= 0 else "bt.lede_lag", v=f"{abs(diff):.1f}")]
    if m["max_drawdown"] > bench_dd + 0.005:
        parts.append(t("bt.lede_calmer"))
    elif m["max_drawdown"] < bench_dd - 0.005:
        parts.append(t("bt.lede_rougher"))
    return ("" if lang() == "zh" else " ").join(parts)      # 英文句子之间要空格


def _lede_dca(m: dict, eq) -> str:
    """定投：按累计投入讲收益，年化用 XIRR；基准是同样的现金流买入持有"""
    text = t("bt.lede_dca", span=_span(eq.index), n=m["contributions"], invested=f"{m['invested']:,.0f}",
             final=f"{m['final_value']:,.0f}", ret=pct(m["total_return"]), xirr=pct(m["xirr"]),
             bench=pct(m["benchmark_return"]), bxirr=pct(m["benchmark_xirr"]), dd=pct(m["max_drawdown"]))
    diff = (m["total_return"] - m["benchmark_return"]) * 100
    return ("" if lang() == "zh" else " ").join(
        [text, t("bt.lede_dca_beat" if diff >= 0 else "bt.lede_dca_lag", v=f"{abs(diff):.1f}")])


def _rule_title(text: str, top: bool = False):
    ui.label(text).classes("sq-serif text-lg pb-2 w-full" + (" pt-8" if top else "")) \
        .style("border-bottom: 1px solid var(--sq-text)")


def _checks(BT: dict):
    """可信度检查；调仓日检验在后台进行时每 0.5 秒重画一次，完成后补上结果"""
    box = ui.column().classes("w-full")

    def draw():
        if box.is_deleted:
            return
        box.clear()
        with box:
            prog = BT.get("phase_pending")
            credibility_box(BT.get("checks", []), t("cred.phase_running", **prog) if prog else None)
            if prog:
                ui.timer(0.5, draw, once=True)
    draw()


def _results(BT: dict, exp_menu, to_verify, on_iterate=None, on_change_asset=None):
    lg = lang()
    res = BT["result"]
    label, names, freq = BT["title"]
    paper_setup = BT["spec"], BT["broker"], BT["name"] or label, BT["sig"][1][0]
    symbols = list(res.prices)
    sample_box = None
    with ui.element("div").classes("sq-report w-full grid gap-12 pt-2").style("grid-template-columns: minmax(0, 1fr) 280px"):
        # ---------------- 报告正文 ----------------
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(t("bt.report_eyebrow", time=BT.get("time") or dt.datetime.now().strftime("%Y-%m-%d %H:%M"))) \
                .classes("sq-eyebrow")
            ui.label(BT.get("name") or label).classes("sq-title mt-1")
            ui.label(f"{t('bt.results')} · {', '.join(names)} · {freq_label(freq, lg)}").classes("sq-muted text-sm")
            if src := sources_line(BT.get("sources"), lg):
                ui.label(src).classes("sq-muted text-xs").mark("bt_sources")
            ui.html(lede(res)).classes("sq-lede my-5")
            metric_tiles(res.metrics)
            if BT.get("is_sample"):
                sample_box = ui.column().classes("w-full pt-4")
            if any(BT.get("div_notes", ({}, {}))):
                with ui.column().classes("w-full pt-4 gap-2"):
                    dividend_notices(*BT["div_notes"])
            if res.t0:
                with ui.column().classes("w-full pt-4"):
                    notice(t("bt.t0_assets", names=", ".join(res.t0)), "swap_horiz")
            spec = BT.get("spec") or {}
            if spec.get("template") in ("dca", "value_dca") and "invested" not in res.metrics:
                with ui.column().classes("w-full pt-4"):
                    notice(t("bt.dca_no_contribution"), "info", "warning")
            if res.lot_too_big:
                with ui.column().classes("w-full pt-4"):
                    notice(t("bt.lot_too_big", names=", ".join(res.lot_too_big)), "savings", "warning")
            if BT.get("plan_check"):
                with ui.column().classes("w-full pt-4"):
                    plan_check_notice(*BT["plan_check"], res.metrics)
            with ui.column().classes("w-full pt-6"):
                _checks(BT)
            explain_out = ui.column().classes("w-full pt-4")

            with ui.column().classes("w-full gap-1 pt-6"):
                dca = "invested" in res.equity
                plot(equity_chart(res.equity, lg, t("bt.bench_dca") if dca else None))
                ui.html(f"<b>{t('bt.fig1')}</b>{t('bt.fig1_caption_dca' if dca else 'bt.fig1_caption')}")                     .classes("sq-caption")

            with ui.expansion(t("bt.report_metrics"), icon="bar_chart").props("header-class=px-0") \
                    .classes("w-full sq-rule-bottom mt-4").mark("report_metrics"):
                metric_tiles(res.metrics, details=True)
                with ui.row().classes("w-full gap-3 pt-4 flex-wrap"):
                    dd_duration_tile(res.metrics)
                    if "dividend_cash" in res.metrics:
                        metric_tile(t("m.dividend_cash"), f"{res.metrics['dividend_cash']:,.0f}",
                                    help_text=t("bt.dividend_help"))
                        metric_tile(t("m.dividend_tax"), f"{res.metrics['dividend_tax']:,.0f}",
                                    help_text=t("sp.dividend_tax_help"))
                    if "cash_interest" in res.metrics:
                        metric_tile(t("m.cash_interest"), f"{res.metrics['cash_interest']:,.0f}",
                                    help_text=t("bt.cash_yield_help"))

            period_breakdown_section(res.equity, risk_free=getattr(BT.get("broker"), "risk_free", 0.02),
                                     benchmark_label=t("bt.bench_dca") if dca else None)

            with ui.column().classes("w-full gap-1 pt-8"):
                chart_box = ui.column().classes("w-full")

                def draw(sel):
                    chart_box.clear()
                    with chart_box:
                        plot(strategy_chart(res.prices[sel], res.orders, res.trades, res.panels.get(sel, []), sel, lg))
                if len(symbols) > 1:
                    ui.select(symbols, label=t("bt.show_trades_for"), value=symbols[0],
                              on_change=lambda e: draw(e.value)).props("outlined dense").classes("w-72") \
                        .move(target_index=0)
                draw(symbols[0])
                ui.html(f"<b>{t('bt.fig2')}</b>{t('bt.fig2_caption')} {t('bt.strategy_chart_note')}") \
                    .classes("sq-caption")

        # ---------------- 右侧：下一步 ----------------
        with ui.column().classes("gap-0 min-w-0"):
            _rule_title(t("bt.next"))
            # 编号与工作台顶部的四步进度一致（03 验证、04 模拟盘）
            _next("03", t("bt.next_verify"), t("bt.next_verify_body"), to_verify, rec=True).mark("next_opt")
            _next("04", t("bt.next_paper"), t("bt.next_paper_body"),
                  lambda: ui.navigate.to(routes.paper_from_backtest(*paper_setup))) \
                .mark("next_paper")
            _next("↗", t("bt.next_export"), t("bt.next_export_body"), exp_menu.open)
            explain_fn = _explain(BT, explain_out, on_iterate=on_iterate)
    if sample_box is not None:
        with sample_box:
            _sample_next_bar(on_change_asset, explain_fn)
    with ui.expansion(t("bt.details"), icon="receipt_long").props("header-class=px-0") \
            .classes("w-full sq-rule-bottom mt-6").mark("report_details"):
        with ui.tabs().classes("w-full").props("align=left no-caps") as tabs:
            tab_o = ui.tab("o", t("bt.tab_orders"))
            tab_t = ui.tab("t", t("bt.tab_trades"))
            tab_l = ui.tab("l", t("bt.tab_logs"))
            tab_n = ui.tab("n", t("nat.tab")).mark("native_tab")
        with ui.tab_panels(tabs, value=tab_o).classes("w-full bg-transparent"):
            with ui.tab_panel(tab_o).classes("px-0 gap-2"):
                if res.orders.empty:
                    ui.label(t("bt.no_orders")).classes("sq-muted")
                else:
                    tbl = orders_table(real_orders(res.orders, res.prices), lg)
                    df_table(fmt_table(tbl, {t("col.price"): "{:.3f}", t("col.value"): "{:,.2f}",
                                             t("col.commission"): "{:.2f}"}), rows_per_page=20)
                    download_btn(t("bt.download_orders"), lambda: tbl.to_csv(index=False).encode("utf-8-sig"),
                                 "orders.csv", "text/csv")
            with ui.tab_panel(tab_t).classes("px-0"):
                df_table(fmt_table(trades_table(res.trades, lg), {t("col.pnl"): "{:,.2f}", t("col.pnl_net"): "{:,.2f}"}),
                         rows_per_page=20)
            with ui.tab_panel(tab_l).classes("px-0"):
                df_table(logs_table(res.logs, lg), rows_per_page=50)
            with ui.tab_panel(tab_n).classes("px-0 gap-3"):
                _native(BT)


def _next(no: str, title: str, body: str, on_click, rec: bool = False):
    """右侧「下一步」的一项：编号 + 宋体标题 + 一行说明"""
    with ui.element("div").classes("sq-next" + (" sq-next-rec" if rec else "")).on("click", on_click) as el:
        ui.html(f"<i>{no}</i>")
        with ui.element("div"):
            ui.label(title).classes("sq-next-title")
            ui.label(body).classes("sq-next-body")
    return el


def _sample_next_bar(on_change_asset, explain_fn):
    """示例回测后的研报风细线轻引导（待办 63 第二部分）：引导更换标的重新回测或体验 AI 解读"""
    with ui.row().classes("w-full items-center justify-between gap-4 py-3 flex-wrap") \
            .style("border-top: 1px solid var(--sq-border); border-bottom: 1px solid var(--sq-border2)") \
            .mark("bt_sample_next"):
        with ui.column().classes("gap-0.5 min-w-0").style("flex: 1 1 280px"):
            ui.label(t("bt.sample_next_eyebrow")).classes("sq-eyebrow")
            ui.label(t("bt.sample_next_body")).classes("text-sm").style("color: var(--sq-text2)")
        with ui.row().classes("items-center gap-2 flex-wrap shrink-0"):
            if on_change_asset:
                ui.button(t("bt.sample_change_asset"), icon="tune", on_click=on_change_asset) \
                    .props("outline dense no-caps").classes("px-3").mark("sample_change_asset")
            if explain_fn:
                ui.button(t("bt.sample_ai_explain"), icon="auto_awesome", on_click=explain_fn) \
                    .props("outline dense no-caps").classes("px-3").mark("sample_ai_explain")


def _explain(BT: dict, out, on_iterate=None):
    cfg = llm.load_config() or llm.LLMConfig()
    if not (cfg and cfg.ready):
        return None

    async def explain():
        c = llm.load_config() or llm.LLMConfig()
        if not (c and c.ready):
            return
        el.classes(add="opacity-50")
        telemetry.ai("explain")
        try:
            BT["explanation"] = await run.io_bound(
                llm.explain_result, llm.get_provider(c), strategies.describe(BT["spec"], lang()),
                BT["result"].metrics, lang(), llm.trade_details(BT["result"]))
            cloud_ui.invalidate_quota()
        except Exception as e:  # noqa: BLE001
            cloud_ui.handle_ai_error(e, out)
            return
        finally:
            if not el.is_deleted:
                el.classes(remove="opacity-50")
        show()

    def show():
        if out.is_deleted:
            return
        out.clear()
        if BT.get("explanation"):
            with out, ui.column().classes("w-full gap-2 sq-note py-3"):
                ui.markdown(BT["explanation"]).classes("text-sm")
                ui.label(t("ai.explain_note")).classes("sq-muted text-xs")
                if on_iterate and (BT.get("spec") or {}).get("kind") == "rule":
                    ui.button(
                        t("ai.iterate_btn"), icon="auto_fix_high",
                        on_click=lambda: cloud_ui.iterate_dialog(
                            BT["explanation"],
                            lambda req, c: llm.translate(req, llm.get_provider(c), lang(), 1, BT["spec"]),
                            on_iterate,
                        ),
                    ).props("outline dense no-caps").classes("self-start mt-1").mark("bt_ai_iterate")

    el = _next("AI", t("ai.explain"), t("bt.next_ai_body"), explain).mark("explain")
    show()
    return explain


def _native(BT: dict):
    res = BT["result"]
    ui.label(t("nat.note")).classes("sq-muted text-sm")
    idx = next(iter(res.prices.values())).index
    daily = len(idx) < 2 or (idx[1:] - idx[:-1]).median() >= pd.Timedelta(hours=20)
    default_bars = 250 if daily else 960            # 默认最近约一年（日线）或约一周（分钟线）
    lo, hi = idx[0].date(), idx[-1].date()
    rng = BT.setdefault("native_range", (idx[max(0, len(idx) - default_bars)].date(), hi))
    with ui.row().classes("items-center gap-3"):
        start = ui.input(t("data.start"), value=str(rng[0])).props(f"outlined dense type=date min={lo} max={hi}") \
            .classes("w-44")
        end = ui.input(t("data.end"), value=str(rng[1])).props(f"outlined dense type=date min={lo} max={hi}") \
            .classes("w-44")
        ui.icon("help_outline").classes("sq-muted").tooltip(t("nat.range_help", n=NATIVE_MAX_BARS))
    img_box = ui.column().classes("w-full gap-2")

    def show():
        img_box.clear()
        png = BT.get("native_png")
        if png:
            import base64
            with img_box:
                ui.image("data:image/png;base64," + base64.b64encode(png).decode()).classes("w-full")
                download_btn(t("nat.download"), lambda: png, "backtrader_chart.png", "image/png")

    async def draw():
        try:
            a, b = dt.date.fromisoformat(start.value), dt.date.fromisoformat(end.value)
        except (TypeError, ValueError):
            return
        BT["native_range"] = (a, b)
        btn.disable()
        try:
            cls, params = strategies.resolve(BT["spec"])
            BT["native_png"] = await run.io_bound(render_native, res.warm_prices or res.prices, cls, params,
                                                  BT.get("broker"), start=a, end=b, lang=lang(),
                                                  trade_start=res.trade_start)
        except Exception as e:
            BT.pop("native_png", None)
            if not btn.is_deleted:
                ui.notify(str(e), type="negative", multi_line=True)
        finally:
            if not btn.is_deleted:
                btn.enable()
        if not btn.is_deleted:
            show()

    btn = ui.button(t("nat.draw"), icon="draw", on_click=draw).props("outline no-caps").classes("self-start") \
        .mark("native")
    show()
