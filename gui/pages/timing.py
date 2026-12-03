"""择时工作台（界面重构计划 4.2）：策略编辑与回测合在一页

顶部是这个策略的四步进度；设置区（数据、策略编辑器、资金与费率、名称与保存）收起时是一行摘要，右边的按钮跟着页面滚动；
下面是「回测报告 / 验证」两个标签。设置区和报告各自重画：点「开始回测」只重画报告，编辑到一半的内容不受影响（编辑器的内容在
state.strategy() 里，数据、资金等在 state.STATE 的 bt_* 里）。运行不自动保存。
"""

from types import SimpleNamespace

from nicegui import background_tasks, run, ui

from simplequant import llm, strategies, telemetry
from simplequant.data import library
from gui import state, run_log, cloud_ui
from gui.common import t, lang
from gui.components import strategy_progress, credibility_box
from gui.missing_data import market_bar
from gui.layout import frame, page_title, navigate
from gui.plan_io import import_button
from gui.pages.strategy import Ctx, strategy_editor, editor_spec, code_ok, saved_strategies, load_spec
from gui.pages.backtest import setup_bar, report
from gui.pages.optimize import optimize_panel, matching_results
from gui.widgets import notice
from ui.shared import progress_steps, saved_name, paper_count, spec_key, timing_verify


def page():
    S = state.strategy()
    with frame("/timing"):
        page_title("/timing", t("timing.subtitle"))
        _take_handoff(S)
        by_id = _data_or_download()
        if by_id is None:            # 没有数据也能先写策略、保存
            import_button().classes("mt-2")
            _editor_only(S)
            return
        _workbench(S, by_id)


def _data_or_download() -> dict | None:
    """本地数据库里的全部数据 {id: 元数据}；一条都没有时就地提供示例数据下载（gui/missing_data.py），下载完重新打开本页"""
    metas = library.sort_by_symbol(library.list_datasets())
    if metas:
        return {m.id: m for m in metas}
    market_bar(on_done=lambda: navigate("/timing", refresh_same=True))
    return None


def _take_handoff(S):
    """其他页面带过来的策略（state.STATE["timing_spec"]，见 gui/routes.py）：放进编辑器"""
    spec = state.STATE.pop("timing_spec", None)
    if spec:
        load_spec(S, {k: v for k, v in spec.items() if k != "name"}, spec.get("name", ""))


def _workbench(S, by_id: dict):
    BT = state.STATE.setdefault("bt", {})
    ctx = Ctx()
    accounts = _accounts()
    seen = {"ai": S.get("ai_result"), "spec": None, "stale": False, "match": None}

    progress_box = ui.column().classes("w-full gap-0")

    def part(on_change, on_broker):
        return _strategy_part(S, ctx, on_change, on_broker)
    cur = "verify" if state.STATE.get("timing_tab") == "verify" else "report"
    open_setup = state.STATE.pop("timing_open", None)
    if cur == "verify":
        open_setup = False
    bar = setup_bar(by_id, BT, part, sticky=True, open_=open_setup)

    # ---------------- 标签：回测报告 / 验证 ----------------
    def on_tab(e):
        state.STATE["timing_tab"] = e.value
        progress.refresh()
        if e.value == "verify":
            bar.setup.value = False
            refresh_panel()

    with ui.tabs(value=cur).props("align=left no-caps").classes("w-full sq-bench-tabs").mark("timing_tabs") as tabs:
        ui.tab("report", t("timing.tab_report")).mark("tab:report")
        ui.tab("verify", t("timing.tab_verify")).mark("tab:verify")
    panels = ui.tab_panels(tabs, value=cur, on_change=on_tab).classes("w-full bg-transparent").mark("timing_panels")

    @ui.refreshable
    def progress():
        current = "verify" if panels.value == "verify" else ("setup" if bar.setup.value else "backtest")
        strategy_progress(_steps(S, BT, accounts, current, bar), on_click=go_step, mark="prog")

    def on_setup(e):
        if e.value:
            tabs.set_value("report")
        progress.refresh()

    bar.setup.on_value_change(on_setup)

    def apply_iterated(res):
        """AI 诊断迭代草案：回填规则编辑器、展开设置区，便于核对后重新回测"""
        load_spec(S, res.spec, res.name or S["name"])
        ctx.set_name(S["name"])
        ctx.reload()
        bar.setup.value = True
        _scroll_into_view(bar.setup_row)

    def change_asset():
        """示例回测下一步：展开设置区并定位到顶部，便于更换标的或调整规则后重新回测"""
        tabs.set_value("report")
        bar.setup.value = True
        _scroll_into_view(bar.setup_row)

    @ui.refreshable
    def results():
        if _same_result(BT, bar):
            report(BT, bar.exp_menu, to_verify=lambda: show_verify("optimize"),
                   on_iterate=apply_iterated, on_change_asset=change_asset)
            return
        if BT.get("result") is None and BT.get("batch") is None:
            ui.label(t("timing.no_report")).classes("sq-muted text-sm py-4")
        else:
            notice(t("timing.stale_report"), "info", "warning").mark("timing_stale")

    @ui.refreshable
    def compare():
        if _same_result(BT, bar):
            run_log.compare("timing", BT.get("run_no"))

    with panels:
        with ui.tab_panel("report").classes("px-0 pt-4"):
            with ui.column().classes("w-full gap-0").mark("timing_report") as report_box:
                compare()
                results()
        with ui.tab_panel("verify").classes("px-0 pt-4"):
            vf = _verify_tab(BT, by_id, bar, lambda spec, tuned: use_best(spec, tuned))

    def redraw_report():
        seen["match"] = _same_result(BT, bar)
        compare.refresh()
        results.refresh()
    bar.report = redraw_report

    def show_verify(item: str | None = None):
        if item:
            vf.select(item)
        tabs.set_value("verify")
        _scroll_into_view(tabs)

    def refresh_panel():
        """策略改了：参数优化的可调参数要重画（只在验证标签打开时做，免得每改一下都重画看不见的面板）"""
        if seen["stale"]:
            seen["stale"] = False
            vf.panel.strategy_changed()
        else:
            vf.panel.update()

    async def use_best(spec: dict, tuned: dict):
        """验证标签「以最优参数回测」：把最优参数放进编辑器 → 回到报告标签 → 运行（不保存）"""
        state.STATE["tuned"] = tuned             # 可信度检查据此提示参数是从多少组里挑出来的
        load_spec(S, {k: v for k, v in spec.items() if k != "name"}, spec.get("name", ""))
        ctx.reload()
        tabs.set_value("report")
        if bar.ready():
            await bar.run()

    def refresh_all():
        progress.refresh()
        vf.refresh()

    def on_name(v: str):
        if v != S["name"]:
            S["name"] = v
            ctx.changed()

    def on_saved(name: str):
        S["name"] = name
        bar.strat["saved_list"].refresh()
        progress.refresh()

    def on_check():
        # AI 新生成的策略：本地数据库里有它识别出的标的时自动选中
        if S.get("ai_result") is not seen["ai"]:
            seen["ai"] = S.get("ai_result")
            ids = [m.id for m in library.list_datasets() if m.symbol in (S.get("ai_symbols") or [])]
            if ids and set(ids) != set(bar.pick.ids):
                bar.pick.set_ids(ids)            # 会再次调用 check()
                return
        key = spec_key(bar.strat["spec"])
        if key != seen["spec"]:
            seen["spec"], seen["stale"] = key, True
        if _same_result(BT, bar) != seen["match"]:
            redraw_report()
        if tabs.value == "verify":
            refresh_panel()
        refresh_all()

    def on_ran(ok: bool):
        if BT.get("result") is not None:       # 分别回测没有单一的指标，不记
            BT["run_no"] = run_log.record("timing", BT.get("name") or BT["title"][0], BT["spec"],
                                          BT["result"].metrics, BT["run_setup"])
        if bar.setup.is_deleted:
            return
        compare.refresh()
        if ok:
            _scroll_into_view(bar.setup_row, away_only=True)       # 设置已收起，摘要条下面就是报告
        else:
            bar.setup.value = True                                 # 出错：展开设置，方便修改
        refresh_all()

    bar.on_name, bar.on_saved, bar.on_check, bar.on_ran, bar.on_phase = on_name, on_saved, on_check, on_ran, refresh_all
    vf.panel.on_done = refresh_all

    async def go_step(key: str):
        """点进度的一步：设置 → 展开设置区；回测 → 已有结果时看报告，否则运行；验证 → 验证标签；模拟盘 → 模拟盘页"""
        if key == "setup":
            tabs.set_value("report")
            bar.setup.value = True
            _scroll_into_view(bar.setup_row)
        elif key == "backtest":
            tabs.set_value("report")
            if _same_result(BT, bar):
                bar.setup.value = False
                _scroll_into_view(report_box)
            elif bar.ready():
                await bar.run()
        elif key == "verify":
            show_verify()
        else:
            ui.navigate.to("/paper")

    with progress_box:
        progress()
    ctx.changed()          # 画出预览，并按编辑器的内容检查设置（提示、按钮、摘要条）
    # 从首页「最近的报告」、导入方案等打开：设置已恢复，自动重新运行
    if state.STATE.pop("bt_autorun", None) and bar.ready():
        ui.timer(0.05, bar.run, once=True)


# ---------------- 验证标签 ----------------
VF_ITEMS = ("credibility", "random", "phase", "optimize", "walkforward")
VF_AUTO_PREFIX = {"random": "cred.random", "phase": "cred.phase"}


def _vf_status(k: str, BT: dict, O: dict, bar) -> tuple[bool, str]:
    """返回当前设置下的验证状态和说明。"""
    if k in ("optimize", "walkforward"):
        if k == "optimize":
            res = O.get("result")
            ok = bool(res)
            return ok, t("vf.st_grid", n=int(res.get("tried", 0))) if ok else t("vf.st_not_run")
        ok = bool(O.get("wf"))
        return ok, t("vf.st_wf", n=len(O["wf"][0].windows)) if ok else t("vf.st_not_run")
    if not _same_result(BT, bar) or BT.get("result") is None:
        return False, t("vf.st_need_run")
    keys = [c.get("key", "") for c in BT.get("checks", [])]
    if k == "credibility":
        n = sum(c.get("level") != "ok" for c in BT.get("checks", []))
        return True, t("vf.st_findings", n=n)
    if k == "random":
        return (True, t("vf.st_done")) if any(x.startswith("cred.random") for x in keys) else (False, t("vf.st_skipped"))
    if BT.get("phase_pending"):
        return False, t("vf.st_running")
    return (True, t("vf.st_done")) if any(x.startswith("cred.phase") for x in keys) else (False, t("vf.st_na"))


def _verify_tab(BT: dict, by_id: dict, bar, on_use_best) -> SimpleNamespace:
    """左边是各项检验及状态，右边是选中的那一项：随回测完成的三项显示结果，参数优化 / 滚动优化是优化面板
    （用设置区的数据、策略与资金）。选中的一项记在 state.STATE["timing_vf"]"""
    sel = {"k": state.STATE.get("timing_vf") if state.STATE.get("timing_vf") in VF_ITEMS else "optimize"}
    with ui.element("div").classes("sq-verify w-full grid gap-8"):
        methods = ui.column().classes("gap-0 min-w-0").mark("vf_methods")
        with ui.column().classes("gap-3 min-w-0"):
            head = ui.column().classes("gap-1 w-full")
            auto_box = ui.column().classes("w-full gap-2").mark("vf_auto")
            with ui.column().classes("w-full gap-4") as opt_box:
                panel = optimize_panel(by_id, bar.pick, bar.strat, bar.make_broker, fixed_mode=True,
                                       on_use_best=on_use_best)

    def select(k: str):
        sel["k"] = state.STATE["timing_vf"] = k
        if k in ("optimize", "walkforward"):
            panel.set_mode("grid" if k == "optimize" else "wf")
        draw()

    def draw():
        if methods.is_deleted:
            return
        k = sel["k"]
        O = matching_results(bar.strat["spec"], bar.pick.signature(bar.make_broker()))
        methods.clear()
        with methods:
            ui.label(t("vf.methods")).classes("sq-muted text-xs sq-vf-head")
            for item in VF_ITEMS:
                done, sub = _vf_status(item, BT, O, bar)
                with ui.element("div").classes("sq-vf-item" + (" on" if item == k else "")) \
                        .on("click", lambda item=item: select(item)).mark(f"vf:{item}") as entry:
                    ui.label(t(f"vf.{item}")).classes("sq-vf-name")
                    ui.label(sub).classes("sq-vf-sub" + (" ok" if done else ""))
                if item in ("phase", "walkforward"):
                    entry.tooltip(t(f"vf.{item}_purpose"))
        head.clear()
        with head:
            ui.label(t(f"vf.{k}")).classes("sq-serif text-xl")
            ui.label(t(f"vf.{k}_body")).classes("sq-muted text-sm")
        auto = k not in ("optimize", "walkforward")
        auto_box.set_visibility(auto)
        opt_box.set_visibility(not auto)
        auto_box.clear()
        if auto:
            with auto_box:
                _vf_auto(k, BT, bar, O)

    if sel["k"] in ("optimize", "walkforward"):
        panel.set_mode("grid" if sel["k"] == "optimize" else "wf")
    draw()
    return SimpleNamespace(panel=panel, refresh=draw, select=select)


def _vf_auto(k: str, BT: dict, bar, O: dict):
    """随回测完成的一项：没有回测时提示并给出「开始回测」；有结果时列出这一项的检查结果"""
    if not _same_result(BT, bar) or BT.get("result") is None:
        notice(t("vf.need_run"), "info")
        ui.button(t("bt.run"), icon="play_arrow", on_click=bar.run).props("unelevated no-caps") \
            .classes("self-start").mark("vf_run")
        return
    checks = BT.get("checks", [])
    if k != "credibility":
        checks = [c for c in checks if c.get("key", "").startswith(VF_AUTO_PREFIX[k])]
    pending = t("cred.phase_running", **BT["phase_pending"]) if k == "phase" and BT.get("phase_pending") else None
    if checks or pending:
        credibility_box(checks, pending)
    else:
        notice(t("vf.skipped" if k == "random" else "vf.na"), "info")
    if k == "credibility":
        _ai_cred_review(BT, O)


def _ai_cred_review(BT: dict, O: dict):
    """择时验证页：AI 过拟合综合评审（汇总主回测、可信度/随机对照/相位检验与已跑的网格/滚动优化）"""
    cfg = llm.load_config() or llm.LLMConfig()
    if not (cfg and cfg.ready) or BT.get("result") is None:
        return
    res = BT["result"]
    spec = BT["spec"]
    with ui.column().classes("w-full gap-2 mt-2"):
        with ui.row().classes("items-center gap-3"):
            btn = ui.button(t("vf.ai_review_btn"), icon="auto_awesome").props("outline no-caps").mark("vf_ai_review")
            spin = ui.row().classes("items-center gap-2")
            with spin:
                ui.spinner(size="sm")
                ui.label(t("ai.thinking")).classes("sq-muted text-sm")
            spin.set_visibility(False)
        box = ui.column().classes("w-full gap-1").mark("vf_ai_box")

    def _extra() -> dict:
        ex = {}
        opt = O.get("result")
        if opt and spec_key(spec) in (spec_key(opt.get("spec")), spec_key(opt.get("best_spec"))):
            ex["grid_search"] = {"tried_combinations": int(opt.get("tried", 0))}
        wf = O.get("wf")
        if wf and O.get("wf_spec") is not None and spec_key(O["wf_spec"]) == spec_key(spec):
            wres = wf[0]
            wf_m = getattr(wres, "metrics", None) or getattr(wres, "oos_metrics", None) or {}
            base_m = getattr(wres, "baseline_metrics", None) or {}
            wfe = getattr(wres, "wfe", None)
            ex["walk_forward"] = {
                "windows": len(wres.windows),
                "wfe": round(float(wfe), 4) if isinstance(wfe, (int, float)) and wfe == wfe else None,
                "oos_metrics": {k: round(float(v), 4) for k, v in wf_m.items()
                                if isinstance(v, (int, float)) and v == v},
                "baseline_metrics": {k: round(float(v), 4) for k, v in base_m.items()
                                     if isinstance(v, (int, float)) and v == v},
            }
        return ex

    def show():
        if box.is_deleted:
            return
        box.clear()
        rev = BT.get("cred_review")
        if rev and rev.get("res_id") == id(res):
            with box, ui.column().classes("w-full gap-1 sq-note py-3"):
                ui.markdown(rev["text"]).classes("text-sm")
                ui.label(t("vf.ai_review_note")).classes("sq-muted text-xs")

    async def go():
        c = llm.load_config() or llm.LLMConfig()
        if not (c and c.ready):
            return
        btn.disable()
        spin.set_visibility(True)
        telemetry.ai("credibility_review")
        try:
            txt = await run.io_bound(
                llm.review_credibility, llm.get_provider(c), strategies.describe(spec, lang()),
                res.metrics, BT.get("checks", []), _extra() or None, lang(),
            )
            BT["cred_review"] = {"res_id": id(res), "text": txt}
            cloud_ui.invalidate_quota()
        except Exception as e:  # noqa: BLE001
            if not box.is_deleted:
                cloud_ui.handle_ai_error(e, box, on_retry=lambda: background_tasks.create(go()))
            return
        finally:
            if not btn.is_deleted:
                btn.enable()
            if not spin.is_deleted:
                spin.set_visibility(False)
        show()

    btn.on_click(go)
    show()


def _strategy_part(S, ctx: Ctx, on_change, on_broker) -> dict:
    """设置区里的「策略」一块：完整的编辑器（四种编写方式）+ 已保存的策略；返回给 setup_bar 的 strat（原地更新）"""
    strat = {"full_check": lambda: code_ok(S)}

    def sync():
        spec, errors = editor_spec(S)
        name = S["name"] if S["name"].strip() else ""        # 名称原样保留（输入到一半的空格不被删掉）
        strat.update(spec=spec, errors=errors, name=name, label=name.strip() or t("strat.unnamed"))

    def on_load(n: str):
        """载入已保存的策略：连同保存时的资金与费率一起恢复"""
        broker = strategies.strategy_brokers().get(n)
        if broker:
            on_broker(broker)

    with ui.column().classes("w-full gap-3").mark("timing_strategy"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("tune", size="18px").classes("sq-red")
            ui.label(t("bt.strategy")).classes("sq-serif text-base")
        strategy_editor(S, ctx)
        strat["saved_list"] = saved_strategies(S, ctx, on_load=on_load)
    ctx.on_change = lambda errors: (sync(), on_change())
    sync()
    return strat


def _editor_only(S):
    """本地还没有数据：只显示编辑器与保存（数据下载后再回测）"""
    ctx = Ctx()
    box = strategy_editor(S, ctx)
    with box, ui.row().classes("w-full items-end gap-3"):
        name = ui.input(t("bt.save_name"), value=S["name"], placeholder=t("strat.name_ph")) \
            .props("outlined dense").classes("grow").mark("bt_save_name")
        save_btn = ui.button(t("bt.save_strategy"), icon="save", on_click=lambda: save()) \
            .props("outline no-caps").mark("bt_save")

    def on_name(e):
        S["name"] = e.value or ""
        ctx.changed()
    name.on_value_change(on_name)
    ctx.on_change = lambda errors: save_btn.set_enabled(not errors and bool(S["name"].strip()))
    ctx.set_name = name.set_value

    def save():
        spec, errors = editor_spec(S)
        if errors or not S["name"].strip() or not code_ok(S):
            return
        strategies.save_strategy(S["name"].strip(), spec)
        ui.notify(t("strat.saved", name=S["name"].strip()), type="positive")
        saved_list.refresh()

    saved_list = saved_strategies(S, ctx)
    ctx.changed()


def _accounts() -> list:
    """全部模拟账户（进度的「模拟盘」一步用）；读不出时为空"""
    try:
        from simplequant.paper import list_accounts
        return list_accounts()
    except Exception:  # noqa: BLE001
        return []


def _same_result(BT: dict, bar) -> bool:
    return bar.ready() and BT.get("sig") == bar.signature()


def _steps(S, BT: dict, accounts: list, current: str, bar) -> list:
    """工作台顶部的四步进度：已保存（与某个已保存策略规则相同）/ 有改动未保存（名称是已保存的策略，规则改过）；
    回测、验证按当前规则、标的、区间及资金费率核对"""
    spec, errors = editor_spec(S)
    name = S["name"].strip()
    try:
        saved_all = strategies.list_strategies()
    except Exception:  # noqa: BLE001
        saved_all = {}
    saved = None if errors else saved_name({"name": name, **spec}, saved_all)
    dirty = saved is None and name in saved_all
    active = BT if _same_result(BT, bar) else {}
    res = active.get("result")
    ret = res.metrics.get("total_return") if res is not None else None
    O = matching_results(spec, bar.pick.signature(bar.make_broker())) if not errors else {}
    verify = timing_verify(spec, active, O)
    return progress_steps(lang(), saved, dirty, ret, verify, paper_count(spec, accounts), current=current)


def _scroll_into_view(el, away_only: bool = False):
    """等折叠动画（0.3 秒）结束后滚到 el；away_only：el 已在窗口上半部分时不滚"""
    cond = "if (top >= 0 && top < window.innerHeight * 0.5) return;" if away_only else ""
    el.client.run_javascript(f"""setTimeout(() => {{
        const el = getHtmlElement({el.id});
        if (!el) return;
        const top = el.getBoundingClientRect().top;
        {cond}
        el.scrollIntoView({{behavior: 'smooth', block: 'start'}});
    }}, 400)""")
