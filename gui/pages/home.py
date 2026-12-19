"""首页：继续上次的工作 / 第一次使用时的介绍 + 模拟账户 + 开始新的工作 + 最近的报告"""

import datetime as dt
from copy import deepcopy
from html import escape

from nicegui import app, run, ui

from simplequant import migrate, telemetry
from simplequant.data import library
from simplequant.paper import list_accounts, load_calendar, health, schedule
from simplequant.strategies import list_strategies
from gui import history, state, routes, telemetry_ui, data_location_ui, missing_data, cloud_ui
from gui.common import t, lang
from gui.components import accounts_table, strategy_progress
from gui.layout import frame
from gui.widgets import notice, Progress
from ui.shared import pct, num, account_rows, progress_steps, saved_name, paper_count, timing_verify


def page():
    with frame("/"):
        legacy = migrate.pending()
        if legacy:
            _migrate_card(legacy)
        data_location_ui.missing_note()
        if telemetry_ui.should_ask():
            telemetry_ui.consent_note()
        metas = library.list_datasets()
        recent = history.recent()
        if switched_to_new():
            if recent or metas:
                _ui_switched_note()
            else:                     # 新用户没见过经典界面：记为已看过，免得下载示例数据后再提示（待办 63）
                app.storage.general["ui_switch_seen"] = True
        accounts, rows = _paper_rows()

        hour = dt.datetime.now().hour
        greet = "home.greet_morning" if hour < 12 else "home.greet_afternoon" if hour < 18 else "home.greet_evening"
        with ui.row().classes("w-full items-baseline justify-between pt-2"):
            ui.label(t(greet)).classes("sq-title")
            n, s = len(metas), len(list_strategies())        # 英文按单复数选词（「1 strategy」）
            ui.label(t("home.status", d=max(m.end for m in metas)[:10],
                       data=t("home.n_data_one" if n == 1 else "home.n_data", n=n),
                       strats=t("home.n_strats_one" if s == 1 else "home.n_strats", n=s))
                     if metas else t("home.status_empty")).classes("sq-muted text-sm")

        with ui.element("div").classes("sq-home-top w-full grid gap-10").style("grid-template-columns: minmax(0, 1fr) 320px"):
            if recent:
                _continue_new(recent[0], accounts)
            else:
                _hero(bool(metas))
            _paper_panel(accounts, rows)

        _market_temp_bar(metas)

        _research_card()

        if len(accounts) >= 2:
            _section(t("home.accounts"), t("home.accounts_note"))
            accounts_table(accounts, _open_account, rows=rows)

        _section(t("home.new_work"), t("home.new_work_note"))
        with ui.element("div").classes("sq-starts w-full grid").style("grid-template-columns: repeat(4, minmax(0, 1fr))"):
            starts = [("template", "/timing"), ("ai", "/timing"), ("code", "/timing"), ("selection", "/selection")]
            for i, (key, route) in enumerate(starts, 1):
                with ui.column().classes("gap-0 cursor-pointer sq-start").on("click", lambda k=key, r=route: _start(k, r)) \
                        .mark(f"start:{key}"):
                    ui.label(f"{i:02d}").classes("sq-fig sq-red text-4xl leading-none")
                    ui.label(t(f"home.w_{key}")).classes("sq-serif text-lg mt-3 mb-1 sq-hover-title")
                    ui.label(t(f"home.w_{key}_body")).classes("text-sm").style("color: var(--sq-text2)")
                    ui.label(t(f"home.w_{key}_more") + " →").classes("sq-more mt-3")

        if recent:
            _section(t("home.recent"), t("home.recent_note"))
            with ui.column().classes("w-full gap-0"):
                for e in recent:
                    _recent_row(e)

        cloud_ui.home_cloud_strip()

        with ui.expansion(t("home.sources"), icon="help_outline").classes("w-full q-card mt-8"):
            ui.markdown(t("home.sources_table"))


def _migrate_card(src):
    """打包版第一次运行：从源码版目录导入数据"""
    from gui.widgets import Progress
    with ui.card().classes("w-full gap-3") as card:
        ui.label(t("mig.title")).classes("sq-h2")
        ui.label(t("mig.body", mb=f"{migrate.size_mb(src):.0f}")).classes("text-sm")
        path = ui.input(t("mig.dir"), value=str(src)).props("outlined dense").classes("w-full")
        prog = Progress()

        async def go():
            btns.set_visibility(False)
            prog.start()
            try:
                n = await run.io_bound(migrate.import_from, path.value.strip(),
                                       lambda i, k: prog.set(i / k, f"{i}/{k}"))
            except Exception as e:  # noqa: BLE001
                ui.notify(f"{type(e).__name__}: {e}", type="negative", multi_line=True)
                btns.set_visibility(True)
                return
            finally:
                prog.stop()
            from simplequant.stocks import custom_factors
            custom_factors.load_all()
            ui.notify(t("mig.done", n=n), type="positive")
            ui.navigate.reload()

        def skip():
            migrate.dismiss()
            card.delete()
        with ui.row().classes("gap-3") as btns:
            ui.button(t("mig.go"), icon="drive_file_move", on_click=go).props("unelevated no-caps").mark("mig_go")
            ui.button(t("mig.skip"), on_click=skip).props("flat no-caps")


def switched_to_new() -> bool:
    """经典界面移除后（界面重构计划 4.8），老用户首页提示一次：3.x 里在设置页明确选过新版（storage 的 "ui" 为 "new"）、
    或已关掉 3.0 那次提示的不再提示；新装的用户本来就没见过经典界面，由调用处按「已有数据或报告」排除"""
    return app.storage.general.get("ui") != "new" and not app.storage.general.get("ui_switch_seen")


def _ui_switched_note():
    def ok():
        app.storage.general["ui_switch_seen"] = True
        box.delete()
    with ui.row().classes("w-full items-center gap-3 no-wrap").mark("home_ui_switched") as box:
        with ui.element("div").classes("grow min-w-0"):
            notice(t("home.ui_switched"))
        ui.button(t("home.ui_switched_ok"), on_click=ok).props("outline no-caps").classes("shrink-0") \
            .mark("home_ui_switched_ok")


def _section(title: str, note: str):
    with ui.element("div").classes("sq-sec"):
        ui.label(title).classes("sq-h2")
        ui.label(note).classes("sq-muted text-sm")


def _start(key: str, route: str):
    """开始新的工作：模板 / AI / 代码 → 编辑策略（新版：择时工作台，设置区展开到对应的编写方式）"""
    if key in ("template", "ai", "code"):
        state.strategy()["mode"] = key
        route = routes.timing("strategy")
    ui.navigate.to(route)


def _open_account(account_id: str):
    state.STATE["pp_open"] = account_id
    ui.navigate.to("/paper")


# ---------------- 继续上次的工作 / 第一次使用 ----------------
def _hero(has_data: bool):
    with ui.column().classes("gap-4 py-6"):
        ui.label(t("home.hero_eyebrow")).classes("sq-eyebrow")
        ui.html("<br>".join(escape(x) for x in t("home.hero_title").split("|"))) \
            .classes("sq-serif").style("font-size: 44px; line-height: 1.3")
        ui.label(t("home.hero_body")).classes("max-w-[34em]").style("color: var(--sq-text2)")
        if not has_data:
            _sample_start()
            return
        with ui.row().classes("gap-3 pt-2"):
            ui.button(t("home.start_first"), on_click=lambda: _start("template", "/timing")) \
                .props("unelevated no-caps color=primary").classes("px-5 py-2")
            ui.button(t("nav.go_data"), on_click=lambda: ui.navigate.to("/data")) \
                .props("outline no-caps").classes("px-5 py-2")


SAMPLE_SPEC = {"name": "", "kind": "template", "template": "sma_cross", "params": {}}


def _sample_start():
    """本地还没有数据（待办 63）：一个主按钮——原地下载示例日线（与工作台的提示条共用 missing_data 的下载任务，
    离开首页再回来接着显示进度），下完套双均线模板、去择时工作台自动回测、看报告"""
    with ui.column().classes("gap-2 pt-2 w-full").mark("home_sample_box"):
        btn = ui.button(t("home.sample_go"), icon="play_arrow", on_click=lambda: go()) \
            .props("unelevated no-caps color=primary").classes("px-5 py-2 self-start").mark("home_sample")
        ui.label(t("home.sample_note")).classes("sq-muted text-xs")
        prog = Progress()
        err = ui.column().classes("w-full")
        ui.label(t("home.sample_other") + " →").classes("sq-red text-sm cursor-pointer self-start") \
            .on("click", lambda: ui.navigate.to("/data")).mark("home_sample_other")
    seen = {"running": False}

    def watch():
        if btn.is_deleted:
            return
        job = missing_data._JOBS.get(missing_data.SAMPLE_KEY) or {}
        if job.get("running"):
            if not seen["running"]:
                seen["running"] = True
                prog.start()
            prog.set(*job["prog"])
            btn.disable()
            return
        btn.set_enabled(not missing_data.busy())          # 另一项下载（BaoStock 只能单连接）在进行时不能同时下
        if not seen["running"]:
            return
        seen["running"] = False                           # 这一页看着它结束的
        prog.stop()
        res = job.get("result") or ("error", "")
        if res[0] == "ok":
            _sample_backtest()
        else:
            with err:
                notice(t("md.failed", e=res[1]), "error", "error")
    ui.timer(0.3, watch)

    def go():
        err.clear()
        telemetry.count("btn:home_sample")
        if not missing_data.start(missing_data.SAMPLE_KEY, missing_data.sample_work):
            ui.notify(t("md.busy"), type="warning")
            return
        watch()
    watch()


def _sample_backtest():
    """示例数据下好了：选中它、全部日期，双均线模板放进工作台，自动回测后显示报告"""
    metas = library.list_datasets()
    if not metas:
        return
    m = next((m for m in metas if m.symbol == missing_data.SAMPLE[0]), metas[0])
    S = state.STATE
    S["bt_ids"] = [m.id]
    S.pop("bt_range", None)
    S.pop("bt", None)
    S["bt_autorun"] = True
    S["bt_sample_run"] = True
    ui.navigate.to(routes.timing("backtest", spec=dict(SAMPLE_SPEC)))


def _continue_buttons(e: dict, sel: bool):
    with ui.row().classes("gap-3 pt-5"):
        ui.button(t("home.open_report"), on_click=lambda: reopen(e)).props("unelevated no-caps color=primary") \
            .classes("px-5").mark("open_report")
        if sel:
            ui.button(t("home.to_paper"), on_click=lambda: ui.navigate.to("/paper")).props("outline no-caps")
        else:
            ui.button(t("home.try_optimize"), on_click=lambda: reopen(e, step="verify")) \
                .props("outline no-caps")


def _continue_new(e: dict, accounts: list):
    """新版：继续上次的工作 = 策略名 + 四步进度（设置 / 回测 / 验证 / 模拟盘），点一步去工作台对应的地方"""
    sel = e.get("kind") == "sel"
    spec = _entry_spec(e)
    try:
        saved = saved_name(spec, list_strategies()) if spec else None
    except Exception:  # noqa: BLE001 - 读不出已保存的策略时当作未保存
        saved = None
    steps = progress_steps(lang(), saved, False, e.get("ret"), _entry_verify(e, spec),
                           paper_count(spec, accounts) if spec else 0)
    with ui.column().classes("sq-sheet gap-0 px-8 py-6 min-w-0").mark("home_continue"):
        ui.label(t("home.continue")).classes("sq-eyebrow")
        ui.label(e["title"]).classes("sq-serif text-2xl mt-1 mb-5")
        strategy_progress(steps, on_click=lambda k: _open_step(e, k))
        _continue_buttons(e, sel)


def _entry_spec(e: dict) -> dict | None:
    """这条报告的策略；2.6.0 前的选股记录没存 spec，按名字找已保存的策略"""
    spec = (e.get("restore") or {}).get("spec")
    if spec:
        return spec
    try:
        return list_strategies().get(e.get("strategy") or e["title"])
    except Exception:  # noqa: BLE001
        return None


def _entry_verify(e: dict, spec: dict | None) -> dict | None:
    """这条报告做过哪些检验（shared.VERIFY_*）：内存里还留着同一次回测的结果时按内存算，否则用报告记录里记下的
    （history.mark_verify；2.6.0 之前的记录没有，为 None，显示「—」）"""
    S = state.STATE
    if not spec:
        return None
    if e.get("kind") == "sel":
        sp = S.get("sp") or {}
        if not sp.get("result") or not e.get("id") or sp.get("history_id") != e["id"]:
            return e.get("verify")
        return {"credibility": True, "phase": bool((sp.get("phase") or {}).get("found")),
                "walkforward": bool(sp.get("wf"))}
    bt = S.get("bt") or {}
    if bt.get("result") is None or not e.get("id") or bt.get("history_id") != e["id"]:
        return e.get("verify")
    from gui.pages.optimize import matching_results
    return timing_verify(spec, bt, matching_results(spec, bt["sig"][1]))


def _open_step(e: dict, key: str):
    """点进度的一步：恢复设置去择时工作台——设置 → 展开设置区；回测 → 重新运行看报告；验证 → 验证标签；
    选股：回测 / 滚动优化标签；模拟盘 → 模拟盘页"""
    if key == "paper":
        ui.navigate.to("/paper")
    else:
        reopen(e, step={"setup": "strategy", "verify": "verify"}.get(key, "backtest"))


def reopen(e: dict, go: bool = True, step: str = "backtest"):
    """恢复这份报告的设置，去择时策略的 step 一步（routes.timing：工作台的设置区、报告或验证标签）；
    回测会自动重新运行（通常不到 1 秒），只有「编辑策略」一步不运行（运行完设置区会收起）"""
    r = e.get("restore")
    if e.get("kind") == "sel":
        _restore_selection(e, step)
        if go:
            ui.navigate.to("/selection")
        return
    if not r:
        if go:
            ui.navigate.to(routes.timing(step))
        return
    S = state.STATE
    same = e.get("id") and S.get("bt", {}).get("history_id") == e["id"]
    S["bt_ids"] = list(r["ids"])
    S["bt_range"] = tuple(dt.date.fromisoformat(x) for x in r["range"])
    S["bt_broker"] = deepcopy(r["broker"])
    S["bt_mode"] = "portfolio"
    S.pop("bt_autorun", None)
    if not same and step != "strategy":
        S["bt_autorun"] = e["time"]
    target = routes.timing(step, spec=r["spec"])          # 策略放进工作台的编辑器
    if go:
        ui.navigate.to(target)


def _restore_selection(e: dict, step: str):
    from gui.pages.selection import sp_state, apply_spec, current_spec, broker_key, broker_default
    from gui.plan_io import restore_broker
    from simplequant.stocks import UNIVERSES, universe as U

    SP = sp_state()
    r = e.get("restore") or {}
    spec = _entry_spec(e)
    same = e.get("id") and SP.get("history_id") == e["id"] and SP.get("result") is not None
    SP.pop("run_request", None)
    SP.pop("autorun", None)
    SP.pop("plan_warm", None)
    SP.pop("history_range", None)
    SP["history_notice"] = "sp.history_incomplete"
    if spec and spec.get("kind") == "selection" and spec.get("universe") in UNIVERSES:
        apply_spec(SP, deepcopy(spec), e.get("strategy") or e["title"])
        universe = spec["universe"]
        if r.get("range") and r.get("broker"):
            start, end = r["range"]
            SP["ranges"][universe] = tuple(dt.date.fromisoformat(d) for d in (start, end))
            SP["history_range"] = (start, end)
            if r.get("warmup_start"):
                SP["plan_warm"] = (universe, start, r["warmup_start"])
            kind = U.kind(universe)
            restore_broker(broker_key(kind), r, broker_default(kind))
            if current_spec(SP) == spec:
                SP["history_notice"] = None if same else "sp.history_rerun"
            else:
                same = False
                SP["history_notice"] = "sp.history_adjusted"
    if not same:
        for key in ("result", "history_id", "phase", "wf", "plan_check", "run_no", "explanation",
                    "result_panel", "result_range", "result_broker", "result_name"):
            SP.pop(key, None)
    SP["setup_open"] = step == "strategy" or not same
    state.STATE["sp_tab"] = "verify" if step == "verify" else "bt"
    if step == "verify":
        state.STATE["sp_vf"] = "walkforward"


# ---------------- 模拟账户 ----------------
def _spark(values: list[float]) -> str:
    """净值小图（内联 SVG，颜色跟随主题）"""
    if len(values) < 2:
        return ""
    w, h = 300, 110
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    pts = [(i * w / (len(values) - 1), 6 + (hi - v) * (h - 12) / span) for i, v in enumerate(values)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"0,{h} " + line + f" {w},{h}"
    return (f"<svg viewBox='0 0 {w} {h}' preserveAspectRatio='none' style='width:100%;height:{h}px;display:block'>"
            f"<polygon points='{area}' style='fill: var(--sq-red-soft)'/>"
            f"<polyline points='{line}' style='fill:none; stroke: var(--sq-red); stroke-width: 1.6' "
            f"vector-effect='non-scaling-stroke'/></svg>")


def _paper_rows() -> tuple[list, list]:
    """全部模拟账户及其一览表行（读不出账户列表时都为空，不影响首页）"""
    try:
        accounts = list_accounts()
    except Exception:  # noqa: BLE001
        return [], []
    try:
        calendar = load_calendar(refresh_if_stale=False)
    except Exception:  # noqa: BLE001
        calendar = None
    return accounts, account_rows(accounts, calendar)


def _paper_panel(accounts: list, rows: list):
    """右上角：没有账户时引导新建；一个账户时显示资产和净值小图；两个及以上显示今天的待执行交易合计"""
    with ui.column().classes("gap-0 sq-rule-top pt-3 min-w-0").mark("home_paper"):
        if not accounts:
            ui.label(t("nav.paper").split(". ", 1)[-1]).classes("sq-muted text-sm")
            ui.label(t("home.paper_none")).classes("text-sm py-3").style("color: var(--sq-text2)")
            ui.label(t("home.paper_create")).classes("sq-red text-sm cursor-pointer") \
                .on("click", lambda: ui.navigate.to("/paper"))
            return
        if len(accounts) >= 2:
            _paper_today(rows)
            return
        acc = accounts[0]
        ui.label(t("home.paper_title", name=acc.name)).classes("sq-muted text-sm")
        _paper_warnings()
        st, nav = acc.state(), acc.nav()
        if st and "value" in st:
            # 定投账户按累计投入算收益
            base = float(nav["invested"].iloc[-1]) if "invested" in nav and len(nav) else acc.broker["cash"]
            ret = st["value"] / base - 1
            with ui.row().classes("items-baseline gap-2 no-wrap"):
                ui.label(num(st["value"], 0)).classes("sq-fig").style("font-size: 32px")
                ui.label(("+" if ret >= 0 else "") + pct(ret)).classes("sq-fig " + ("sq-up" if ret >= 0 else "sq-down"))
            ui.html(_spark([float(v) for v in nav["value"].tolist()[-250:]])).classes("w-full my-2")
            through = t("home.paper_through", d=st.get("as_of", acc.data_through or "—"))
        else:
            ui.label("—").classes("sq-fig").style("font-size: 32px")
            through = t("home.paper_waiting")
        with ui.row().classes("w-full justify-between items-baseline sq-rule-top pt-2 mt-1 no-wrap") \
                .style("border-top-color: var(--sq-border)"):
            ui.label(through).classes("text-sm").style("color: var(--sq-text2)")
            ui.label(t("home.paper_view")).classes("sq-red text-sm cursor-pointer whitespace-nowrap") \
                .on("click", lambda: ui.navigate.to("/paper"))


def _paper_today(rows: list):
    """两个及以上账户：待执行交易合计（暂停的账户不计）和最早的执行日"""
    trades = sum(r["trades"] for r in rows)
    days = sorted(r["execute_on"] for r in rows if r["trades"] and r["execute_on"])
    ui.label(t("home.paper_today")).classes("sq-muted text-sm")
    _paper_warnings()
    with ui.row().classes("items-baseline gap-2 no-wrap"):
        ui.label(str(trades)).classes("sq-fig").style("font-size: 32px").mark("home_paper_trades")
        ui.label(t("home.paper_trades")).classes("text-sm").style("color: var(--sq-text2)")
    foot = t("home.paper_count", n=len(rows)) + (" · " + t("home.paper_exec", d=days[0][5:]) if days else "")
    with ui.row().classes("w-full justify-between items-baseline sq-rule-top pt-2 mt-3 no-wrap") \
            .style("border-top-color: var(--sq-border)"):
        ui.label(foot).classes("text-sm").style("color: var(--sq-text2)")
        ui.label(t("home.paper_all")).classes("sq-red text-sm cursor-pointer whitespace-nowrap") \
            .on("click", lambda: ui.navigate.to("/paper"))


def _paper_issues() -> list:
    return health.issues(list_accounts(), load_calendar(refresh_if_stale=False), schedule.task_exists())


def _paper_warnings():
    """没有定时任务、上次运行失败、多日未更新时提示。查询定时任务要调用系统命令，放到后台做，不拖慢首页"""
    box = ui.column().classes("w-full gap-1 py-2").mark("paper_warn")

    async def fill():
        try:
            found = await run.io_bound(_paper_issues)
        except Exception:  # noqa: BLE001 - 检查本身出错时不提示，不影响首页
            return
        if not found or box.is_deleted:
            return
        with box:
            for kind, kw in found:
                with ui.row().classes("items-start gap-1 no-wrap"):
                    ui.icon("error" if kind == "failed" else "warning", size="16px").classes("mt-[2px]")                         .style(f"color: var({'--sq-red' if kind == 'failed' else '--sq-gold'})")
                    ui.label(t(f"home.warn_{kind}", **kw)).classes("text-sm").mark(f"paper_warn:{kind}")
            ui.label(t("home.warn_fix")).classes("sq-red text-sm cursor-pointer")                 .on("click", lambda: ui.navigate.to("/paper"))
    ui.timer(0.05, fill, once=True)


# ---------------- 市场温度轻指标栏（待办 72） ----------------
_TEMP_INDEX_ORDER = ("000300", "000905", "000016", "000852")


def _pick_valuation_meta(metas: list):
    """从本机日线数据集中挑选一份带估值的宽基数据，优先沪深300 → 中证500 → 上证50 → 中证1000 → 其他"""
    from simplequant.data import valuation
    cands = []
    for m in metas:
        if getattr(m, "freq", "") != "1d":
            continue
        code = (m.extra or {}).get("valuation")
        if not code:
            code = valuation.ETF_INDEX.get(m.symbol) or (m.symbol if m.symbol in valuation.INDEXES else None)
        if not code or code not in valuation.INDEXES:
            continue
        prio = _TEMP_INDEX_ORDER.index(code) if code in _TEMP_INDEX_ORDER else len(_TEMP_INDEX_ORDER)
        cands.append((prio, -(m.rows or 0), str(m.end or ""), code, m))
    if not cands:
        return None, None
    cands.sort(key=lambda x: (x[0], x[1], x[2]))
    return cands[0][3], cands[0][4]


def _calc_pe_percentile(pe_series, window: int = 1220, min_count: int = 244) -> tuple[float | None, float]:
    """按回测引擎 Percentile 同口径计算最新 PE 历史百分位及实际回看年数"""
    s = pe_series.dropna()
    if s.empty:
        return None, 0.0
    tail = s.iloc[-window:]
    n = len(tail)
    if n < min_count:
        return None, n / 244.0
    cur = float(tail.iloc[-1])
    less = int((tail < cur).sum())
    eq = int((tail == cur).sum())
    return (less + eq / 2.0) / n * 100.0, max(1.0, round(n / 244.0))


def _market_temp_snapshot(metas: list) -> dict:
    """仅读取本机已有估值与利率数据生成市场温度快照，不发任何网络请求"""
    from simplequant.bonds.rates import RatesStore
    from simplequant.data import valuation

    items = []
    val_code, val_meta = _pick_valuation_meta(metas)
    pe_val, pe_date, idx_name = None, None, None
    if val_meta is not None:
        try:
            df = library.load(val_meta.id)
        except Exception:  # noqa: BLE001
            df = None
        if df is not None and "pe" in df.columns:
            pe_s = df["pe"].dropna()
            if not pe_s.empty:
                pe_val = float(pe_s.iloc[-1])
                pe_date = str(pe_s.index[-1])[:10]
                idx_name = valuation.INDEXES.get(val_code, val_meta.name or val_meta.symbol)
                pe_pct, yrs = _calc_pe_percentile(pe_s)
                if pe_pct is not None:
                    items.append({
                        "key": "pe_pct",
                        "label": t("home.temp_pe_pct", name=idx_name),
                        "value": f"{pe_pct:.1f}%",
                        "sub": t("home.temp_pe_pct_sub", pe=f"{pe_val:.1f}", years=f"{yrs:g}", d=pe_date),
                    })
                else:
                    items.append({
                        "key": "pe_val",
                        "label": t("home.temp_pe_val", name=idx_name),
                        "value": f"{pe_val:.2f}",
                        "sub": t("home.temp_pe_val_sub", d=pe_date),
                    })

    rates_store = RatesStore()
    has_rates = rates_store.ready()
    cgb_val, cgb_date = None, None
    if has_rates:
        try:
            raw_rates = rates_store.load_raw()
            if "cgb_10y" in raw_rates.columns:
                cgb_s = raw_rates["cgb_10y"].dropna()
                if not cgb_s.empty:
                    cgb_val = float(cgb_s.iloc[-1])
                    cgb_date = str(cgb_s.index[-1])[:10]
                    items.append({
                        "key": "cgb10y",
                        "label": t("home.temp_cgb10y"),
                        "value": f"{cgb_val:.2f}%",
                        "sub": t("home.temp_cgb10y_sub", d=cgb_date),
                    })
        except Exception:  # noqa: BLE001
            pass

    if pe_val is not None and pe_val > 0 and cgb_val is not None:
        erp = 100.0 / pe_val - cgb_val
        erp_date = min(pe_date, cgb_date) if pe_date and cgb_date else (pe_date or cgb_date or "")
        items.append({
            "key": "erp",
            "label": t("home.temp_erp"),
            "value": f"{'+' if erp >= 0 else ''}{erp:.2f}%",
            "sub": t("home.temp_erp_sub", name=idx_name or "", d=erp_date),
        })

    return {"items": items, "val_meta": val_meta if pe_val is not None else None, "has_rates": has_rates}


def _refresh_market_temp(val_meta, has_rates: bool) -> list[str]:
    """仅刷新本机已有数据源（宽基日线估值 / 中债收益率曲线），两项互不阻塞，返回失败详情列表"""
    from simplequant.bonds.rates import RatesStore
    from simplequant.data import can_update, update_dataset

    errs: list[str] = []
    if val_meta is not None and can_update(val_meta):
        try:
            update_dataset(val_meta)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{val_meta.name or val_meta.symbol}: {e}")
    if has_rates:
        try:
            RatesStore().update()
        except Exception as e:  # noqa: BLE001
            errs.append(f"Rates: {e}")
    return errs


def _market_temp_bar(metas: list):
    """首页「市场温度」轻指标栏：后台读取本机数据；无对应数据时隐藏不占空间"""
    cur_snap: dict = {}
    with ui.column().classes("w-full gap-3 py-4 mt-4") \
            .style("border-top: 1px solid var(--sq-border); border-bottom: 1px solid var(--sq-border2)") \
            .mark("home_temp") as wrap:
        with ui.row().classes("w-full items-baseline justify-between gap-2 no-wrap"):
            with ui.row().classes("items-baseline gap-3 flex-wrap"):
                ui.label(t("home.temp_title")).classes("sq-h2")
                ui.label(t("home.temp_note")).classes("sq-muted text-xs")
            ref_btn = ui.button(t("home.temp_refresh"), icon="refresh") \
                .props("flat dense no-caps").classes("sq-muted text-xs px-2").mark("home_temp_refresh")
        grid_box = ui.column().classes("w-full gap-0")
    wrap.set_visibility(False)

    def render(snap: dict):
        if wrap.is_deleted or grid_box.is_deleted:
            return
        cur_snap.clear()
        cur_snap.update(snap)
        items = snap.get("items") or []
        grid_box.clear()
        if not items:
            wrap.set_visibility(False)
            return
        wrap.set_visibility(True)
        with grid_box:
            cols = len(items)
            with ui.element("div").classes("w-full grid gap-6") \
                    .style(f"grid-template-columns: repeat({cols}, minmax(0, 1fr))"):
                for it in items:
                    with ui.column().classes("gap-0.5 min-w-0").mark(f"home_temp_{it['key']}"):
                        ui.label(it["label"]).classes("sq-muted text-xs")
                        ui.label(it["value"]).classes("sq-fig text-2xl leading-tight")
                        ui.label(it["sub"]).classes("sq-muted text-xs")

    async def do_refresh():
        ref_btn.disable()
        ref_btn.set_text(t("home.temp_refreshing"))
        try:
            errs = await run.io_bound(_refresh_market_temp, cur_snap.get("val_meta"), bool(cur_snap.get("has_rates")))
            fresh = await run.io_bound(_market_temp_snapshot, library.list_datasets())
            if not wrap.is_deleted:
                render(fresh)
                if errs:
                    ui.notify(t("home.temp_refresh_failed", e="; ".join(errs)), type="warning", multi_line=True)
                else:
                    ui.notify(t("home.temp_refreshed"), type="positive")
        except Exception as e:  # noqa: BLE001
            if not wrap.is_deleted:
                ui.notify(t("home.temp_refresh_failed", e=e), type="negative", multi_line=True)
        finally:
            if not ref_btn.is_deleted:
                ref_btn.set_text(t("home.temp_refresh"))
                ref_btn.enable()

    ref_btn.on_click(do_refresh)

    async def load():
        try:
            snap = await run.io_bound(_market_temp_snapshot, metas)
        except Exception:  # noqa: BLE001
            return
        render(snap)

    ui.timer(0.05, load, once=True)


def _research_card():
    """首页「一句话全链路 AI 研究」主入口卡片"""
    def go(text: str | None = None):
        val = (text if text is not None else (inp.value or "")).strip()
        if val:
            state.STATE["research_pending_prompt"] = val
        ui.navigate.to("/research")

    with ui.card().classes("w-full gap-3 sq-card-flat mt-4").mark("home_research_card"):
        with ui.row().classes("w-full items-baseline justify-between gap-2 flex-wrap"):
            with ui.column().classes("gap-0"):
                ui.label(t("res.home_eyebrow")).classes("sq-eyebrow")
                ui.label(t("res.home_title")).classes("sq-serif text-xl font-semibold")
            ui.label(t("res.quota_note")).classes("sq-muted text-xs")
        ui.label(t("res.home_body")).classes("text-sm").style("color: var(--sq-text2)")
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            inp = ui.input(placeholder=t("res.home_placeholder")).props("outlined dense") \
                .classes("grow min-w-0").mark("home_research_input")
            ui.button(t("res.home_go"), icon="auto_awesome", on_click=lambda: go()) \
                .props("unelevated no-caps color=primary").classes("shrink-0").mark("home_research_go")
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label(t("ai.examples")).classes("sq-muted text-xs")
            ui.button(t("res.ex_1_label"), on_click=lambda: go(t("res.ex_1_prompt")), color=None) \
                .props("flat dense no-caps").classes("sq-ex-chip").mark("home_research_ex1")
            ui.button(t("res.ex_2_label"), on_click=lambda: go(t("res.ex_2_prompt")), color=None) \
                .props("flat dense no-caps").classes("sq-ex-chip").mark("home_research_ex2")
            ui.button(t("res.ex_3_label"), on_click=lambda: go(t("res.ex_3_prompt")), color=None) \
                .props("flat dense no-caps").classes("sq-ex-chip").mark("home_research_ex3")


# ---------------- 最近的报告 ----------------
def _recent_row(e: dict):
    ret, sharpe = e.get("ret"), e.get("sharpe")
    with ui.element("div").classes("sq-recent-row w-full grid items-baseline py-4 sq-rule-bottom sq-hover-row") \
            .style("grid-template-columns: minmax(0, 1fr) 150px 110px 110px").on("click", lambda: reopen(e)) \
            .mark("recent"):
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(e["title"]).classes("sq-serif text-base sq-hover-title")
            ui.label(e.get("sub", "")).classes("sq-muted text-xs")
        ui.label(e.get("time", "")).classes("sq-muted text-xs")
        ui.label(t("home.sharpe", v=num(sharpe)) if sharpe is not None else "").classes("sq-muted text-xs")
        ui.label(pct(ret, 1) if ret is not None else "—") \
            .classes("sq-fig text-xl text-right " + ("" if ret is None else "sq-up" if ret >= 0 else "sq-down"))
