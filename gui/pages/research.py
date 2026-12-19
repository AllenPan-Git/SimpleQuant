"""全链路 AI 研究页：一句话完成规划、因子与策略编译、数据核对、回测与可信度评审"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import asdict

from nicegui import background_tasks, run, ui

_LOG = logging.getLogger(__name__)

from simplequant import llm, plan as P, strategies, telemetry
from simplequant.data import fetch_to_library
from simplequant.data.base import freq_label
from simplequant.engine import COST_PRESETS
from simplequant.stocks import UNIVERSES, universe as U
from gui import cloud_ui, history, plan_io, routes, state
from gui.common import lang, p, t
from gui.components import credibility_box, metric_tiles
from gui.layout import frame, navigate, page_title
from gui.widgets import notice
from ui.shared import num, pct

_KIND_LABELS = {
    "timing": "res.kind_timing",
    "selection": "res.kind_selection",
    "cb": "res.kind_cb",
}

_VERDICT_LABELS = {
    "adopt_v2": "res.deep_verdict_adopt_v2",
    "keep_v1": "res.deep_verdict_keep_v1",
    "tradeoff": "res.deep_verdict_tradeoff",
}


def _broker_state_dict(broker, default_preset: str) -> dict:
    """将 BrokerConfig 转换为与 gui/components.broker_settings 一致的记忆字典。"""
    b = asdict(broker)
    preset = next(
        (
            k
            for k, c in COST_PRESETS.items()
            if abs(c["commission"] - b.get("commission", -1)) < 1e-12
            and abs(c["min_commission"] - b.get("min_commission", -1)) < 1e-9
            and abs(c["stamp_duty"] - b.get("stamp_duty", -1)) < 1e-12
        ),
        default_preset,
    )
    return {
        "cash": b["cash"],
        "preset": preset,
        "slippage": round(b["slippage"] * 1e4, 4),
        "t1": b["t_plus_1"],
        "dividend": b["dividend"],
        "limit": b["price_limit"],
        "contribution": b["contribution"],
        "contribution_freq": b["contribution_freq"],
        "cash_yield": round(b["cash_yield"] * 100, 4),
        "custom": {
            preset: {
                "commission": round(b["commission"] * 1e4, 4),
                "min_commission": b["min_commission"],
                "stamp_duty": round(b["stamp_duty"] * 1e4, 4),
            }
        },
    }


def page():
    with frame("/research"):
        page_title("/research", t("res.subtitle"))

        pending_prompt = state.STATE.pop("research_pending_prompt", "")
        session = state.STATE.setdefault(
            "research_session",
            {
                "running": False,
                "stop": False,
                "prompt": "",
                "inventory": None,
                "plan": None,
                "factor_res": None,
                "saved_factor": None,
                "nl_res": None,
                "readiness": None,
                "run_res": None,
                "review": "",
                "deep": None,
                "deep_pref": "",
            },
        )
        if pending_prompt:
            session["prompt"] = pending_prompt

        # ---------------- 输入与控制区 ----------------
        with ui.card().classes("w-full gap-3 sq-card-flat").mark("research_input_card"):
            ui.label(t("res.eyebrow")).classes("sq-eyebrow")
            prompt_in = ui.textarea(
                t("res.input_label"),
                value=session.get("prompt") or "",
                placeholder=t("res.input_ph"),
                on_change=lambda e: session.__setitem__("prompt", e.value or ""),
            ).props("outlined autogrow").classes("w-full").mark("res_prompt_input")

            with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                ui.label(t("ai.examples")).classes("sq-muted text-xs")
                for idx in (1, 2, 3, 4):
                    ex_text = t(f"res.ex_{idx}_prompt")

                    def _fill(txt=ex_text):
                        prompt_in.value = txt
                        session["prompt"] = txt

                    ui.button(
                        t(f"res.ex_{idx}_label"),
                        on_click=_fill,
                        color=None,
                    ).props("flat dense no-caps").classes("sq-ex-chip").mark(f"res_ex_{idx}")

            topics_row = ui.row().classes("w-full items-center gap-2 flex-wrap").mark("res_topics_row")
            topics_row.set_visibility(False)

            ui.label(t("res.quota_note")).classes("sq-muted text-xs")

            with ui.row().classes("w-full items-center gap-3"):
                start_btn = ui.button(t("res.start_btn"), icon="auto_awesome") \
                    .props("unelevated no-caps color=primary").mark("res_start_btn")
                stop_btn = ui.button(t("res.stop_btn"), icon="stop") \
                    .props("outline no-caps color=negative").mark("res_stop_btn")
                stop_btn.set_visibility(False)
                spin = ui.row().classes("items-center gap-2")
                with spin:
                    ui.spinner(size="sm")
                    spin_label = ui.label(t("res.st_running")).classes("sq-muted text-sm")
                spin.set_visibility(False)

            err_box = ui.column().classes("w-full gap-2").mark("res_err_box")

        # ---------------- 四步白盒卡片 ----------------
        badges = {}
        bodies = {}
        for step_idx in (1, 2, 3, 4):
            with ui.card().classes("w-full gap-2 sq-card-flat").mark(f"res_step_{step_idx}"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(t(f"res.step_{step_idx}")).classes("sq-serif text-base font-semibold")
                    badges[step_idx] = ui.label(t("res.st_idle")).classes("sq-muted text-xs").mark(f"res_badge_{step_idx}")
                bodies[step_idx] = ui.column().classes("w-full gap-2").mark(f"res_body_{step_idx}")

        def _set_badge(step_idx: int, key: str):
            b = badges[step_idx]
            if not b.is_deleted:
                b.text = t(key)

        def _render_stage_spinner(step_idx: int, text_key: str):
            _set_badge(step_idx, "res.st_running")
            box = bodies[step_idx]
            if box.is_deleted:
                return
            box.clear()
            with box, ui.row().classes("items-center gap-2 py-1"):
                ui.spinner(size="sm")
                ui.label(t(text_key)).classes("sq-muted text-sm")

        def _render_step_error(step_idx: int, err: Exception):
            _set_badge(step_idx, "res.st_blocked")
            box = bodies[step_idx]
            if not box.is_deleted:
                with box:
                    notice(t("res.err_prefix", err=err), "error", "error")
            if not err_box.is_deleted and cloud_ui.is_quota_error(err):
                cloud_ui.handle_ai_error(err, err_box)

        def _set_busy(busy: bool, label_key: str = "res.st_running"):
            session["running"] = busy
            if not start_btn.is_deleted:
                start_btn.set_enabled(not busy)
            if not stop_btn.is_deleted:
                stop_btn.set_visibility(busy)
            if not spin.is_deleted:
                spin.set_visibility(busy)
            if not spin_label.is_deleted:
                spin_label.text = t(label_key)

        def _reset_steps():
            session.update({
                "stop": False,
                "inventory": None,
                "plan": None,
                "factor_res": None,
                "saved_factor": None,
                "nl_res": None,
                "readiness": None,
                "run_res": None,
                "review": "",
                "deep": None,
            })
            err_box.clear()
            for idx in (1, 2, 3, 4):
                _set_badge(idx, "res.st_idle")
                if not bodies[idx].is_deleted:
                    bodies[idx].clear()

        def _get_cfg():
            cfg = llm.load_config()
            if not (cfg and cfg.ready):
                err_box.clear()
                with err_box:
                    notice(t("res.need_llm"), "warning", "vpn_key")
                return None
            return cfg

        # ---------------- 步骤渲染与流转 ----------------
        def _render_step1(plan, readiness=None):
            box = bodies[1]
            if box.is_deleted:
                return
            box.clear()
            with box:
                kind_key = _KIND_LABELS.get(plan.kind, "res.kind_timing")
                target = plan.universe or (", ".join(plan.symbols) if plan.symbols else "—")
                rng = f"{readiness.start} ~ {readiness.end}" if (readiness and readiness.start) else (
                    f"{plan.start or '—'} ~ {plan.end or '—'}"
                )
                with ui.row().classes("w-full gap-6 flex-wrap text-sm"):
                    ui.label(f"{t('res.plan_kind')}：{t(kind_key)}")
                    ui.label(f"{t('res.plan_target')}：{target}")
                    ui.label(f"{t('res.plan_range')}：{rng}")
                if plan.summary:
                    ui.label(plan.summary).classes("text-sm sq-note py-1 w-full")
                if plan.need_new_factor:
                    ui.label(f"• {t('res.plan_new_factor')}").classes("text-xs sq-red")
                if plan.unsupported and not plan.ok:
                    notice("；".join(plan.unsupported), "warning", "block")
                    return
                if readiness is not None:
                    if readiness.ready:
                        ui.label(t("res.data_ready")).classes("text-xs text-positive")
                    else:
                        notice(readiness.detail, "warning", "warning")
                        _render_missing_actions(readiness)

        def _render_missing_actions(readiness):
            if readiness.status == "missing_symbol" and readiness.missing_symbols:
                syms = ", ".join(readiness.missing_symbols)

                async def do_download():
                    dl_btn.disable()
                    _set_busy(True, "res.downloading")
                    end_d = str(dt.date.today())
                    start_d = str(dt.date.today() - dt.timedelta(days=365 * 5))
                    try:
                        for sym in readiness.missing_symbols:
                            await run.io_bound(
                                fetch_to_library,
                                "akshare",
                                sym,
                                start_d,
                                end_d,
                                freq="1d",
                                adjust="qfq",
                                name=sym,
                            )
                    except Exception as e:  # noqa: BLE001
                        _set_busy(False)
                        if not dl_btn.is_deleted:
                            dl_btn.enable()
                        ui.notify(t("res.dl_failed", err=e), type="negative", multi_line=True)
                        return
                    _set_busy(False)
                    background_tasks.create(_continue_from_data_check(), name="research continue")

                dl_btn = ui.button(t("res.dl_symbol_btn", syms=syms), icon="download", on_click=do_download) \
                    .props("unelevated dense no-caps color=primary").mark("res_dl_symbol")
            elif readiness.status in ("missing_universe", "missing_extra"):
                with ui.row().classes("gap-2 flex-wrap"):
                    ui.button(t("res.go_data_btn"), icon="storage", on_click=lambda: navigate("/data")) \
                        .props("outline dense no-caps").mark("res_go_data")
                    for alt in readiness.available_universes:
                        if alt != readiness.universe:
                            async def switch_u(u=alt):
                                session["plan"].universe = u
                                if session["nl_res"] and session["nl_res"].spec:
                                    session["nl_res"].spec["universe"] = u
                                background_tasks.create(_continue_from_data_check(), name="research continue")

                            ui.button(t("res.switch_uni_btn", uni=alt), icon="swap_horiz", on_click=switch_u) \
                                .props("unelevated dense no-caps color=primary").mark(f"res_switch_{alt}")

        def _render_factor_confirm(factor_res):
            box = bodies[2]
            if box.is_deleted:
                return
            box.clear()
            _set_badge(2, "res.st_waiting")
            code = (factor_res.spec or {}).get("code", "")
            dir_val = (factor_res.spec or {}).get("direction", 1)
            dir_txt = t("res.factor_dir_high") if dir_val > 0 else t("res.factor_dir_low")
            with box:
                ui.label(t("res.factor_review_title")).classes("text-sm font-semibold sq-red")
                with ui.row().classes("gap-4 text-xs sq-muted flex-wrap"):
                    ui.label(f"{t('res.factor_name')}：{factor_res.name or '—'}")
                    ui.label(f"{t('res.factor_dir')}：{dir_txt}")
                if factor_res.understood:
                    ui.label(factor_res.understood).classes("text-sm sq-note py-1 w-full")
                ui.code(code, language="python").classes("w-full text-xs").mark("res_factor_code")
                ui.label(t("res.factor_static_ok")).classes("text-xs text-positive")

                async def on_confirm():
                    confirm_btn.disable()
                    cancel_btn.disable()
                    try:
                        fkey = await run.io_bound(llm.confirm_and_save_factor, factor_res)
                    except Exception as e:  # noqa: BLE001
                        _LOG.exception("confirm_and_save_factor failed")
                        ui.notify(t("res.err_prefix", err=e), type="negative", multi_line=True)
                        if not confirm_btn.is_deleted:
                            confirm_btn.enable()
                        if not cancel_btn.is_deleted:
                            cancel_btn.enable()
                        return
                    session["saved_factor"] = (fkey, factor_res.name or fkey)
                    if not box.is_deleted:
                        ui.notify(t("res.factor_saved", name=factor_res.name or fkey, fkey=fkey), type="positive")
                        _render_stage_spinner(2, "res.stage_compile")
                    background_tasks.create(_compile_and_run(), name="research compile")

                def on_cancel():
                    _set_badge(2, "res.st_blocked")
                    _set_busy(False)
                    if not box.is_deleted:
                        confirm_btn.disable()
                        cancel_btn.disable()
                        with box:
                            ui.label(t("res.stopped")).classes("text-xs sq-muted")

                with ui.row().classes("gap-2 mt-1"):
                    confirm_btn = ui.button(t("res.factor_confirm_btn"), icon="check", on_click=on_confirm) \
                        .props("unelevated no-caps color=primary").mark("res_factor_confirm")
                    cancel_btn = ui.button(t("res.factor_cancel_btn"), on_click=on_cancel) \
                        .props("flat no-caps").mark("res_factor_cancel")

        def _render_step2_compiled(nl_res):
            box = bodies[2]
            if box.is_deleted:
                return
            box.clear()
            with box:
                if session.get("saved_factor"):
                    fkey, fname = session["saved_factor"]
                    ui.label(t("res.factor_saved", name=fname, fkey=fkey)).classes("text-xs text-positive")
                if nl_res.understood:
                    ui.label(nl_res.understood).classes("text-sm sq-note py-1 w-full")
                if nl_res.unsupported:
                    notice(t("res.unsupported_note", items="；".join(nl_res.unsupported)), "warning", "info")
                for e in nl_res.errors:
                    ui.label(e).classes("text-xs text-negative")
                if nl_res.spec:
                    ui.label(t("res.compiled_title")).classes("text-xs sq-muted")
                    ui.label(strategies.describe(nl_res.spec, lang())).classes("sq-code w-full text-xs")

        def _render_step3(run_res):
            box = bodies[3]
            if box.is_deleted:
                return
            box.clear()
            with box:
                metric_tiles(run_res.metrics)
                if run_res.checks:
                    credibility_box(run_res.checks)
                else:
                    ui.label(t("res.no_cred_warn")).classes("text-xs sq-muted")

        def _save_strategy(run_res):
            raw_name = run_res.name or ("AI策略" if run_res.kind == "timing" else "AI选股策略")
            name = plan_io._unique_name(raw_name, run_res.spec)  # noqa: SLF001
            strategies.save_strategy(name, run_res.spec, broker=asdict(run_res.broker))
            ui.notify(t("res.strategy_saved", name=name), type="positive")

        def _export_report_md(run_res, review_md: str):
            md = llm.format_research_markdown(
                session.get("prompt") or "",
                session.get("plan"),
                session.get("factor_res"),
                session.get("nl_res"),
                run_res,
                review_md,
                lang=lang(),
            )
            base = (run_res.name or "research").replace("/", "_").replace("\\", "_")
            ui.download.content(md.encode("utf-8"), f"{base}-research.md", "text/markdown; charset=utf-8")

        def _render_step4(run_res, review_md: str):
            box = bodies[4]
            if box.is_deleted:
                return
            box.clear()
            with box:
                ui.markdown(review_md).classes("text-sm leading-relaxed w-full").mark("res_review_md")
                ui.label(t("res.history_saved")).classes("text-xs sq-muted")
                with ui.row().classes("w-full items-center gap-2 flex-wrap pt-2"):
                    if run_res.kind == "timing":
                        ui.button(t("res.open_timing"), icon="show_chart", on_click=lambda: _open_in_timing(run_res)) \
                            .props("unelevated no-caps color=primary").mark("res_open_timing")
                    else:
                        ui.button(t("res.open_selection"), icon="filter_list", on_click=lambda: _open_in_selection(run_res)) \
                            .props("unelevated no-caps color=primary").mark("res_open_selection")
                    ui.button(t("res.save_strategy"), icon="bookmark_add", on_click=lambda: _save_strategy(run_res)) \
                        .props("outline no-caps").mark("res_save_strategy")
                    ui.button(t("res.export_md"), icon="article", on_click=lambda: _export_report_md(run_res, review_md)) \
                        .props("outline no-caps").mark("res_export_md")
                    ui.button(t("res.export_plan"), icon="download", on_click=lambda: _export_sqplan(run_res)) \
                        .props("outline no-caps").mark("res_export_plan")
                    ui.button(t("res.open_paper"), icon="account_balance_wallet", on_click=lambda: navigate("/paper")) \
                        .props("outline no-caps").mark("res_open_paper")
                _render_deep_section(run_res)

        def _render_deep_section(run_res):
            """托管专属：V1 -> V2 云端诊病深度迭代与并排对比区块。"""
            with ui.column().classes("w-full gap-3 pt-4 mt-3") \
                    .style("border-top: 1px solid var(--sq-border)").mark("res_deep_section"):
                with ui.row().classes("w-full items-center justify-between gap-2 flex-wrap"):
                    ui.label(t("res.deep_title")).classes("sq-serif text-base font-semibold")
                    ui.label(t("cloud.nav_title")).classes("sq-side-cloud-tag")
                ui.label(t("res.deep_desc")).classes("sq-muted text-xs leading-relaxed")

                pref_in = ui.input(
                    t("res.deep_pref_label"),
                    value=session.get("deep_pref") or "",
                    placeholder=t("res.deep_pref_ph"),
                    on_change=lambda e: session.__setitem__("deep_pref", (e.value or "")[:200]),
                ).props("outlined dense maxlength=200").classes("w-full").mark("res_deep_pref")

                deep_err = ui.column().classes("w-full gap-2").mark("res_deep_err")
                deep_box = ui.column().classes("w-full gap-3").mark("res_deep_box")

                with ui.row().classes("w-full items-center gap-3"):
                    deep_btn = ui.button(t("res.deep_btn"), icon="auto_fix_high") \
                        .props("unelevated no-caps color=primary").mark("res_deep_btn")
                    deep_spin = ui.row().classes("items-center gap-2")
                    with deep_spin:
                        ui.spinner(size="sm")
                        ui.label(t("res.deep_running")).classes("sq-muted text-sm")
                    deep_spin.set_visibility(False)

                def draw_deep_result(deep):
                    if deep_box.is_deleted or deep is None:
                        return
                    deep_box.clear()
                    m1 = run_res.metrics or {}
                    m2 = deep.v2_run_res.metrics or {}
                    verdict_key = _VERDICT_LABELS.get(deep.verdict, "res.deep_verdict_tradeoff")
                    rows = [
                        (t("m.total_return"), pct(m1.get("total_return")), pct(m2.get("total_return"))),
                        (t("m.cagr"), pct(m1.get("cagr")), pct(m2.get("cagr"))),
                        (t("m.max_drawdown"), pct(m1.get("max_drawdown")), pct(m2.get("max_drawdown"))),
                        (t("m.sharpe"), num(m1.get("sharpe")), num(m2.get("sharpe"))),
                        (t("m.trades"), str(m1.get("trades", "—")), str(m2.get("trades", "—"))),
                    ]
                    with deep_box:
                        with ui.column().classes("w-full gap-1 sq-note py-2"):
                            if deep.diagnosis:
                                ui.label(f"• {t('res.deep_diag')}：{deep.diagnosis}").classes("text-sm")
                            if deep.expected_effect:
                                ui.label(f"• {t('res.deep_effect')}：{deep.expected_effect}").classes("text-sm")
                            if deep.caution:
                                ui.label(f"• {t('res.deep_caution')}：{deep.caution}").classes("text-xs sq-muted")

                        ui.table(
                            columns=[
                                {"name": "metric", "label": t("res.deep_col_metric"), "field": "metric", "align": "left"},
                                {"name": "v1", "label": t("res.deep_col_v1"), "field": "v1", "align": "right"},
                                {"name": "v2", "label": t("res.deep_col_v2"), "field": "v2", "align": "right"},
                            ],
                            rows=[{"metric": k, "v1": v1, "v2": v2} for k, v1, v2 in rows],
                        ).props("flat dense bordered").classes("w-full").mark("res_deep_table")

                        with ui.row().classes("items-center gap-2 flex-wrap"):
                            ui.label(t(verdict_key)).classes("sq-side-cloud-tag")
                            if deep.headline:
                                ui.label(deep.headline).classes("text-sm font-medium")
                        if deep.compare_md:
                            ui.markdown(deep.compare_md).classes("text-sm leading-relaxed w-full").mark("res_deep_md")

                        def adopt_v2():
                            session["nl_res"] = deep.v2_nl_res
                            session["run_res"] = deep.v2_run_res
                            session["review"] = deep.compare_md or session.get("review") or ""
                            session["deep"] = None
                            _record_history(deep.v2_run_res)
                            _render_step2_compiled(deep.v2_nl_res)
                            _render_step3(deep.v2_run_res)
                            _render_step4(deep.v2_run_res, session["review"])
                            ui.notify(t("res.deep_adopted"), type="positive")

                        ui.button(t("res.deep_adopt_btn"), icon="check_circle", on_click=adopt_v2) \
                            .props("unelevated no-caps color=primary").classes("self-start").mark("res_adopt_v2")

                if session.get("deep") is not None:
                    draw_deep_result(session["deep"])

                async def run_deep():
                    cfg = llm.load_config()
                    if not cfg or cfg.preset != "hosted":
                        deep_err.clear()
                        with deep_err:
                            with ui.column().classes("w-full gap-2 sq-note py-2").mark("res_deep_hosted_only"):
                                ui.label(t("res.deep_hosted_only")).classes("text-sm")
                                ui.button(t("res.deep_open_cloud"), icon="vpn_key", on_click=cloud_ui.open_cloud_dialog) \
                                    .props("outline dense no-caps color=primary").classes("self-start")
                        return
                    plan = session.get("plan")
                    readiness = session.get("readiness")
                    if not plan or not readiness:
                        return
                    deep_err.clear()
                    deep_btn.disable()
                    deep_spin.set_visibility(True)
                    telemetry.ai("research_deep")
                    try:
                        deep = await run.io_bound(
                            llm.run_deep_iteration,
                            plan,
                            run_res,
                            readiness,
                            cfg.api_key or "",
                            (pref_in.value or "").strip(),
                            lang(),
                        )
                        cloud_ui.invalidate_quota()
                    except Exception as e:  # noqa: BLE001
                        if not deep_err.is_deleted:
                            cloud_ui.handle_ai_error(e, deep_err)
                        return
                    finally:
                        if not deep_btn.is_deleted:
                            deep_btn.enable()
                        if not deep_spin.is_deleted:
                            deep_spin.set_visibility(False)
                    if deep_box.is_deleted:
                        return
                    session["deep"] = deep
                    draw_deep_result(deep)

                deep_btn.on_click(run_deep)

        def _record_history(run_res):
            """自动写入首页「最近的报告」，重启后也可在首页追溯和重开。"""
            if run_res.kind == "timing":
                data_lbl = " · ".join((m.name or m.symbol) for m in run_res.metas)
                freq = run_res.metas[0].freq if run_res.metas else "1d"
                history.add(
                    "bt",
                    run_res.name,
                    f"{data_lbl} · {freq_label(freq, lang())} · {run_res.start} ~ {run_res.end}",
                    run_res.metrics,
                    restore={
                        "spec": {"name": run_res.name, **run_res.spec},
                        "ids": [m.id for m in run_res.metas],
                        "range": [run_res.start, run_res.end],
                        "broker": _broker_state_dict(run_res.broker, "etf"),
                    },
                    data=data_lbl,
                    strategy=run_res.name,
                    verify={"credibility": True},
                )
            else:
                uni = p(UNIVERSES[run_res.universe]["label"]) if run_res.universe in UNIVERSES else run_res.universe
                history.add(
                    "sel",
                    run_res.name,
                    f"{uni} · {run_res.start} ~ {run_res.end}",
                    run_res.metrics,
                    restore={
                        "spec": run_res.spec,
                        "range": [run_res.start, run_res.end],
                        "warmup_start": run_res.warmup_start or run_res.start,
                        "broker": asdict(run_res.broker),
                    },
                    data=uni,
                    strategy=run_res.name,
                    verify={"credibility": True, "phase": False, "walkforward": False},
                )

        def _open_in_timing(run_res):
            name = plan_io._unique_name(run_res.name or "AI策略", run_res.spec)  # noqa: SLF001
            strategies.save_strategy(name, run_res.spec, broker=asdict(run_res.broker))
            plan_io.restore_broker(
                "bt",
                {"broker": asdict(run_res.broker)},
                {"cash": 100_000, "preset": "etf", "t1": True, "slippage": 5.0, "custom": {}},
            )
            state.STATE["bt_ids"] = [m.id for m in run_res.metas]
            if run_res.start and run_res.end:
                state.STATE["bt_range"] = (dt.date.fromisoformat(run_res.start), dt.date.fromisoformat(run_res.end))
            state.STATE["bt_mode"] = "portfolio"
            state.STATE["bt_autorun"] = True
            state.STATE.pop("bt", None)
            navigate(routes.timing("backtest", spec={"name": name, **run_res.spec}), refresh_same=True)

        def _open_in_selection(run_res):
            from gui.pages.selection import apply_spec, broker_default, broker_key, sp_state
            name = plan_io._unique_name(run_res.name or "AI选股策略", run_res.spec)  # noqa: SLF001
            strategies.save_strategy(name, run_res.spec, broker=asdict(run_res.broker))
            SP = sp_state()
            apply_spec(SP, run_res.spec, name)
            kind = U.kind(run_res.universe)
            plan_io.restore_broker(broker_key(kind), {"broker": asdict(run_res.broker)}, broker_default(kind))
            if run_res.start and run_res.end:
                SP["ranges"][run_res.universe] = (dt.date.fromisoformat(run_res.start), dt.date.fromisoformat(run_res.end))
            SP["plan_warm"] = (run_res.universe, run_res.start, run_res.warmup_start or run_res.start)
            SP["result"] = None
            SP["plan_check"] = None
            SP.pop("history_notice", None)
            res_dict = {k: run_res.metrics[k] for k in P.RESULT_KEYS if k in run_res.metrics}
            SP["autorun"] = {"name": name, "result": res_dict or None}
            state.STATE["sp_tab"] = "bt"
            navigate("/selection", refresh_same=True)

        def _export_sqplan(run_res):
            res_dict = {k: run_res.metrics[k] for k in P.RESULT_KEYS if k in run_res.metrics}
            if run_res.kind == "timing":
                data = plan_io.export_bytes(
                    run_res.name,
                    run_res.spec,
                    run_res.metas,
                    (run_res.start, run_res.end),
                    run_res.broker,
                    "portfolio",
                    res_dict or None,
                )
            else:
                data = plan_io.export_selection_bytes(
                    run_res.name,
                    run_res.spec,
                    run_res.start,
                    run_res.end,
                    run_res.warmup_start or run_res.start,
                    run_res.broker,
                    res_dict or None,
                )
            ui.download.content(data, plan_io.plan_filename(run_res.name), "application/json")

        # ---------------- 恢复切页前的会话状态 ----------------
        def _restore_session():
            plan = session.get("plan")
            if not plan:
                return
            readiness = session.get("readiness")
            _render_step1(plan, readiness)
            _set_badge(1, "res.st_done" if (plan.ok and (readiness is None or readiness.ready)) else "res.st_blocked")

            nl_res = session.get("nl_res")
            factor_res = session.get("factor_res")
            if nl_res is not None:
                _render_step2_compiled(nl_res)
                _set_badge(2, "res.st_done" if nl_res.ok else "res.st_blocked")
            elif factor_res is not None:
                if factor_res.ok:
                    _render_factor_confirm(factor_res)
                else:
                    _render_step2_compiled(factor_res)
                    _set_badge(2, "res.st_blocked")

            run_res = session.get("run_res")
            if run_res is not None:
                _render_step3(run_res)
                _set_badge(3, "res.st_done")

            review_md = session.get("review") or ""
            if run_res is not None and review_md:
                _render_step4(run_res, review_md)
                _set_badge(4, "res.st_done")

        # ---------------- 主异步编排 ----------------
        async def _continue_from_data_check():
            plan = session["plan"]
            nl_res = session["nl_res"]
            if not plan or not nl_res:
                return
            _set_busy(True)
            stage = {"idx": 1}
            try:
                inv = await run.io_bound(llm.collect_inventory)
                session["inventory"] = inv
                readiness = await run.io_bound(llm.check_data_readiness, plan, nl_res.spec, inv, None, None, lang())
                session["readiness"] = readiness
                if bodies[1].is_deleted:
                    return
                _render_step1(plan, readiness)
                if not readiness.ready:
                    _set_badge(1, "res.st_blocked")
                    return
                _set_badge(1, "res.st_done")
                await _run_backtest_and_review(stage)
            except Exception as e:  # noqa: BLE001
                _LOG.exception("research workflow step failed")
                _render_step_error(stage["idx"], e)
            finally:
                _set_busy(False)

        async def _run_backtest_and_review(stage: dict):
            cfg = _get_cfg()
            if not cfg:
                return
            plan = session["plan"]
            nl_res = session["nl_res"]
            readiness = session["readiness"]
            stage["idx"] = 3
            _render_stage_spinner(3, "res.stage_backtest")
            run_res = await run.io_bound(llm.run_research_backtest, plan, nl_res, readiness, None, None, lang())
            if bodies[3].is_deleted:
                return
            session["run_res"] = run_res
            _record_history(run_res)
            _set_badge(3, "res.st_done")
            _render_step3(run_res)

            if session["stop"]:
                _set_badge(4, "res.st_blocked")
                return
            stage["idx"] = 4
            _render_stage_spinner(4, "res.stage_review")
            provider = llm.get_provider(cfg)
            telemetry.ai("research_review")
            review_md = await run.io_bound(llm.review_research, provider, run_res, lang())
            cloud_ui.invalidate_quota()
            if bodies[4].is_deleted:
                return
            session["review"] = review_md
            _set_badge(4, "res.st_done")
            _render_step4(run_res, review_md)

        async def _compile_and_run():
            cfg = _get_cfg()
            if not cfg:
                return
            plan = session["plan"]
            _set_busy(True)
            stage = {"idx": 2}
            try:
                _render_stage_spinner(2, "res.stage_compile")
                provider = llm.get_provider(cfg)
                telemetry.ai("research_compile")
                nl_res = await run.io_bound(
                    llm.compile_strategy,
                    plan,
                    provider,
                    lang(),
                    session.get("saved_factor"),
                )
                cloud_ui.invalidate_quota()
                if bodies[2].is_deleted:
                    return
                session["nl_res"] = nl_res
                _render_step2_compiled(nl_res)
                if not nl_res.ok:
                    _set_badge(2, "res.st_blocked")
                    return
                _set_badge(2, "res.st_done")

                stage["idx"] = 1
                inv = session.get("inventory") or await run.io_bound(llm.collect_inventory)
                readiness = await run.io_bound(llm.check_data_readiness, plan, nl_res.spec, inv, None, None, lang())
                session["readiness"] = readiness
                if bodies[1].is_deleted:
                    return
                _render_step1(plan, readiness)
                if not readiness.ready:
                    _set_badge(1, "res.st_blocked")
                    return
                _set_badge(1, "res.st_done")
                await _run_backtest_and_review(stage)
            except llm.Stopped:
                _set_badge(stage["idx"], "res.st_blocked")
                if not err_box.is_deleted:
                    with err_box:
                        notice(t("res.stopped"), "info", "info")
            except Exception as e:  # noqa: BLE001
                _LOG.exception("research workflow step failed")
                _render_step_error(stage["idx"], e)
            finally:
                _set_busy(False)

        async def start_research():
            text = (prompt_in.value or "").strip()
            if not text:
                return
            session["prompt"] = text
            cfg = _get_cfg()
            if not cfg:
                return
            _reset_steps()
            _set_busy(True)
            _set_badge(1, "res.st_running")
            keep_busy = False
            try:
                inv = await run.io_bound(llm.collect_inventory)
                session["inventory"] = inv
                provider = llm.get_provider(cfg)
                telemetry.ai("research_plan")
                plan = await run.io_bound(
                    llm.plan_research,
                    text,
                    provider,
                    inv,
                    lang(),
                    lambda: session["stop"],
                )
                cloud_ui.invalidate_quota()
                if bodies[1].is_deleted:
                    return
                session["plan"] = plan
                _render_step1(plan)
                if not plan.ok:
                    _set_badge(1, "res.st_blocked")
                    if not plan.unsupported and not bodies[1].is_deleted:
                        with bodies[1]:
                            notice(t("res.reject_note"), "warning", "block")
                    return
                _set_badge(1, "res.st_done")

                if plan.need_new_factor:
                    _set_badge(2, "res.st_running")
                    telemetry.ai("research_factor")
                    factor_res = await run.io_bound(
                        llm.build_factor,
                        plan,
                        provider,
                        lang(),
                    )
                    cloud_ui.invalidate_quota()
                    if bodies[2].is_deleted:
                        return
                    session["factor_res"] = factor_res
                    if not factor_res.ok:
                        _set_badge(2, "res.st_blocked")
                        _render_step2_compiled(factor_res)
                        return
                    _render_factor_confirm(factor_res)
                    return

                keep_busy = True
            except llm.Stopped:
                _set_badge(1, "res.st_blocked")
                if not err_box.is_deleted:
                    with err_box:
                        notice(t("res.stopped"), "info", "info")
                return
            except Exception as e:  # noqa: BLE001
                _set_badge(1, "res.st_blocked")
                if not err_box.is_deleted:
                    cloud_ui.handle_ai_error(e, err_box)
                return
            finally:
                if not keep_busy:
                    _set_busy(False)

            await _compile_and_run()

        def stop_research():
            session["stop"] = True
            stop_btn.disable()

        start_btn.on_click(start_research)
        stop_btn.on_click(stop_research)

        if pending_prompt:
            ui.timer(0.1, start_research, once=True)
        else:
            _restore_session()

        async def _load_topics():
            try:
                topics = await run.io_bound(llm.fetch_research_topics, 3.0)
            except Exception:  # noqa: BLE001
                return
            if not topics or topics_row.is_deleted:
                return
            zh = lang() == "zh"
            topics_row.clear()
            with topics_row:
                ui.label(t("res.topics_label")).classes("sq-muted text-xs")
                for tp in topics[:4]:
                    title = tp.get("title_zh" if zh else "title_en") or tp.get("title_zh") or ""
                    prompt = tp.get("prompt_zh" if zh else "prompt_en") or tp.get("prompt_zh") or ""
                    if not (title and prompt):
                        continue

                    def _use_topic(txt=prompt):
                        prompt_in.value = txt
                        session["prompt"] = txt

                    ui.button(title, on_click=_use_topic, color=None) \
                        .props("flat dense no-caps").classes("sq-ex-chip")
            topics_row.set_visibility(True)

        ui.timer(0.2, _load_topics, once=True)
