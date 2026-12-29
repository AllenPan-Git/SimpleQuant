"""选股页「选股回测」标签页，以及运行导出的选股脚本"""

import calendar
import subprocess
import sys
import time
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import pandas as pd
from nicegui import run, ui

from simplequant import telemetry
from simplequant import llm, strategies
from simplequant.engine import COST_PRESETS
from simplequant.engine.credibility import check_backtest, check_ml, check_phase
from simplequant.engine.phase import run_selection_phases, selection_cycle, phases
from simplequant.stocks import UNIVERSES, FACTORS, REBALANCE, WEIGHTING, DIVIDEND, DEFAULT_FILTERS, run_selection
from simplequant.stocks import ALLOCATION, allocation_mode, effective_max_single_pct
from simplequant.stocks import universe as U, factors_for
from simplequant.stocks import ml as ML
from simplequant.stocks.selection import (ic_history_short, skip_months, needs_fin, needs_risk, needs_div_factors,
                                          needs_industry, industry_filter_of, active_factor_filters, FIN_EXEMPT_RISK,
                                          MARKET_INDS, max_single_pct_of)
from simplequant.stocks.panel import STOCK_FILTERS, RISK_FILTERS
from simplequant.bonds.panel import CB_FILTERS, CB_DEFAULT_FILTERS
from simplequant.system import open_folder
from gui import state, history, support, run_log, cloud_ui, routes
from gui.common import t, p, lang
from gui.missing_data import stock_bar
from gui.components import (broker_settings, metric_tiles, metric_tile, dd_duration_tile,
                            period_breakdown_section, credibility_box, bench_label)
from gui.pages.stock_overview import picks_dialog
from gui.plan_io import import_button, export_selection_bytes, plan_filename, plan_check_notice, restore_broker
from simplequant import plan as plan_mod
from gui.widgets import section, df_table, fmt_table, plot, notice, hint
from ui.charts import equity_chart
from ui.shared import export_filename, num, orders_table, logs_table, with_ids
from .common import (DENSE, POS_DEFAULT, factor_label, kind_defaults, market_spec, reb_label, spec_panel,
                     spec_panel_start, switch_kind)
from .broker import broker_default, broker_key


# ================= 选股回测 =================
# 过滤条件分组：(SP 里的键, 条件表, 组名, 提示后缀)。值为 None = 不限，只为设了值的条件画一行
FILTER_GROUPS = {
    "stock": [("stockf", STOCK_FILTERS, "sp.filter_group_stock", "sp.stock_filter_note"),
              ("riskf", RISK_FILTERS, "sp.filter_group_risk", "sp.risk_filter_note")],
    "cb": [("cbf", CB_FILTERS, "cb.filter_group", None)],
}
# 「添加条件」时先填的建议值，用户再改
FILTER_SUGGEST = {
    "stockf": {"max_price": 50.0, "mcap_rank_min": 800.0, "mcap_rank_max": 1800.0, "min_mcap_pct": 10.0},
    "riskf": {"max_debt_ratio": 70.0, "min_current_ratio": 1.0, "min_cfo_np": 0.5},
    "cbf": {"max_price": 130.0, "min_amount": 1000.0, "min_remain_years": 0.5, "max_premium": 30.0,
            "max_call_days": 10.0},
}


def _available_industries(panel, extra=()) -> dict[str, str]:
    """可选的证监会行业字典 {原值: 显示名}（优先合并面板与本地行业表，未下载时保留已选值以免下拉框丢失）"""
    from gui import sel_panel
    vals = set()
    if panel is not None and not panel.industry.dropna().empty:
        vals.update(str(x).strip() for x in panel.industry.dropna().unique())
    try:
        vals.update(str(x).strip() for x in sel_panel.store().load_industry().dropna().unique())
    except Exception:  # noqa: BLE001
        pass
    vals.update(str(x).strip() for x in extra if str(x).strip())
    vals.discard("")
    return {s: (f"{s[:3]} · {s[3:]}" if s[:1].isalpha() and s[1:3].isdigit() else s) for s in sorted(vals)}


def _ff_error(ff: dict) -> str:
    lo, hi = ff.get("min"), ff.get("max")
    if ff.get("mode") == "pct":
        if (lo is not None and not (0.0 <= lo <= 100.0)) or (hi is not None and not (0.0 <= hi <= 100.0)):
            return t("sp.ff_err_pct")
    if lo is not None and hi is not None and lo > hi:
        return t("sp.ff_err_bounds")
    return ""


def filter_editor(SP, panel, changed):
    """过滤条件：设了值的条件各占一行（可删除），其余从「＋添加条件」菜单里加"""
    kind = panel.kind
    groups = FILTER_GROUPS.get(kind, [])
    mark_prefix = "cb_" if kind == "cb" else "sp_"
    ff_key = "cb_factorf" if kind == "cb" else "factorf"
    f_opts = {k: factor_label(k) for k in factors_for(kind)}
    box = ui.column().classes("w-full gap-1.5")

    def draw():
        box.clear()
        with box:
            ui.label(t("sp.filters")).classes("text-xs sq-muted")
            any_set = False
            # 1) 行业范围筛选（仅股票池）
            if kind == "stock" and SP.get("indf") is not None:
                any_set = True
                indf = SP["indf"]
                ind_opts = _available_industries(panel, indf.get("items") or ())
                with ui.row().classes("w-full items-center gap-2 wrap"):
                    def on_ind_mode(e, indf=indf):
                        indf["mode"] = e.value
                        changed()
                    ui.select({"exclude": t("sp.ind_exclude"), "include": t("sp.ind_include")},
                              value=indf.get("mode", "exclude"), on_change=on_ind_mode) \
                        .props(DENSE).classes("w-40").mark("sp_ind_mode")

                    def on_ind_items(e, indf=indf):
                        indf["items"] = list(e.value or [])
                        changed()
                    ui.select(ind_opts, label=t("sp.ind_pick"), value=list(indf.get("items") or []),
                              multiple=True, with_input=True, on_change=on_ind_items) \
                        .props(DENSE + " use-chips clearable").classes("grow min-w-[240px]").mark("sp_ind_items")
                    ui.icon("help_outline").classes("sq-muted cursor-help").tooltip(t("sp.ind_filter_help"))

                    def on_del_ind():
                        SP["indf"] = None
                        draw()
                        changed()
                    ui.button(icon="close", on_click=on_del_ind).props("flat round dense size=sm") \
                        .tooltip(t("sp.del_filter")).mark("sp_del_filter:industry")

            # 2) 固定数值筛选条件（价格/市值、财务排雷、可转债条件）
            for sk, table, _, note in groups:
                vals = SP[sk]
                for k, m in table.items():
                    if vals.get(k) is None:
                        continue
                    any_set = True
                    with ui.row().classes("items-center gap-2 no-wrap"):
                        ui.label(p(m["label"])).classes("text-sm w-64")

                        def on_val(e, vals=vals, k=k):
                            # 清空输入框 = 不限；这一行先留着，下次重画时消失（不在输入中途重画，免得丢焦点）
                            vals[k] = float(e.value) if e.value not in (None, "") else None
                            changed()
                        ui.number(value=vals[k], on_change=on_val).props("outlined dense").classes("w-32") \
                            .mark(f"{mark_prefix}{k}")
                        ui.icon("help_outline").classes("sq-muted cursor-help") \
                            .tooltip(p(m["help"]) + (t(note) if note else ""))

                        def on_del(vals=vals, sk=sk, k=k):
                            vals[k] = None
                            if sk == "riskf" and all(vals.get(rk) is None for rk in FIN_EXEMPT_RISK):
                                SP["risk_exempt_fin"] = False
                            draw()
                            changed()
                        ui.button(icon="close", on_click=on_del).props("flat round dense size=sm") \
                            .tooltip(t("sp.del_filter")).mark(f"sp_del_filter:{k}")
                # 金融行业排雷豁免开关：启用了资产负债率或流动比率限制时出现
                if kind == "stock" and sk == "riskf" and any(vals.get(rk) is not None for rk in FIN_EXEMPT_RISK):
                    with ui.row().classes("items-center gap-1 pl-1"):
                        def on_exempt(e):
                            SP["risk_exempt_fin"] = bool(e.value)
                            changed()
                        ui.checkbox(t("sp.risk_exempt_fin"), value=bool(SP.get("risk_exempt_fin")),
                                    on_change=on_exempt).props("dense").classes("text-sm") \
                            .mark("sp_risk_exempt_fin")
                        ui.icon("help_outline").classes("sq-muted cursor-help text-base") \
                            .tooltip(t("sp.risk_exempt_fin_help"))

            # 3) 通用因子区间筛选（支持内置因子与自定义因子，数值或截面百分位）
            ffs = SP.setdefault(ff_key, [])
            for i, ff in enumerate(ffs):
                any_set = True
                is_pct = ff.get("mode", "pct") == "pct"
                num_props = "outlined dense" + (" suffix=%" if is_pct else "")
                with ui.row().classes("w-full items-center gap-2 wrap"):
                    def on_ff_key(e, ff=ff):
                        if e.value:
                            ff["key"] = e.value
                            changed()
                    ui.select(f_opts, label=t("sp.ff_factor"), value=ff["key"], with_input=True,
                              on_change=on_ff_key).props(DENSE).classes("w-60").mark(f"sp_ff_key:{i}")

                    def on_ff_mode(e, ff=ff):
                        ff["mode"] = e.value
                        draw()
                        changed()
                    ui.select({"pct": t("sp.ff_mode_pct"), "value": t("sp.ff_mode_val")},
                              value=ff.get("mode", "pct"), on_change=on_ff_mode) \
                        .props(DENSE).classes("w-32").mark(f"sp_ff_mode:{i}")

                    if kind == "stock" and is_pct:
                        def on_ff_scope(e, ff=ff):
                            ff["scope"] = e.value
                            changed()
                        ui.select({"pool": t("sp.ff_scope_pool"), "industry": t("sp.ff_scope_ind")},
                                  value=ff.get("scope", "pool"), on_change=on_ff_scope) \
                            .props(DENSE).classes("w-32").mark(f"sp_ff_scope:{i}")

                    err_lbl = None

                    def on_ff_bound(side: str, val, ff=ff, get_err=lambda: err_lbl):
                        ff[side] = float(val) if val not in (None, "") else None
                        lbl = get_err()
                        if lbl is not None:
                            msg = _ff_error(ff)
                            lbl.text = msg
                            lbl.set_visibility(bool(msg))
                        changed()
                    ui.number(t("sp.ff_min"), value=ff.get("min"),
                              on_change=lambda e, fn=on_ff_bound: fn("min", e.value)) \
                        .props(num_props).classes("w-28").mark(f"sp_ff_min:{i}")
                    ui.label("～").classes("sq-muted text-sm")
                    ui.number(t("sp.ff_max"), value=ff.get("max"),
                              on_change=lambda e, fn=on_ff_bound: fn("max", e.value)) \
                        .props(num_props).classes("w-28").mark(f"sp_ff_max:{i}")
                    ui.icon("help_outline").classes("sq-muted cursor-help").tooltip(t("sp.ff_help"))

                    def on_del_ff(idx=i):
                        ffs.pop(idx)
                        draw()
                        changed()
                    ui.button(icon="close", on_click=on_del_ff).props("flat round dense size=sm") \
                        .tooltip(t("sp.del_filter")).mark(f"sp_del_ff:{i}")
                    init_err = _ff_error(ff)
                    err_lbl = ui.label(init_err).classes("text-negative text-xs").mark(f"sp_ff_err:{i}")
                    err_lbl.set_visibility(bool(init_err))

            if not any_set:
                ui.label(t("sp.filters_empty")).classes("sq-muted text-sm")

            missing = [(sk, gk, [(k, m) for k, m in table.items() if SP[sk].get(k) is None])
                       for sk, table, gk, _ in groups]
            missing = [g for g in missing if g[2]]
            with ui.button(t("sp.add_filter"), icon="add").props("flat no-caps dense color=primary") \
                    .classes("self-start").mark("sp_add_filter"):
                with ui.menu():
                    for i, (sk, gk, items) in enumerate(missing):
                        if i:
                            ui.separator()
                        ui.item_label(t(gk)).props("header").classes("text-xs sq-muted")
                        for k, m in items:
                            def on_add(sk=sk, k=k):
                                SP[sk][k] = FILTER_SUGGEST.get(sk, {}).get(k, 0.0)
                                draw()
                                changed()
                            ui.menu_item(p(m["label"]), on_click=on_add).mark(f"sp_add_filter:{k}")
                    if missing:
                        ui.separator()
                    ui.item_label(t("sp.filter_group_ext")).props("header").classes("text-xs sq-muted")
                    if kind == "stock" and SP.get("indf") is None:
                        def on_add_ind():
                            SP["indf"] = {"mode": "exclude", "items": []}
                            draw()
                            changed()
                        ui.menu_item(t("sp.add_ind_filter"), on_click=on_add_ind).mark("sp_add_filter:industry")

                    def on_add_ff():
                        default_fk = ("ret5" if "ret5" in f_opts else next(iter(f_opts))) if kind == "stock" \
                            else ("cb_stock_ret20" if "cb_stock_ret20" in f_opts else next(iter(f_opts)))
                        SP.setdefault(ff_key, []).append(
                            {"key": default_fk, "mode": "pct", "scope": "pool", "min": 10.0, "max": 90.0})
                        draw()
                        changed()
                    ui.menu_item(t("sp.add_factor_filter"), on_click=on_add_ff).mark("sp_add_filter:factor")
    draw()


def advanced_box(SP, open_key: str, mark: str, title: str, items: list[str]):
    """内层设置折叠区：标题后面用小字列出改过默认值的项；有改过的项时默认展开（导入方案后能看到）。
    返回 (折叠区, 更新标题小字的函数)"""
    exp = ui.expansion(value=bool(items) or bool(SP.get(open_key))).props("dense") \
        .classes("w-full sq-adv").mark(mark)
    with exp.add_slot("header"), ui.row().classes("items-center gap-2 no-wrap min-w-0 py-1"):
        ui.icon("tune").classes("sq-muted")
        ui.label(title).classes("whitespace-nowrap")
        summary = ui.label().classes("sq-muted text-xs ellipsis").mark(f"{mark}_summary")
    exp.on_value_change(lambda e: SP.__setitem__(open_key, bool(e.value)))

    def update(items: list[str]):
        summary.text = "· " + ("、" if lang() == "zh" else ", ").join(items) if items else ""
    update(items)
    return exp, update


def _months_text(months, lg: str) -> str:
    return ("、" if lg == "zh" else ", ").join(str(m) if lg == "zh" else calendar.month_abbr[m] for m in sorted(months))


def _adv_rule_items(SP, kind: str, lg: str) -> list[str]:
    """「选股与调仓」高级设置里改过默认值的项（默认值以 sp_state / kind_defaults 为准）"""
    d = kind_defaults(kind)
    out = []
    if SP.get("keep_n"):
        out.append(t("sp.chip_keep", m=int(SP["keep_n"])))
    if SP.get("skip"):
        out.append(t("sp.chip_skip", months=_months_text(SP["skip"], lg)))
    if int(SP["min_list"]) != d["min_list"]:
        out.append(t("sp.adv_min_days", n=int(SP["min_list"])))
    if int(SP["pos"]) != POS_DEFAULT:
        out.append(t("sp.adv_pos", v=int(SP["pos"])))
    if SP.get("allocation") == "rank":
        cap = max_single_pct_of(SP)
        out.append(t("sp.adv_alloc_rank_cap", cap=cap) if cap is not None else t("sp.adv_alloc_rank"))
    if kind == "stock" and SP.get("dividend", "reinvest") != d["dividend"]:
        out.append(t("sp.adv_dividend_cash"))
    return out


def _adv_factor_items(SP) -> list[str]:
    """「因子与权重」高级设置里打开了的中性化"""
    return [t(k) for k, on in (("sp.neutral_industry", SP["ni"]), ("sp.neutral_size", SP["ns"])) if on]


def current_spec(SP) -> dict:
    cb = U.kind(SP["universe"]) == "cb"
    filters = {"exclude_st": bool(SP["excl_st"]) and not cb, "min_list_days": int(SP["min_list"])}
    if cb:
        filters.update({k: SP["cbf"].get(k) for k in CB_FILTERS})
    else:                                   # 只写设了值的，没用排雷/价格/市值/行业条件的策略与原来一字不差
        filters.update({k: v for k, v in (SP.get("stockf") or {}).items() if v is not None})
        filters.update({k: v for k, v in (SP.get("riskf") or {}).items() if v is not None})
        indf = SP.get("indf")
        if isinstance(indf, dict) and indf.get("items"):
            items = [str(x).strip() for x in indf["items"] if str(x).strip()]
            if items:
                filters["industry"] = {"mode": "include" if indf.get("mode") == "include" else "exclude",
                                       "items": items}
        if SP.get("risk_exempt_fin") and any((SP.get("riskf") or {}).get(rk) is not None for rk in FIN_EXEMPT_RISK):
            filters["risk_exempt_fin"] = True
    ffs = []
    for ff in SP.get("cb_factorf" if cb else "factorf") or ():
        lo, hi = ff.get("min"), ff.get("max")
        if ff.get("key") and (lo is not None or hi is not None):
            mode = "value" if ff.get("mode") == "value" else "pct"
            item = {"key": ff["key"], "mode": mode}
            if mode == "pct" and not cb and ff.get("scope") == "industry":
                item["scope"] = "industry"
            if lo is not None:
                item["min"] = float(lo)
            if hi is not None:
                item["max"] = float(hi)
            ffs.append(item)
    if ffs:
        filters["factor_filters"] = ffs
    top_n = int(SP["top_n"])
    keep_n = int(SP["keep_n"]) if SP.get("keep_n") not in (None, "", 0) else 0
    allocation = {}
    if SP.get("allocation") == "rank":
        allocation["allocation"] = "rank"
        cap = max_single_pct_of(SP)
        if cap is not None:
            allocation["max_single_pct"] = cap
    return {"kind": "selection", "universe": SP["universe"],
            "factors": [dict(f) for f in SP["factors"]], "top_n": top_n,
            **({"keep_n": keep_n} if keep_n > top_n else {}),
            "rebalance": SP["reb"] if SP["reb"] != "n" else int(SP["reb_n"]),
            **({"skip_months": sorted(SP["skip"])} if SP.get("skip") else {}),
            **({"market": m} if (m := market_spec(SP)) else {}),
            **({"drawdown_stop": float(SP["dd_stop"])} if float(SP.get("dd_stop") or 0) > 0 else {}),
            "filters": filters,
            "position_pct": int(SP["pos"]), "weighting": SP["weighting"], "ic_lookback": int(SP["lookback"]),
            **allocation,
            **({"ml": {"model": SP["ml_model"], "window": int(SP["ml_window"]), **SP["ml_params"][SP["ml_model"]]}}
               if SP["weighting"] == "ml" else {}),
            "neutralize": {"industry": bool(SP["ni"]), "size": bool(SP["ns"])},
            **({"dividend": "cash"} if SP.get("dividend") == "cash" and not cb else {})}


def apply_spec(SP, spec: dict, name: str = ""):
    """把选股策略描述填进表单（载入已保存的策略、AI 生成的策略、滚动优化的最新参数都用它）"""
    old = U.kind(SP["universe"])
    SP["universe"] = spec.get("universe", SP["universe"])
    kind = U.kind(SP["universe"])
    switch_kind(SP, old, kind)
    usable = set(factors_for(kind))
    SP["factors"] = [{"key": f["key"], "weight": float(f.get("weight", 1)), "direction": int(f.get("direction", 1))}
                     for f in spec["factors"] if f["key"] in usable]   # 已删除的自定义因子跳过
    SP["top_n"] = int(spec["top_n"])
    keep_n = int(spec["keep_n"]) if spec.get("keep_n") not in (None, "", 0) else 0
    SP["keep_n"] = keep_n if keep_n > SP["top_n"] else None
    reb = spec.get("rebalance", "monthly")
    SP["reb"] = reb if reb in REBALANCE else "n"
    if reb not in REBALANCE:
        SP["reb_n"] = int(reb)
    SP["skip"] = skip_months(spec)
    SP["dd_stop"] = float(spec.get("drawdown_stop") or 0)
    market = spec.get("market") or {}
    SP["market"] = with_ids({"buy": market.get("buy") or {"logic": "all", "conditions": []},
                             "sell": market.get("sell") or {"logic": "any", "conditions": []}})
    flt = {**(CB_DEFAULT_FILTERS if kind == "cb" else DEFAULT_FILTERS), **(spec.get("filters") or {})}
    SP["excl_st"], SP["min_list"] = bool(flt["exclude_st"]), int(flt["min_list_days"])
    ffs = [ff for ff in active_factor_filters(flt) if ff["key"] in usable]
    if kind == "cb":
        SP["cbf"] = {k: flt.get(k) for k in CB_FILTERS}
        SP["cb_factorf"] = ffs
    else:
        SP["stockf"] = {k: flt.get(k) for k in STOCK_FILTERS}
        SP["riskf"] = {k: flt.get(k) for k in RISK_FILTERS}
        ind_flt = industry_filter_of(flt)
        SP["indf"] = {"mode": ind_flt[0], "items": list(ind_flt[1])} if ind_flt else None
        SP["risk_exempt_fin"] = bool(flt.get("risk_exempt_fin"))
        SP["factorf"] = ffs
    SP["pos"] = int(spec.get("position_pct", POS_DEFAULT))
    SP["allocation"] = allocation_mode(spec)
    SP["max_single_pct"] = max_single_pct_of(spec)
    SP["weighting"] = spec.get("weighting", "manual")
    SP["lookback"] = int(spec.get("ic_lookback", 252))
    if spec.get("weighting") == "ml" and spec.get("ml"):     # AI 生成的策略不带模型设置：沿用表单里的
        cfg = ML.config(spec)
        SP["ml_model"], SP["ml_window"] = cfg["model"], cfg["window"]
        SP["ml_params"][cfg["model"]] = {k: v for k, v in cfg.items() if k not in ("model", "window")}
    neutral = spec.get("neutralize") or {}
    SP["ni"], SP["ns"] = bool(neutral.get("industry")), bool(neutral.get("size"))
    SP["dividend"] = spec.get("dividend", "reinvest")
    SP["name"] = name


def _backtest(SP, ctx):
    box = ui.column().classes("w-full gap-4")

    def rebuild():
        """表单整体换了内容（载入策略 / AI / 滚动优化结果）；股票池变了要重新载入面板"""
        if SP["universe"] != state.STATE.get("sp_panel_key", (None,))[0]:
            ctx.reload_all()
            return
        box.clear()
        with box:
            _backtest_form(SP, ctx, rebuild)
    ctx.rebuild_bt = rebuild
    with box:
        _backtest_form(SP, ctx, rebuild)


def _backtest_form(SP, ctx, rebuild):
    lg = lang()
    panel = ctx.panel

    # ---- 顶行：设置折叠区（标题行是一行摘要标签）+ 右侧操作按钮（表单很长，按钮吸顶） ----
    # 没有结果时总是展开；有结果时沿用上次的展开 / 收起（SP["setup_open"]，回测成功后收起）
    with ui.row().classes("sq-setup-row sq-setup-sticky w-full items-start gap-3 no-wrap") as setup_row:
        setup = ui.expansion(value=SP.get("setup_open", True) if SP.get("result") else True) \
            .classes("grow min-w-0 sq-setup").mark("sp_setup")
        with setup.add_slot("header"):
            chips = ui.row().classes("sq-chip-row sq-chip-row-wrap w-full items-stretch gap-0")
        with ui.column().classes("sq-setup-actions gap-2 pt-2"):
            with ui.element("div").classes("sq-setup-btns"):
                run_btn = ui.button(t("bt.run"), icon="play_arrow", on_click=lambda: do_run()) \
                    .props("unelevated no-caps").mark("sp_run")
                with ui.button(t("exp.menu"), icon="ios_share").props("outline no-caps") as exp_btn:
                    exp_menu = ui.menu()
                exp_menu.on("before-show", lambda: build_export_menu())
                import_button()
            running = ui.row().classes("items-center gap-2 no-wrap")
            with running:
                ui.spinner(size="sm")
                ui.label(t("sp.running")).classes("sq-muted text-sm")
            running.set_visibility(False)

    ctx.setup = setup

    def on_setup(e):
        SP["setup_open"] = bool(e.value)
        draw_chips()
    setup.on_value_change(on_setup)

    with setup, ui.column().classes("w-full gap-4 pt-3"):
        # ---- 用一句话描述（AI） ----
        cfg = llm.load_config() or llm.LLMConfig()
        ready = bool(cfg and cfg.ready)
        with ui.expansion(t("sp.ai"), icon="auto_awesome", value=bool(SP.get("ai"))).classes("w-full q-card"):
            if not ready:
                with ui.row().classes("w-full items-center gap-3 no-wrap"):
                    notice(t("ai.need_config"), "key")
                    ui.button(t("nav.go_settings"), on_click=lambda: ui.navigate.to("/settings")) \
                        .props("flat no-caps dense color=primary icon-right=arrow_forward")
            def placeholder():
                return t("sp.ai_base_placeholder") if SP["ai_base"] else t("sp.ai_placeholder")
            ai_text = ui.textarea(t("ai.describe"), value=SP["ai_text"], placeholder=placeholder()) \
                .props("outlined autogrow").classes("w-full").mark("sp_ai_text")

            def on_base(e):
                SP["ai_base"] = bool(e.value)
                ai_text.props(f'placeholder="{placeholder()}"')

            ai_err = ui.column().classes("w-full")

            async def ai_go():
                SP["ai_text"] = ai_text.value or ""
                c = llm.load_config() or llm.LLMConfig()
                if not (c and c.ready):
                    return
                ai_err.clear()
                ai_btn.disable()
                telemetry.ai("selection")
                try:
                    SP["ai"] = await run.io_bound(llm.translate_selection, SP["ai_text"], llm.get_provider(c), lg,
                                                  base=current_spec(SP) if SP["ai_base"] else None)
                    cloud_ui.invalidate_quota()
                except Exception as e:  # noqa: BLE001
                    SP["ai"] = None
                    cloud_ui.handle_ai_error(e, ai_err)
                finally:
                    if not ai_btn.is_deleted:
                        ai_btn.enable()
                ai_result.refresh()
            with ui.row().classes("items-center gap-4"):
                ai_btn = ui.button(t("ai.generate"), icon="auto_awesome", on_click=ai_go).props("outline no-caps") \
                    .mark("sp_ai_go")
                ui.checkbox(t("sp.ai_base"), value=SP["ai_base"], on_change=on_base).tooltip(t("sp.ai_base_help")) \
                    .mark("sp_ai_base")
            ai_btn.set_enabled(ready and bool(SP["ai_text"].strip()))
            ai_text.on_value_change(lambda e: ai_btn.set_enabled(ready and bool((e.value or "").strip())))

            @ui.refreshable
            def ai_result():
                res = SP.get("ai")
                if not res:
                    return
                notice(res.understood or "—", "psychology")
                if res.unsupported:
                    notice(t("ai.unsupported") + "\n\n" + "\n".join(f"- {u}" for u in res.unsupported), "block",
                           "warning")
                for e in res.errors:
                    notice(e, "error", "error")
                if res.ok:
                    ui.label(strategies.describe(res.spec, lg)).classes("sq-code w-full")

                    def apply_ai():
                        apply_spec(SP, res.spec, res.name)
                        rebuild()
                    ui.button(t("sp.ai_apply"), icon="check", on_click=apply_ai).props("unelevated no-caps") \
                        .classes("self-start").mark("sp_ai_apply")
            ai_result()

        saved = {n: s for n, s in strategies.list_strategies().items() if s.get("kind") == "selection"}
        if saved:
            with ui.row().classes("w-full items-end gap-3"):
                pick_saved = ui.select(list(saved), label=t("sp.load_saved"), value=next(iter(saved))) \
                    .props(DENSE).classes("grow")

                def load_saved():
                    name = pick_saved.value
                    apply_spec(SP, saved[name], name)
                    broker = strategies.strategy_brokers().get(name)
                    if broker:                      # 较早保存的策略没记资金与费率：保持当前设置
                        kind = U.kind(SP["universe"])
                        restore_broker(broker_key(kind), {"broker": broker}, broker_default(kind))
                    rebuild()
                ui.button(t("strat.load"), on_click=load_saved).props("outline no-caps").mark("sp_load_saved")

        # ---- 因子 ----
        with section(t("sp.factor_setup"), "functions"):
            def on_factors(e):
                keys = list(e.value or [])
                old = {f["key"]: f for f in SP["factors"]}
                SP["factors"] = [old.get(k) or {"key": k, "weight": 1.0, "direction": FACTORS[k]["direction"]}
                                 for k in keys]
                factor_rows.refresh()
                changed()
            allowed = set(factors_for(panel.kind))
            SP["factors"] = [f for f in SP["factors"] if f.get("key") in allowed]
            ui.select({k: factor_label(k) for k in factors_for(panel.kind)}, label=t("sp.pick_factors"),
                      value=[f["key"] for f in SP["factors"]], multiple=True, with_input=True, on_change=on_factors) \
                .props(DENSE + " use-chips").classes("w-full").mark("sp_factors")
            fin_warn = ui.column().classes("w-full")
            warn_shown = {}                  # 新版：上次画的缺数据提示条（种类没变时不重画）
            with ui.row().classes("w-full items-center gap-4"):
                def on_weighting(e):
                    SP["weighting"] = e.value
                    lookback.set_enabled(e.value in ("ic", "icir"))
                    ml_box.set_visibility(e.value == "ml")
                    factor_note.text = note_text()
                    changed()
                with ui.column().classes("gap-0"):
                    ui.label(t("sp.weighting")).classes("text-xs sq-muted").tooltip(t("sp.weighting_help"))
                    ui.radio({w: p(WEIGHTING[w]) for w in WEIGHTING}, value=SP["weighting"], on_change=on_weighting) \
                        .props("inline dense").mark("sp_weighting")
                lookback = ui.number(t("sp.lookback"), value=SP["lookback"], min=60, max=1000, step=21, precision=0,
                                     on_change=lambda e: set_sp("lookback", e.value, int)) \
                    .props("outlined dense").classes("w-36").tooltip(t("sp.lookback_help"))
                lookback.set_enabled(SP["weighting"] in ("ic", "icir"))
            ml_box = ui.column().classes("w-full gap-1").mark("sp_ml_box")
            with ml_box:
                _ml_form(SP, lambda: changed())
            ml_box.set_visibility(SP["weighting"] == "ml")

            @ui.refreshable
            def factor_rows():
                for f in SP["factors"]:
                    with ui.row().classes("w-full items-center gap-4 no-wrap"):
                        ui.label(factor_label(f["key"])).classes("grow font-medium")

                        def on_w(e, f=f):
                            if e.value is not None:
                                f["weight"] = float(e.value)
                                changed()

                        def on_d(e, f=f):
                            f["direction"] = int(e.value)
                            changed()
                        ui.number(t("sp.weight"), value=f["weight"], min=0, max=10, step=0.5, on_change=on_w) \
                            .props("outlined dense").classes("w-28")
                        ui.toggle({1: t("sel.dir_up"), -1: t("sel.dir_down")}, value=int(f["direction"]),
                                  on_change=on_d).props("dense no-caps unelevated toggle-color=primary")
                        # 因子研究在因子实验室（另一页）
                        ui.button(icon="science", on_click=lambda k=f["key"]: to_lab(k)) \
                            .props("flat round dense size=sm").classes("sq-muted") \
                            .tooltip(t("sp.to_lab")).mark(f"sp_to_lab:{f['key']}")
            factor_rows()

            def to_lab(k):
                """去因子实验室检验这个因子：打开因子研究并选好它"""
                SP["res"]["fkey"] = k
                state.STATE["lab_tab"] = "res"
                ui.navigate.to("/factors")

            def note_text():
                if SP["weighting"] == "ml":
                    return t("sp.ml_note")
                return t("sp.factor_note") + ("" if SP["weighting"] == "manual" else " " + t("sp.ic_fallback_note"))
            factor_note = ui.label(note_text()).classes("sq-muted text-xs")
            factor_adv, factor_adv_update = advanced_box(SP, "factor_adv_open", "sp_factor_advanced",
                                                         t("sp.factor_processing"), _adv_factor_items(SP))
            with factor_adv, ui.row().classes("items-center gap-6 pb-2"):
                ni = ui.switch(t("sp.neutral_industry"), value=SP["ni"], on_change=lambda e: set_sp("ni", e.value)) \
                    .tooltip(t("sp.neutral_industry_help")).mark("sp_ni")
                ni.set_enabled(not panel.industry.dropna().empty)
                ns = ui.switch(t("sp.neutral_size"), value=SP["ns"], on_change=lambda e: set_sp("ns", e.value)) \
                    .tooltip(t("cb.neutral_size_help") if panel.kind == "cb" else t("sp.neutral_size_help"))
                ns.set_enabled(panel.has_fin or panel.kind == "cb")

        # ---- 选股规则 ----
        with section(t("sp.rules"), "filter_alt"):
            with ui.row().classes("w-full items-center gap-4"):
                ui.number(t("cb.top_n" if panel.kind == "cb" else "sp.top_n"), value=SP["top_n"], min=1, max=100, step=1, precision=0,
                          on_change=lambda e: set_sp("top_n", e.value, int)).props("outlined dense").classes("w-32") \
                    .mark("sp_top_n")

                def on_reb(e):
                    SP["reb"] = e.value
                    reb_n.set_enabled(e.value == "n")
                    changed()
                ui.select({**{r: p(REBALANCE[r]) for r in REBALANCE}, "n": t("sp.every_n")}, label=t("sp.rebalance"),
                          value=SP["reb"], on_change=on_reb).props(DENSE).classes("w-40")
                reb_n = ui.number(t("sp.every_n_days"), value=SP["reb_n"], min=1, max=250, precision=0,
                                  on_change=lambda e: set_sp("reb_n", e.value, int)).props("outlined dense").classes("w-36")
                reb_n.set_enabled(SP["reb"] == "n")
                if panel.kind == "stock":
                    ui.switch(t("sp.exclude_st"), value=SP["excl_st"], on_change=lambda e: set_sp("excl_st", e.value))
            filter_editor(SP, panel, lambda: changed())
            if panel.kind == "cb":
                ui.label(t("cb.coupon_note")).classes("sq-muted text-sm")

            rules_title = t("sp.holdings_settings" if panel.kind == "cb" else "sp.holdings_dividend_settings")
            rules_adv, rules_adv_update = advanced_box(SP, "rules_adv_open", "sp_advanced",
                                                       rules_title, _adv_rule_items(SP, panel.kind, lg))
            with rules_adv, ui.column().classes("w-full gap-3 pb-2"):
                with ui.row().classes("w-full items-center gap-4"):
                    def on_keep(e):
                        SP["keep_n"] = int(e.value) if e.value not in (None, "") else None
                        changed()
                    ui.number(t("sp.keep_n"), value=SP.get("keep_n"), min=1, max=200, step=1, precision=0,
                              on_change=on_keep).props("outlined dense clearable").classes("w-36") \
                        .tooltip(t("sp.keep_n_help")).mark("sp_keep_n")
                    ui.select({m: t("sp.month", m=m) for m in range(1, 13)}, label=t("sp.skip_months"), multiple=True,
                              value=SP.get("skip", []), on_change=lambda e: set_sp("skip", sorted(e.value or []))) \
                        .props(DENSE + " use-chips clearable").classes("w-56").tooltip(t("sp.skip_months_help")) \
                        .mark("sp_skip")
                    ui.number(t("sp.min_days"), value=SP["min_list"], min=0, max=2000, step=50, precision=0,
                              on_change=lambda e: set_sp("min_list", e.value, int)).props("outlined dense") \
                        .classes("w-36").tooltip(t("sp.min_days_help"))
                with ui.row().classes("w-full items-center gap-8"):
                    with ui.column().classes("gap-0 w-64"):
                        with ui.row().classes("w-full justify-between"):
                            ui.label(t("strat.position")).classes("text-xs sq-muted")
                            pos_lbl = ui.label(f"{SP['pos']}%").classes("sq-num text-xs text-primary")

                        def on_pos(e):
                            pos_lbl.text = f"{int(e.value)}%"
                            set_sp("pos", e.value, int)
                        ui.slider(min=10, max=100, step=5, value=SP["pos"], on_change=on_pos)
                    with ui.row().classes("items-center gap-4") as div_row:
                        with ui.column().classes("gap-0"):
                            ui.label(t("sp.dividend")).classes("text-xs sq-muted").tooltip(t("sp.dividend_help"))
                            div_radio = ui.radio({k: p(v) for k, v in DIVIDEND.items()},
                                                 value=SP.get("dividend", "reinvest"),
                                                 on_change=lambda e: set_sp("dividend", e.value)) \
                                .props("inline dense").mark("sp_dividend")
                            div_radio.tooltip(t("sp.dividend_help"))
                    div_row.set_visibility(panel.kind == "stock")
                with ui.row().classes("w-full items-center gap-4"):
                    with ui.column().classes("gap-0"):
                        ui.label(t("sp.allocation")).classes("text-xs sq-muted").tooltip(t("sp.allocation_help"))
                        ui.radio({k: p(v) for k, v in ALLOCATION.items()}, value=SP["allocation"],
                                 on_change=lambda e: set_sp("allocation", e.value)) \
                            .props("inline dense").tooltip(t("sp.allocation_help")).mark("sp_allocation")

                    def on_max_single_pct(e):
                        SP["max_single_pct"] = float(e.value) if e.value else None
                        changed()

                    max_single_pct_input = ui.number(
                        t("sp.max_single_pct"), value=SP["max_single_pct"], min=0, max=100, step=0.1,
                        on_change=on_max_single_pct,
                    ).props("outlined dense clearable stack-label").classes("w-48") \
                        .tooltip(t("sp.max_single_pct_help")).mark("sp_max_single_pct")
                div_warn = ui.column()

        # ---- 大盘条件 ----
        from gui.pages.strategy import side_editor      # 与择时策略页共用条件积木

        def dd_stop_editor(SP, on_changed):
            box = ui.column().classes("w-full gap-3")

            def draw():
                box.clear()
                val = float(SP.get("dd_stop") or 0)
                with box:
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.row().classes("items-center gap-2"):
                            with ui.element("div").classes("sq-icon-chip"):
                                ui.icon("shield")
                            ui.label(t("sp.dd_stop_title")).classes("text-lg font-semibold")

                    if val > 0:
                        with ui.card().classes("w-full p-3").props("flat"):
                            with ui.row().classes("w-full items-center justify-between gap-3"):
                                with ui.row().classes("items-center gap-2"):
                                    ui.label(t("sp.dd_stop_cond_prefix")).classes("text-sm")
                                    def on_val(e):
                                        if e.value is not None:
                                            SP["dd_stop"] = max(0.0, float(e.value))
                                            on_changed()
                                    ui.number(value=val, min=1, max=90, step=1,
                                              on_change=on_val) \
                                        .props("outlined dense suffix=%").classes("w-28").mark("sp_dd_stop")
                                    ui.label(t("sp.dd_stop_cond_suffix")).classes("text-sm")
                                def on_del():
                                    SP["dd_stop"] = 0
                                    draw()
                                    on_changed()
                                ui.button(icon="delete", on_click=on_del) \
                                    .props("flat round dense color=negative").tooltip(t("sp.dd_stop_del")).mark("del:dd_stop")
                        ui.label(t("sp.dd_stop_help")).classes("sq-muted text-sm")
                    else:
                        ui.label(t("sp.dd_stop_empty")).classes("sq-muted text-sm")
                        def on_add():
                            SP["dd_stop"] = 15
                            draw()
                            on_changed()
                        ui.button(t("sp.dd_stop_add"), icon="add", on_click=on_add) \
                            .props("flat no-caps dense color=primary").mark("add:dd_stop")

            draw()

        with section(t("sp.market"), "show_chart"):
            index_name = t(f"sp.market_index_{SP['universe']}") if SP["universe"] in ("all", "cb") \
                else p(UNIVERSES[SP["universe"]]["label"])
            hint(t("sp.market_help_short", index=index_name), t("sp.market_help", index=index_name), mark="sp_market_hint")
            with ui.card().classes("w-full gap-3"):
                side_editor(SP, "sell", t("sp.market_out"), "trending_down", lambda: changed(), options=MARKET_INDS,
                            empty_text=t("sp.market_out_empty"), key="market")
            with ui.card().classes("w-full gap-3"):
                dd_stop_editor(SP, lambda: changed())
            with ui.card().classes("w-full gap-3"):
                side_editor(SP, "buy", t("sp.market_back"), "trending_up", lambda: changed(), options=MARKET_INDS,
                            empty_text=t("sp.market_back_empty"), key="market")

        make_broker = broker_settings(broker_key(panel.kind), default_preset="bond" if panel.kind == "cb" else "stock",
                                      default_cash=1_000_000, show_t1=False, show_contribution=True,
                                      contribution_help="sp.contribution_help", on_change=lambda: draw_chips())

        # ---- 策略预览、名称与保存（与择时回测页一样放在设置区最下面） ----
        preview = ui.label().classes("sq-code w-full")
        with ui.row().classes("w-full items-end gap-3"):
            ui.input(t("strat.name"), value=SP["name"], placeholder=t("sp.name_ph"),
                     on_change=lambda e: set_sp("name", e.value or "")).props("outlined dense").classes("grow") \
                .mark("sp_name")
            save_btn = ui.button(t("strat.save"), icon="save", on_click=lambda: save()).props("outline no-caps") \
                .mark("sp_save")

    def draw_chips():
        """设置区的标题行：因子 · 持有 · 调仓 · 条件 · 资金与费率（点任一处展开设置区）"""
        chips.clear()
        with chips:
            for k, label, v in _chip_items(SP, panel.kind, lg):
                with ui.element("div").classes("sq-chip").mark(f"sp_chip:{k}"):
                    ui.label(label).classes("k")
                    ui.label(v).classes("v")
            ui.space()
            ui.label(t("bt.edit_setup")).classes("sq-muted text-xs self-center pr-2 whitespace-nowrap")
        ctx.changed()

    def set_sp(k, v, cast=None):
        if v is None:
            return
        SP[k] = cast(v) if cast else v
        changed()

    def changed():
        spec = current_spec(SP)
        preview.text = strategies.describe(spec, lg)
        auto_cap = effective_max_single_pct(SP["pos"], SP["top_n"])
        placeholder = t("sp.max_single_pct_auto", cap=auto_cap)
        max_single_pct_input.props(f'placeholder="{placeholder}"')
        max_single_pct_input.set_visibility(SP["allocation"] == "rank")
        ff_list = SP.get("cb_factorf" if panel.kind == "cb" else "factorf") or []
        valid_ff = not any(_ff_error(ff) for ff in ff_list)
        has = bool(SP["factors"]) and valid_ff
        save_btn.set_enabled(has and bool(SP["name"].strip()))
        run_btn.set_enabled(has)
        exp_btn.set_enabled(has)
        need_fin_ = not panel.has_fin and needs_fin(spec)
        need_div_ = not panel.div_codes and needs_div_factors(spec)
        need_risk_ = panel.kind == "stock" and not panel.has_risk and needs_risk(spec)
        need_ind_ = (panel.kind == "stock" and panel.industry.dropna().empty
                     and needs_industry(spec) and not need_fin_)
        need_cash_ = SP.get("dividend") == "cash" and not panel.div_codes and panel.kind == "stock"
        if panel.kind == "stock" and ctx.lo is not None:
            # 缺什么就地下载（gui/missing_data.py）；缺的种类没变时不重画，下载中的提示条不被冲掉
            want = ([("fin", "factor")] * need_fin_ + [("div", "factor")] * need_div_
                    + [("risk", "screen")] * need_risk_ + [("industry", "screen")] * need_ind_, need_cash_)
            if want != warn_shown.get("want"):
                warn_shown["want"] = want
                fin_warn.clear()
                with fin_warn:
                    for part, reason in want[0]:
                        stock_bar(part, SP["universe"], ctx.lo.year - 1, reason, on_done=ctx.reload_all)
                div_warn.clear()
                if need_cash_:
                    with div_warn:
                        stock_bar("div", SP["universe"], ctx.lo.year - 1, "cash", on_done=ctx.reload_all)
        else:
            fin_warn.clear()
            if need_fin_:
                with fin_warn:
                    notice(t("sp.need_fin"), "warning", "warning")
            if need_div_:
                with fin_warn:
                    notice(t("sp.need_div_factor"), "warning", "warning")
            if need_risk_:
                with fin_warn:
                    notice(t("sp.need_risk"), "warning", "warning")
            if need_ind_:
                with fin_warn:
                    notice(t("sp.need_industry"), "warning", "warning")
            div_warn.clear()
            if need_cash_:
                with div_warn:
                    notice(t("sp.need_div"), "warning", "warning")
        rules_adv_update(_adv_rule_items(SP, panel.kind, lg))
        factor_adv_update(_adv_factor_items(SP))
        draw_chips()

    def save():
        strategies.save_strategy(SP["name"].strip(), {**current_spec(SP), "broker": asdict(make_broker())})
        ui.notify(t("strat.saved", name=SP["name"].strip()), type="positive")
        ctx.changed()

    async def do_run():
        if running.visible:
            return
        spec, broker = deepcopy(current_spec(SP)), make_broker()
        start, end = ctx.start, ctx.end
        title = SP["name"].strip() or t("sel.kind")
        money = next(v for k, _, v in _chip_items(SP, panel.kind, lg) if k == "broker")
        request = SP["run_request"] = object()
        plan_ctx = SP.pop("autorun", None)         # 刚导入的方案：回测后与其中记录的结果核对
        run_btn.disable()
        running.set_visibility(True)
        ok = False
        try:
            t0 = time.time()
            run_panel, ps = await spec_panel(SP, ctx, spec)
            res = await run.io_bound(run_selection, run_panel, spec, broker, start=start)
            if SP.get("run_request") is not request:
                return
            SP["result"] = (res, spec, time.time() - t0)
            SP["explanation"] = None
            SP["result_range"] = (start, end, ps)
            SP["result_broker"] = broker
            SP["result_panel"] = run_panel          # 调仓日检验要用同一份面板重跑
            SP["plan_check"] = (plan_mod.compare(plan_ctx.get("result"), res.metrics), plan_ctx) if plan_ctx else None
            uni = p(UNIVERSES[spec["universe"]]["label"])
            entry = history.add("sel", title, f"{uni} · {start} ~ {end}", res.metrics,
                        restore={"spec": spec, "range": [start, end], "warmup_start": ps, "broker": asdict(broker)},
                        data=uni, strategy=title,
                        verify={"credibility": True, "phase": False, "walkforward": False})   # 之后做了检验再补记
            SP["history_id"], SP["result_name"] = entry["id"], title
            SP.pop("history_notice", None)
            # 报告顶部「与上次相比」（区间、资金不在 spec 里，另记）
            SP["run_no"] = run_log.record("sel", title, spec, res.metrics,
                                          {"range": f"{start} ~ {end}", "broker": money})
            if not setup.is_deleted:
                support.after_run()
            ok = True
        except Exception as ex:  # noqa: BLE001
            if SP.get("run_request") is request:
                SP["result"] = None
                if not setup.is_deleted:
                    ui.notify(t("bt.failed", e=ex), type="negative", multi_line=True)
        finally:
            if not setup.is_deleted:
                run_btn.enable()
                running.set_visibility(False)
        if setup.is_deleted:                # 回测期间表单被重画（换了股票池 / 载入了策略）
            return
        ctx.changed()
        if ctx.on_history:
            ctx.on_history()
        setup.value = not ok                # 成功：收起设置看结果；出错：展开，方便改设置
        results.refresh()
        build_export_menu()                 # 导出方案时附带刚得到的结果
        if ok:      # 等折叠动画（0.3 秒）结束；摘要条不在视野上半部分时滚过去：摘要条在顶部，结果紧接在下面
            ui.run_javascript(f"""setTimeout(() => {{
                const el = getHtmlElement({setup_row.id});
                if (!el) return;
                const top = el.getBoundingClientRect().top;
                if (top < 0 || top > window.innerHeight * 0.5) el.scrollIntoView({{behavior: 'smooth', block: 'start'}});
            }}, 400)""")

    def build_export_menu():
        """每次打开菜单时按当前设置生成（刚跑完的回测名单才能写进文件）"""
        from simplequant.paths import PROJECT_DIR, FROZEN
        from simplequant.export import selection_script, selection_platform_script, encode_script, PLATFORMS
        spec, broker = current_spec(SP), make_broker()
        title = SP["name"].strip() or t("sel.kind")
        stem = export_filename(title)[:-3]
        res = SP.get("result")
        panel_start = spec_panel_start(SP, ctx, spec)
        same = res and res[1] == spec and SP.get("result_range") == (ctx.start, ctx.end, panel_start)
        expected = res[0].schedule.picks if same and res[0].schedule else None
        exp_menu.clear()

        def export_plan():
            """当前设置刚回测过（策略、区间、资金都没改）时附带结果，导入方回测后核对"""
            result = res[0].metrics if same and SP.get("result_broker") == broker else None
            try:
                data = export_selection_bytes(title, spec, ctx.start, ctx.end, panel_start, broker, result)
            except plan_mod.PlanError as e:
                ui.notify(t(e.key, **e.kw), type="warning")
                return
            ui.download.content(data, plan_filename(title), "application/json")
            if result is None:
                ui.notify(t("plan.exported_no_result"), multi_line=True)
        with exp_menu, ui.column().classes("gap-1 p-2 w-[380px]"):
            ui.button(t("plan.export"), icon="description", on_click=export_plan) \
                .props("flat no-caps align=left").classes("w-full").tooltip(t("plan.export_help_sel")) \
                .mark("sp_exp_plan")
            ui.separator()
            ui.button(t("exp.button"), icon="code", on_click=lambda: ui.download.content(
                selection_script(spec, asdict(broker), ctx.start, str(PROJECT_DIR), title=title, lang=lg,
                                 exe=sys.executable if FROZEN else None),
                f"{stem}.py", "text/x-python")).props("flat no-caps align=left").classes("w-full") \
                .tooltip(t("exp.help_selection"))
            ui.button(t("exp.run_script"), icon="play_circle", on_click=run_script_dialog) \
                .props("flat no-caps align=left").classes("w-full").tooltip(t("exp.run_script_help")) \
                .mark("sp_run_script")
            ui.separator()
            ui.label(t("exp.sel_platform_note")).classes("sq-muted text-xs px-2")
            if expected is None:
                ui.label(t("exp.sel_need_run")).classes("text-warning text-xs px-2")
            follow = ui.switch(t("exp.sel_follow"), value=SP["follow"] and expected is not None) \
                .tooltip(t("exp.sel_follow_help")).mark("sp_exp_follow")
            follow.set_enabled(expected is not None)
            follow.on_value_change(lambda e: SP.__setitem__("follow", e.value))
            for key, meta in PLATFORMS.items():
                def make(key=key):
                    code = selection_platform_script(key, spec, asdict(broker), ctx.start, ctx.end, panel_start,
                                                     expected=expected, follow=follow.value and expected is not None,
                                                     title=title, lang=lg)
                    return encode_script(code, key)
                try:
                    make()
                    why = None
                except ValueError as e:
                    why = str(e)
                b = ui.button(p(meta["label"]), icon="upload_file",
                              on_click=lambda make=make, key=key: ui.download.content(
                                  make(), f"{stem}_{key}.py", "text/x-python")) \
                    .props("flat no-caps align=left").classes("w-full").mark(f"sp_exp_{key}")
                b.tooltip(why or t(f"exp.help_{key}"))
                if why:
                    b.disable()
                    ui.label(why).classes("text-warning text-xs px-2")

    changed()
    build_export_menu()

    @ui.refreshable
    def results():
        if SP.get("result"):
            _selection_results(SP, ctx, top=lambda: run_log.compare("sel", SP.get("run_no")))
    results()
    if SP.get("autorun") and SP["factors"]:          # 导入方案后自动回测一次
        ui.timer(0.1, do_run, once=True)


def _chip_items(SP, kind: str, lg: str) -> list[tuple[str, str, str]]:
    """设置摘要：[(marker 后缀, 标签, 值)]——因子 · 持有 · 调仓 · 条件 · 资金与费率"""
    sep = "、" if lg == "zh" else ", "
    fs = SP["factors"]
    factors = sep.join(p(FACTORS[f["key"]]["label"]) for f in fs) if len(fs) <= 2 \
        else t("sp.chip_n_factors", n=len(fs))

    hold = t("sp.chip_top", n=int(SP["top_n"]))
    if SP.get("keep_n") and int(SP["keep_n"]) > int(SP["top_n"]):
        hold += " · " + t("sp.chip_keep", m=int(SP["keep_n"]))

    reb = reb_label(SP["reb"] if SP["reb"] != "n" else int(SP["reb_n"]))
    if SP.get("skip"):
        reb += " · " + t("sp.chip_skip", months=_months_text(SP["skip"], lg))

    # 条件：设了值的过滤条件 + 实际生效的大盘条件 + 回撤停手（排除 ST、上市天数是常设项，不计）
    if kind == "cb":
        n_filters = sum(SP["cbf"].get(k) is not None for k in CB_FILTERS) + sum(
            ff.get("min") is not None or ff.get("max") is not None for ff in (SP.get("cb_factorf") or []))
    else:
        n_filters = (sum(v is not None for d in (SP.get("stockf") or {}, SP.get("riskf") or {}) for v in d.values())
                     + (1 if (SP.get("indf") or {}).get("items") else 0)
                     + sum(ff.get("min") is not None or ff.get("max") is not None for ff in (SP.get("factorf") or [])))
    market = market_spec(SP) or {}
    n_market = sum(len((market.get(s) or {}).get("conditions") or []) for s in ("sell", "buy"))
    dd = float(SP.get("dd_stop") or 0)
    parts = []
    if n_filters:
        parts.append(t("sp.chip_filters", n=n_filters))
    if n_market:
        parts.append(t("sp.chip_market", n=n_market))
    if dd > 0:
        parts.append(t("sp.chip_dd", v=f"{dd:g}"))
    cond = " · ".join(parts) or t("sp.chip_none")

    b = state.STATE.get(f"{broker_key(kind)}_broker") or {}
    preset = COST_PRESETS.get(b.get("preset"))
    money = t("bt.cash_wan", v=f"{(b.get('cash') or 0) / 1e4:g}") + (" · " + p(preset["label"]) if preset else "")
    if b.get("contribution"):
        money += " · " + t("bt.chip_contribution", v=f"{b['contribution']:,.0f}",
                           freq=t("bt.contrib_weekly") if b.get("contribution_freq") == "weekly"
                           else t("bt.contrib_monthly"))
    if b.get("cash_yield"):
        money += " · " + t("bt.chip_cash_yield", v=f"{b['cash_yield']:g}")
    return [("factors", t("sp.chip_factors"), factors or "—"), ("hold", t("sp.chip_hold"), hold),
            ("reb", t("sp.chip_reb"), reb), ("cond", t("sp.chip_cond"), cond),
            ("broker", t("bt.chip_broker"), money)]


def base_checks(res) -> list[dict]:
    """选股回测随回测完成的可信度检查（不含调仓日检验）"""
    ml_info = res.schedule.ml if res.schedule else None
    return check_backtest(res.metrics, res.trades, positions=res.positions) + (check_ml(ml_info["summary"]) if ml_info else [])


def phase_keys(spec: dict) -> list:
    """调仓日检验要错开的各个相位；空 = 不适用（例如每天调仓）"""
    return phases(selection_cycle(spec))


def _sel_checks(SP, base: list[dict], ctx=None):
    """可信度检查 + 调仓日检验（选股回测较慢，点按钮才做）。SP["phase"]：{res, prog, stop, found}；
    检验进行时每 0.5 秒重画一次"""
    res, rspec, _ = SP["result"]
    entry_id = SP.get("history_id")
    ks = phase_keys(rspec)
    box = ui.column().classes("w-full gap-2")

    def draw():
        if box.is_deleted:
            return
        box.clear()
        ph = SP.get("phase")
        ph = ph if ph and ph["res"] is res else None
        running = ph is not None and "found" not in ph
        with box:
            credibility_box(base + (ph.get("found", []) if ph else []),
                            t("cred.phase_running", **ph["prog"]) if running else None)
            if running:
                ui.button(t("cred.phase_stop"), icon="stop", on_click=lambda: ph.update(stop=True))                     .props("flat dense no-caps").mark("phase_stop")
                ui.timer(0.5, draw, once=True)
            elif ks and ph is None:
                ui.button(t("cred.phase_btn"), icon="event_repeat", on_click=lambda: start())                     .props("outline no-caps").mark("phase_run").tooltip(t("cred.phase_btn_help", m=max(ks), k=len(ks)))

    async def start():
        ph = SP["phase"] = {"res": res, "prog": {"n": 0, "of": len(ks)}, "stop": False}
        draw()
        try:
            rows = await run.io_bound(run_selection_phases, SP["result_panel"], rspec, SP["result_broker"],
                                      SP["result_range"][0], lambda n, of: ph["prog"].update(n=n, of=of),
                                      lambda: ph["stop"])
            ph["found"] = check_phase(res.metrics, rows)
            if ph["found"]:
                history.mark_verify("sel", rspec, entry_id=entry_id, phase=True)
        except Exception as e:  # noqa: BLE001
            ph["found"] = [{"level": "note", "key": "cred.phase_failed", "args": {"e": str(e)}}]
        if not ph["found"] and SP.get("phase") is ph:      # 停得太早，相位不够下结论：恢复按钮
            SP.pop("phase", None)
        draw()
        if ctx:
            ctx.changed()
    draw()


def _selection_results(SP, ctx, top=None):
    """选股回测结果；top()：标题下面先画的一块（新版界面的「与上次相比」）"""
    lg = lang()
    panel = ctx.panel
    res, rspec, secs = SP["result"]
    with ui.element("div").classes("sq-sec"):
        ui.label(t("bt.results")).classes("sq-h2")
    if top:
        top()
    if (broker := SP.get("result_broker")) is not None:
        name = SP["result_name"]
        ui.button(t("bt.next_paper"), icon="account_balance_wallet",
                  on_click=lambda: ui.navigate.to(routes.paper_from_backtest(rspec, broker, name))) \
            .props("outline no-caps").classes("self-start").mark("next_paper")
    with ui.column().classes("gap-1"):
        ui.label(strategies.describe(rspec, lg).replace("\n", " · ") + " · " + t("sp.took", s=f"{secs:.1f}")) \
            .classes("sq-muted text-sm")
    if SP.get("plan_check") and SP["plan_check"][1]:
        plan_check_notice(*SP["plan_check"], res.metrics)
    metric_tiles(res.metrics)
    if res.div_missing:
        shown = "、".join(f"{res.names.get(c, c)}({c.split('.')[-1]})" for c in res.div_missing[:10])
        notice(t("sp.div_missing", n=len(res.div_missing), codes=shown + ("…" if len(res.div_missing) > 10 else "")),
               "info", "warning")
    if res.div_patched is not None:
        pt = res.div_patched
        cash, rights = pt[pt["cash"] > 0], pt[pt["cash"] <= 0]
        sep = "、" if lg == "zh" else ", "
        eg = sep.join(f"{res.names.get(r.code, r.code)} {r.ex_date:%Y-%m-%d} {r.cash:g}" for r in cash.head(5).itertuples())
        notice(t("sp.div_patched", n=len(cash), m=len(rights), eg=eg + ("…" if len(cash) > 5 else "")), "info", "info")
    ml_info = res.schedule.ml if res.schedule else None
    _sel_checks(SP, base_checks(res), ctx)
    _explain(SP, rspec, res, ctx)
    if ml_info:
        _ml_results(ml_info, rspec)
    run_panel = SP.get("result_panel") or panel
    if res.schedule:
        n, known = ic_history_short(run_panel.calendar, rspec, list(res.schedule.picks) + res.schedule.skipped)
        if n:
            notice(t("sp.ic_short", n=n, lookback=int(rspec.get("ic_lookback", 252)), known=known,
                     lo=run_panel.calendar[0].date()), "info", "warning")
    tr = run_panel.bench_total_return
    if U.kind(rspec["universe"]) == "stock" and not tr:
        notice(t("sp.bench_price_note"), "info", "warning")
    dca = "invested" in res.equity
    bench = bench_label(rspec["universe"], tr)
    with ui.card().classes("w-full p-2"):
        plot(equity_chart(res.equity, lg, t("sp.bench_dca", name=bench) if dca else bench))
    if dca:
        ui.label(t("bt.fig1_caption_dca")).classes("sq-caption")

    with ui.expansion(t("bt.report_metrics"), icon="bar_chart").props("header-class=px-0") \
            .classes("w-full sq-rule-bottom").mark("report_metrics"):
        metric_tiles(res.metrics, details=True)
        with ui.grid().classes("w-full gap-3 grid-cols-2 md:grid-cols-5 pt-4"):
            dd_duration_tile(res.metrics)
            metric_tile(t("m.turnover_annual"), f"{res.metrics['turnover_annual']:.1f}×", help_text=t("sp.turnover_help"))
            metric_tile(t("sp.n_rebalances"), str(len(res.schedule.picks)))
            if "dividend_cash" in res.metrics:
                metric_tile(t("m.dividend_cash"), f"{res.metrics['dividend_cash']:,.0f}", help_text=t("sp.dividend_help"))
                metric_tile(t("m.dividend_tax"), f"{res.metrics['dividend_tax']:,.0f}", help_text=t("sp.dividend_tax_help"))
            if "cash_interest" in res.metrics:
                metric_tile(t("m.cash_interest"), f"{res.metrics['cash_interest']:,.0f}", help_text=t("bt.cash_yield_help"))

    period_breakdown_section(res.equity, risk_free=getattr(SP.get("result_broker"), "risk_free", 0.02),
                             benchmark_label=t("sp.bench_dca", name=bench) if dca else bench)

    with ui.expansion(t("sp.report_details"), icon="receipt_long").props("header-class=px-0") \
            .classes("w-full sq-rule-bottom").mark("report_details"):
        with ui.tabs().classes("w-full").props("align=left no-caps") as tabs:
            tab_h = ui.tab("h", t("sp.tab_holdings"))
            tab_o = ui.tab("o", t("bt.tab_orders"))
            tab_l = ui.tab("l", t("bt.tab_logs"))
        with ui.tab_panels(tabs, value=tab_h).classes("w-full bg-transparent"):
            with ui.tab_panel(tab_h).classes("px-0"):
                def industry_mix(codes):
                    counts = panel.industry.reindex(codes).fillna("—").map(
                        lambda s: s[3:] if s[:1].isalpha() and s[1:3].isdigit() else s).value_counts()
                    return "、".join(f"{k}×{v}" if v > 1 else k for k, v in counts.items())
                rows = [{t("col.time"): d.date(),
                         t("sp.picked"): "、".join(f"{res.names.get(c, c)}({c.split('.')[-1]})" for c in codes)
                         or t("sp.cash_period"),
                         t("sp.industry_mix"): industry_mix(codes)}
                        for d, codes in sorted(res.schedule.picks.items(), reverse=True)]
                ui.label(t("sp.pick_hint")).classes("sq-muted text-xs")
                tbl = df_table(pd.DataFrame(rows), rows_per_page=20).props("wrap-cells").classes("cursor-pointer")                 .mark("sp_holdings")
                tbl.on("rowClick", lambda e: picks_dialog(SP, run_panel, rspec, res,
                                                          pd.Timestamp(e.args[1][t("col.time")])))
                if res.schedule.skipped:
                    ui.label(t("sp.skipped", n=len(res.schedule.skipped))).classes("sq-muted text-xs")
            with ui.tab_panel(tab_o).classes("px-0"):
                if not res.orders.empty:
                    o = res.orders.copy()
                    o["symbol"] = o["symbol"].map(lambda c: f"{res.names.get(c, c)}({c.split('.')[-1]})")
                    df_table(fmt_table(orders_table(o, lg), {t("col.price"): "{:.2f}", t("col.value"): "{:,.0f}",
                                                             t("col.commission"): "{:.2f}"}), rows_per_page=30)
            with ui.tab_panel(tab_l).classes("px-0"):
                def named(kw):          # 日志里的代码换成「名称(代码)」，与成交记录一致
                    c = kw.get("name")
                    return {**kw, "name": f"{res.names.get(c, c)}({c.split('.')[-1]})"} if isinstance(c, str) else kw
                df_table(logs_table([(d, k, named(kw)) for d, k, kw in res.logs], lg), rows_per_page=50)


def _ml_form(SP, changed):
    """机器学习：模型、训练窗口与该模型的参数"""
    @ui.refreshable
    def params():
        m = SP["ml_model"]
        with ui.row().classes("w-full items-center gap-4"):
            ui.number(p(ML.PARAM_LABELS["window"]), value=SP["ml_window"], min=120, max=2520, step=63, precision=0,
                      on_change=lambda e: set_v("ml_window", e.value, int)) \
                .props("outlined dense").classes("w-44").tooltip(t("sp.ml_window_help")).mark("sp_ml_window")
            for k, v in SP["ml_params"][m].items():
                lo, hi, is_int = ML.PARAM_RANGES[k]
                ui.number(p(ML.PARAM_LABELS[k]), value=v, min=lo, max=hi, precision=0 if is_int else None,
                          step=1 if is_int else (0.01 if k == "lr" else 0.1),
                          on_change=lambda e, k=k: set_param(k, e.value)) \
                    .props("outlined dense").classes("w-36").tooltip(t(f"sp.ml_{k}_help")).mark(f"sp_ml_{k}")
        ui.label(t(f"sp.ml_about_{m}")).classes("sq-muted text-xs")

    def set_v(k, v, cast):
        if v is not None:
            SP[k] = cast(v)
            changed()

    def set_param(k, v):
        if v is None:
            return
        is_int = ML.PARAM_RANGES[k][2]
        SP["ml_params"][SP["ml_model"]][k] = int(v) if is_int else float(v)
        changed()

    def on_model(e):
        SP["ml_model"] = e.value
        params.refresh()
        changed()
    ui.select({m: p(v) for m, v in ML.MODELS.items()}, label=t("sp.ml_model"), value=SP["ml_model"],
              on_change=on_model).props(DENSE).classes("w-48").mark("sp_ml_model")
    params()


def _ml_results(info: dict, rspec: dict):
    """机器学习：训练与样本外 IC 对比、因子重要性"""
    sm = info["summary"]
    model = p(ML.MODELS[info["model"]])
    with ui.element("div").classes("sq-sec"):
        ui.label(t("sp.ml_title", model=model)).classes("sq-h2")
    ui.label(t("sp.ml_caption")).classes("sq-muted text-sm")
    with ui.grid().classes("w-full gap-3 grid-cols-2 md:grid-cols-4"):
        metric_tile(t("sp.ml_trainings"), str(sm["n_train"]))
        metric_tile(t("sp.ml_train_ic"), num(sm["train_ic"], 3), help_text=t("sp.ml_train_ic_help"))
        metric_tile(t("sp.ml_oos_ic"), num(sm["oos"].get("ml", float("nan")), 3), help_text=t("sp.ml_oos_ic_help"))
        metric_tile(t("sp.ml_icir_ic"), num(sm["oos"].get("icir", float("nan")), 3),
                    help_text=t("sp.ml_icir_ic_help"))
    ic = info["ic"]
    names = {"ml": t("sp.ml_row_model", model=model), "icir": t("sp.ml_row_icir")}
    for f in rspec["factors"]:
        names[f["key"]] = t("sp.ml_row_factor", name=factor_label(f["key"]))
    rows = [{t("sp.ml_col_method"): names.get(c, c), t("sp.ml_col_ic"): ic[c].mean(),
             t("sp.ml_col_pos"): float((ic[c].dropna() > 0).mean()) if ic[c].notna().any() else float("nan"),
             t("sp.ml_col_n"): int(ic[c].notna().sum())} for c in ic.columns]
    with ui.row().classes("w-full gap-6 items-start"):
        with ui.column().classes("grow gap-1"):
            ui.label(t("sp.ml_ic_table")).classes("font-semibold")
            df_table(fmt_table(pd.DataFrame(rows), {t("sp.ml_col_ic"): "{:.3f}", t("sp.ml_col_pos"): "{:.0%}"})) \
                .mark("sp_ml_ic")
        if info.get("importance"):
            with ui.column().classes("gap-1"):
                ui.label(t("sp.ml_importance")).classes("font-semibold")
                imp = sorted(info["importance"].items(), key=lambda kv: -kv[1])
                df_table(fmt_table(pd.DataFrame([{t("sp.ml_col_factor"): factor_label(k), t("sp.ml_col_share"): v}
                                                 for k, v in imp]), {t("sp.ml_col_share"): "{:.0%}"})) \
                    .mark("sp_ml_imp")
                ui.label(t(f"sp.ml_importance_help_{'ridge' if info['model'] == 'ridge' else 'tree'}")) \
                    .classes("sq-muted text-xs max-w-sm")


def _explain(SP, rspec: dict, res, ctx=None):
    """AI 解读本次选股回测结果"""
    cfg = llm.load_config() or llm.LLMConfig()
    if not (cfg and cfg.ready):
        return

    async def explain():
        c = llm.load_config() or llm.LLMConfig()
        if not (c and c.ready):
            return
        btn.disable()
        err_box.clear()
        telemetry.ai("explain")
        try:
            SP["explanation"] = await run.io_bound(
                llm.explain_result, llm.get_provider(c), strategies.describe(rspec, lang()), res.metrics, lang(),
                llm.trade_details(res, res.names))
            cloud_ui.invalidate_quota()
        except Exception as e:  # noqa: BLE001
            cloud_ui.handle_ai_error(e, err_box)
            return
        finally:
            if not btn.is_deleted:
                btn.enable()
        show.refresh()

    btn = ui.button(t("ai.explain"), icon="auto_awesome", on_click=explain).props("outline no-caps") \
        .classes("self-start").mark("sp_explain")
    err_box = ui.column().classes("w-full")

    def on_apply_iterated(nl_res):
        apply_spec(SP, nl_res.spec, nl_res.name or SP.get("name", ""))
        if ctx is not None and hasattr(ctx, "rebuild_bt"):
            ctx.rebuild_bt()

    @ui.refreshable
    def show():
        if SP.get("explanation"):
            with ui.column().classes("w-full gap-2 sq-note py-3"):
                ui.markdown(SP["explanation"]).classes("text-sm")
                ui.label(t("ai.explain_note")).classes("sq-muted text-xs")
                ui.button(
                    t("ai.iterate_btn"), icon="auto_fix_high",
                    on_click=lambda: cloud_ui.iterate_dialog(
                        SP["explanation"],
                        lambda req, c: llm.translate_selection(req, llm.get_provider(c), lang(), 1, base=rspec),
                        on_apply_iterated,
                    ),
                ).props("outline dense no-caps").classes("self-start mt-1").mark("sp_ai_iterate")
    show()


# ================= 运行导出的选股脚本 =================
SCRIPT_MARKS = ("from simplequant.stocks import StockStore, run_selection, universe",
                "from simplequant.stocks import StockStore, UNIVERSES, build_panel, run_selection")   # 旧版导出的


def run_script_dialog():
    """选择导出的选股脚本 → 复制到数据目录下的 scripts/<名字>/ → 子进程运行，实时显示日志"""
    from simplequant.export.run_script import command, log_path
    from simplequant.paths import DATA_ROOT

    with ui.dialog() as dlg, ui.card().classes("w-[760px] max-w-full gap-3"):
        ui.label(t("exp.run_title")).classes("sq-h2")
        ui.label(t("exp.run_script_help")).classes("sq-muted text-sm")
        status = ui.column().classes("w-full")
        logbox = ui.label("").classes("sq-code w-full text-xs whitespace-pre-wrap max-h-80 overflow-auto")
        logbox.set_visibility(False)

        async def on_upload(e):
            name = Path(e.file.name).name
            data = await e.file.read()
            text = data.decode("utf-8", errors="replace")
            status.clear()
            if not any(m in text for m in SCRIPT_MARKS):
                with status:
                    notice(t("exp.run_bad"), "error", "error")
                return
            folder = DATA_ROOT / "scripts" / Path(name).stem
            folder.mkdir(parents=True, exist_ok=True)
            script = folder / name
            script.write_bytes(data)
            log = log_path(script)
            log.unlink(missing_ok=True)
            up.set_visibility(False)
            with status:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner(size="sm")
                    ui.label(t("exp.run_running", name=name)).classes("text-sm")
            logbox.set_visibility(True)

            def tail():
                if log.exists():
                    logbox.text = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-200:])
            timer = ui.timer(0.5, tail)
            try:
                code = await run.io_bound(lambda: subprocess.run(
                    command(script), cwd=str(folder), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode)
            finally:
                timer.cancel()
                tail()
                up.set_visibility(True)
                up.reset()
            status.clear()
            with status:
                if code == 0:
                    with ui.row().classes("w-full items-center gap-3 no-wrap"):
                        notice(t("exp.run_done") + f" `{folder}`", "check_circle")
                        ui.button(t("exp.open_folder"), icon="folder_open",
                                  on_click=lambda: open_folder(folder)).props("outline no-caps")
                else:
                    notice(t("exp.run_failed"), "error", "error")

        up = ui.upload(label=t("exp.run_pick"), auto_upload=True, on_upload=on_upload) \
            .props('accept=.py flat bordered').classes("w-full")
        with ui.row().classes("w-full justify-end"):
            ui.button(t("gui.close"), on_click=dlg.close) \
                .props("flat no-caps")
    dlg.open()
