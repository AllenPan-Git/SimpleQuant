"""
一句话全链路 AI 研究编排层（确定性流水线 + 最少次 LLM 编译）

流程：
1. collect_inventory()：0 Token 扫描本机已有单标的、已就绪股票池/可转债池、自定义因子。
2. plan_research()：[Call 1] 路由研究类型（择时 / 多因子选股 / 可转债）并规划策略与是否需要新建因子。
3. build_factor()：[按需 Call] 若需新建自定义因子，生成代码并做 AST + 防前视静态检查（不保存、不执行）。
4. confirm_and_save_factor()：用户确认后保存并注册进 FACTORS。
5. compile_strategy()：[Call 2] 编译为结构化策略（RuleStrategy / SelectionSpec）。
6. check_data_readiness()：0 Token 核对本机数据是否就绪，缺失时在界面引导下载或切换池，不空跑报错。
7. run_research_backtest()：0 Token 执行回测与可信度体检。
8. review_research()：[Call 3] 基于确定性指标与可信度检查生成 AI 研报评审。
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

import pandas as pd

from .. import strategies
from ..data import library
from ..engine import COST_PRESETS
from ..engine.credibility import check_backtest
from ..engine.runner import BrokerConfig, run_backtest
from ..i18n import L, pick, tr
from ..rules import macro_columns, validate
from ..stocks import custom_factors, selection, universe as U
from ..stocks.factors import FACTORS
from ..stocks.store import StockStore, UNIVERSES
from . import hosted
from .nl import (
    LANG_NAMES,
    NLResult,
    _format_checks,
    _merge_base,
    from_rule,
    from_selection_spec,
    generate_factor,
    review_credibility,
    to_rule,
    to_selection_spec,
    trade_details,
    translate,
    translate_selection,
    validate_selection,
)
from .providers import Provider, ask, extract_json

RESEARCH_KINDS = ("timing", "selection", "cb")

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(RESEARCH_KINDS)},
        "summary": {"type": "string"},
        "symbols": {"type": "array", "items": {"type": "string"}},
        "universe": {"type": "string"},
        "start": {"type": "string"},
        "end": {"type": "string"},
        "need_new_factor": {"type": "boolean"},
        "factor_request": {"type": "string"},
        "strategy_prompt": {"type": "string"},
        "unsupported": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "kind",
        "summary",
        "symbols",
        "universe",
        "start",
        "end",
        "need_new_factor",
        "factor_request",
        "strategy_prompt",
        "unsupported",
    ],
    "additionalProperties": False,
}


@dataclass
class ResearchPlan:
    kind: str
    summary: str
    symbols: list[str] = field(default_factory=list)
    universe: str = ""
    start: str = ""
    end: str = ""
    need_new_factor: bool = False
    factor_request: str = ""
    strategy_prompt: str = ""
    unsupported: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.strategy_prompt.strip()) and self.kind in RESEARCH_KINDS


@dataclass
class DataReadiness:
    ready: bool
    status: str  # "ready" | "missing_symbol" | "missing_universe" | "missing_extra"
    missing_symbols: list[str] = field(default_factory=list)
    universe: str = ""
    available_universes: list[str] = field(default_factory=list)
    available_symbols: list[str] = field(default_factory=list)
    detail: str = ""
    resolved_metas: list = field(default_factory=list)
    start: str = ""
    end: str = ""


@dataclass
class ResearchRunResult:
    kind: str
    name: str
    spec: dict
    spec_text: str
    metrics: dict
    checks: list[dict]
    result: object
    metas: list = field(default_factory=list)
    universe: str = ""
    start: str = ""
    end: str = ""
    broker: BrokerConfig = field(default_factory=BrokerConfig)
    warmup_start: str = ""


def _safe_range_of_universe(uni: str, store: StockStore | None = None) -> tuple[str, str]:
    try:
        idx = U.load_benchmark(uni, store=store)
        if idx is not None and not idx.empty:
            return str(idx.index[0])[:10], str(idx.index[-1])[:10]
    except Exception:  # noqa: BLE001
        pass
    return "", ""


def collect_inventory(store: StockStore | None = None, factor_dir=None, metas: list | None = None) -> dict:
    """0 Token 扫描本机已有单标的、已就绪股票池/可转债池及自定义因子。"""
    st = store or StockStore()
    ds_list = list(metas) if metas is not None else library.sort_by_symbol(library.list_datasets())
    datasets = [
        {
            "id": m.id,
            "symbol": m.symbol,
            "name": m.name,
            "source": m.source,
            "freq": m.freq,
            "adjust": m.adjust,
            "start": str(m.start)[:10],
            "end": str(m.end)[:10],
        }
        for m in ds_list[:40]
    ]
    universes = []
    for uni_key, meta in UNIVERSES.items():
        is_ready = False
        try:
            is_ready = U.ready(uni_key, store=st)
        except Exception:  # noqa: BLE001
            is_ready = False
        u_start, u_end = _safe_range_of_universe(uni_key, store=st) if is_ready else ("", "")
        universes.append(
            {
                "key": uni_key,
                "kind": meta.get("kind", "stock"),
                "ready": is_ready,
                "start": u_start,
                "end": u_end,
            }
        )
    saved_factors = [
        {
            "key": k,
            "name": d.get("name", k),
            "direction": "higher" if d.get("direction", 1) > 0 else "lower",
            "desc": d.get("desc", ""),
            "assets": list(custom_factors.assets_of(d.get("code", ""))),
        }
        for k, d in custom_factors.list_factors(factor_dir).items()
    ]
    return {"datasets": datasets, "universes": universes, "custom_factors": saved_factors}


def _inventory_prompt_text(inventory: dict) -> str:
    ds = [
        f"{d['symbol']}({d['name']}, {d['freq']}, {d['start']}~{d['end']})"
        for d in (inventory.get("datasets") or [])[:20]
    ]
    ready_u = [
        f"{u['key']}[{u['kind']}]({u['start']}~{u['end']})"
        for u in (inventory.get("universes") or [])
        if u.get("ready")
    ]
    unready_u = [
        f"{u['key']}[{u['kind']}]"
        for u in (inventory.get("universes") or [])
        if not u.get("ready")
    ]
    cf = [
        f"{f['key']}:{f['name']}({f['direction']}, assets={','.join(f['assets'])})"
        for f in (inventory.get("custom_factors") or [])
    ]
    builtin = [k for k, v in FACTORS.items() if not v.get("custom")]
    return (
        f"Local single-asset datasets: {', '.join(ds) or 'none'}\n"
        f"Ready universes: {', '.join(ready_u) or 'none'}\n"
        f"Not-downloaded universes: {', '.join(unready_u) or 'none'}\n"
        f"Built-in selection factors: {', '.join(builtin)}\n"
        f"Existing custom factors: {', '.join(cf) or 'none'}"
    )


def plan_system_prompt(inventory: dict, lang: str = "zh") -> str:
    language = LANG_NAMES.get(lang, "English")
    return f"""You are the research planner for SimpleQuant (Chinese A-share quantitative backtesting desktop software).
Given a user's plain-language research request and the local data inventory, output a structured research plan.

Local capability snapshot:
{_inventory_prompt_text(inventory)}

Routing rules:
- kind = "timing": single-asset or multi-asset timing / indicator / moving-average / RSI / MACD / DCA strategies on ETFs or individual stocks.
- kind = "selection": cross-sectional multi-factor stock selection on an equity universe (hs300, zz500, all_a, etc.).
- kind = "cb": convertible bond (可转债) cross-sectional selection (double-low, premium, bond floor, etc.). Set universe = "cb".
- Prefer local ready symbols or ready universes whenever the user does not explicitly require another target.
- Leave start/end as "" unless the user explicitly names dates (YYYY-MM-DD).
- need_new_factor = true ONLY when kind is "selection" or "cb" AND the user's factor idea cannot be expressed by built-in factors or existing custom factors. When true, write a clear factor_request describing the exact formula idea; otherwise set need_new_factor = false and factor_request = "".
- strategy_prompt: a concise, unambiguous strategy specification in {language} ready for the downstream rule/selection compiler.
- summary: one short sentence in {language} summarizing the research plan.
- Compliance & scope: If the request is not quantitative research (e.g. asks for stock recommendations, buy/sell tips on specific stocks, price predictions, or off-topic content), set strategy_prompt = "", need_new_factor = false, and explain briefly in unsupported (in {language}) that only quantitative strategy research and backtesting are supported."""


def plan_research(
    text: str,
    provider: Provider,
    inventory: dict,
    lang: str = "zh",
    stop=None,
    tick=None,
) -> ResearchPlan:
    """Call 1：路由研究类型并生成结构化研究规划。"""
    raw_text = ask(
        provider,
        plan_system_prompt(inventory, lang),
        [{"role": "user", "content": (text or "").strip()}],
        PLAN_SCHEMA,
        stop=stop,
        tick=tick,
    )
    out = extract_json(raw_text)
    kind = out.get("kind") if out.get("kind") in RESEARCH_KINDS else "timing"
    uni = (out.get("universe") or "").strip()
    if kind == "cb":
        uni = "cb"
    return ResearchPlan(
        kind=kind,
        summary=(out.get("summary") or "").strip(),
        symbols=[str(s).strip() for s in (out.get("symbols") or []) if str(s).strip()],
        universe=uni,
        start=(out.get("start") or "").strip(),
        end=(out.get("end") or "").strip(),
        need_new_factor=bool(out.get("need_new_factor")),
        factor_request=(out.get("factor_request") or "").strip(),
        strategy_prompt=(out.get("strategy_prompt") or "").strip(),
        unsupported=[str(x).strip() for x in (out.get("unsupported") or []) if str(x).strip()],
        raw=out,
    )


def build_factor(
    plan: ResearchPlan,
    provider: Provider,
    lang: str = "zh",
) -> NLResult:
    """按需 Call：生成自定义因子代码并做 AST + 防前视静态检查（不保存、不执行）。"""
    f_kind = "cb" if plan.kind == "cb" else "stock"
    req = plan.factor_request or plan.strategy_prompt
    return generate_factor(
        req,
        provider,
        lang=lang,
        kind=f_kind,
        repair_rounds=1,
    )


def confirm_and_save_factor(factor_res: NLResult, store_dir=None) -> str:
    """用户确认代码后才落盘保存并登记进 FACTORS，返回因子键。"""
    code = (factor_res.spec or {}).get("code", "")
    errors = custom_factors.check_syntax(code, "zh") or custom_factors.review(code, "zh", strict=True)
    if errors:
        raise ValueError(errors[0])
    name = " ".join(((factor_res.name or "").strip() or "AI自定义因子").split())[:10]
    direction = int((factor_res.spec or {}).get("direction", 1))
    raw_desc = " ".join((factor_res.spec or {}).get("desc", "").split())
    desc = raw_desc[:10]
    return custom_factors.save_factor(name=name, code=code, direction=direction, desc=desc, store_dir=store_dir)


def compile_strategy(
    plan: ResearchPlan,
    provider: Provider,
    lang: str = "zh",
    extra_factor: tuple[str, str] | None = None,
) -> NLResult:
    """Call 2：将规划编译为择时规则或选股/可转债策略。"""
    if plan.kind == "timing":
        return translate(plan.strategy_prompt, provider, lang=lang, repair_rounds=1)

    hints = []
    if plan.universe:
        hints.append(f"Target universe: {plan.universe}.")
    if extra_factor:
        fkey, fname = extra_factor
        hints.append(f"Must include custom factor key '{fkey}' ({fname}) in factors.")
    prompt = plan.strategy_prompt
    if hints:
        prompt = prompt + "\n\n" + " ".join(hints)

    res = translate_selection(prompt, provider, lang=lang, repair_rounds=1)
    spec = dict(res.spec or {})
    if plan.kind == "cb":
        spec["universe"] = "cb"
    elif plan.universe and plan.universe in UNIVERSES:
        spec["universe"] = plan.universe

    if extra_factor:
        fkey, _ = extra_factor
        factors = list(spec.get("factors") or [])
        if not any(f.get("key") == fkey for f in factors):
            direction = int(FACTORS.get(fkey, {}).get("direction", 1))
            factors.insert(0, {"key": fkey, "weight": 1.0, "direction": direction})
            spec["factors"] = factors

    from .nl import validate_selection
    res.spec = spec
    res.errors = validate_selection(spec, lang)
    return res


def _pick_date_range(avail_start: str, avail_end: str, req_start: str, req_end: str) -> tuple[str, str]:
    s_ts = pd.Timestamp(avail_start)
    e_ts = pd.Timestamp(avail_end)
    end_ts = min(e_ts, pd.Timestamp(req_end)) if req_end else e_ts
    if req_start:
        start_ts = max(s_ts, pd.Timestamp(req_start))
    else:
        five_yr = end_ts - pd.DateOffset(years=5)
        start_ts = max(s_ts, five_yr)
    if start_ts >= end_ts:
        start_ts = s_ts
    return str(start_ts.date()), str(end_ts.date())


def check_data_readiness(
    plan: ResearchPlan,
    spec: dict,
    inventory: dict,
    metas: list | None = None,
    store: StockStore | None = None,
    lang: str = "zh",
) -> DataReadiness:
    """0 Token 核对本机数据是否满足回测要求。"""
    all_metas = list(metas) if metas is not None else library.sort_by_symbol(library.list_datasets())
    avail_syms = sorted({m.symbol for m in all_metas})

    if plan.kind == "timing":
        targets = list(plan.symbols or [])
        daily_by_sym: dict[str, list] = {}
        for m in all_metas:
            if m.freq == "1d":
                daily_by_sym.setdefault(m.symbol, []).append(m)
        for m in all_metas:
            daily_by_sym.setdefault(m.symbol, []).append(m)

        if not targets:
            if not all_metas:
                return DataReadiness(
                    ready=False,
                    status="missing_symbol",
                    missing_symbols=["510300"],
                    available_symbols=[],
                    detail=pick(L("本机尚无单标的日线数据，可确认下载示例标的后继续。",
                                  "No local single-asset data found; download sample asset to continue."), lang),
                )
            chosen = [max(all_metas, key=lambda m: (m.freq == "1d", str(m.end)))]
        else:
            missing = [s for s in targets if s not in daily_by_sym]
            if missing:
                return DataReadiness(
                    ready=False,
                    status="missing_symbol",
                    missing_symbols=missing,
                    available_symbols=avail_syms,
                    detail=pick(L(f"本机缺少标的 {', '.join(missing)} 的行情数据。",
                                  f"Missing local market data for {', '.join(missing)}."), lang),
                )
            chosen = [max(daily_by_sym[s], key=lambda m: (m.freq == "1d", str(m.end))) for s in targets]

        avail_s = max(str(m.start)[:10] for m in chosen)
        avail_e = min(str(m.end)[:10] for m in chosen)
        r_start, r_end = _pick_date_range(avail_s, avail_e, plan.start, plan.end)
        return DataReadiness(
            ready=True,
            status="ready",
            available_symbols=avail_syms,
            resolved_metas=chosen,
            start=r_start,
            end=r_end,
        )

    # selection / cb
    st = store or StockStore()
    ready_unis = [u["key"] for u in (inventory.get("universes") or []) if u.get("ready")]
    target_uni = "cb" if plan.kind == "cb" else (spec.get("universe") or plan.universe or "hs300")
    if plan.kind == "selection" and target_uni not in ready_unis and not plan.universe and ready_unis:
        stock_ready = [u for u in ready_unis if UNIVERSES.get(u, {}).get("kind", "stock") == "stock"]
        if stock_ready:
            target_uni = stock_ready[0]

    if target_uni not in ready_unis:
        return DataReadiness(
            ready=False,
            status="missing_universe",
            universe=target_uni,
            available_universes=ready_unis,
            detail=pick(L(f"本机尚未下载「{target_uni}」数据，请前往「数据」页下载，或切换至本机已有股票池。",
                          f"Universe '{target_uni}' is not downloaded locally."), lang),
        )

    # 检查额外财务/分红/排雷数据
    if U.kind(target_uni) == "stock":
        missing_parts = []
        if selection.needs_fin(spec) and not (st.root / "fin_manifest.json").exists():
            missing_parts.append(pick(L("财务数据", "financial data"), lang))
        if selection.needs_div_factors(spec) and not (st.root / "div_manifest.json").exists():
            missing_parts.append(pick(L("分红数据", "dividend data"), lang))
        if selection.needs_risk(spec) and not (st.root / "risk_manifest.json").exists():
            missing_parts.append(pick(L("排雷数据", "risk data"), lang))
        if missing_parts:
            return DataReadiness(
                ready=False,
                status="missing_extra",
                universe=target_uni,
                available_universes=ready_unis,
                detail=pick(L(f"该策略需要 {', '.join(missing_parts)}，请先在「数据」页补充下载。",
                              f"Strategy requires {', '.join(missing_parts)}; please download it on the Data page."), lang),
            )

    u_meta = next((u for u in (inventory.get("universes") or []) if u["key"] == target_uni), {})
    avail_s = u_meta.get("start") or "2020-01-01"
    avail_e = u_meta.get("end") or str(dt.date.today())
    r_start, r_end = _pick_date_range(avail_s, avail_e, plan.start, plan.end)
    return DataReadiness(
        ready=True,
        status="ready",
        universe=target_uni,
        available_universes=ready_unis,
        start=r_start,
        end=r_end,
    )


def default_broker(kind: str) -> BrokerConfig:
    """与择时工作台 / 选股页 / 可转债页默认一致的资金与费率设置。"""
    if kind == "timing":
        c = COST_PRESETS["etf"]
        return BrokerConfig(
            cash=100_000.0,
            commission=c["commission"],
            min_commission=float(c["min_commission"]),
            stamp_duty=c["stamp_duty"],
            slippage=0.0005,
            t_plus_1=True,
        )
    preset = "bond" if kind == "cb" else "stock"
    c = COST_PRESETS[preset]
    return BrokerConfig(
        cash=1_000_000.0,
        commission=c["commission"],
        min_commission=float(c["min_commission"]),
        stamp_duty=c["stamp_duty"],
        slippage=0.0005,
        t_plus_1=True,
    )


def _uses_pct_warmup(spec: dict | None) -> bool:
    if not spec or spec.get("kind") != "rule":
        return False
    rule = spec.get("rule") or {}
    return any(
        s.get("ind") in ("pe_pct", "pb_pct", "erp_pct")
        for side in ("buy", "sell")
        for c in (rule.get(side) or {}).get("conditions", [])
        for s in (c.get("left") or {}, c.get("right") or {})
    )


def _attach_rates(prices: dict, spec: dict | None) -> dict:
    cols = macro_columns(spec["rule"]) if spec and spec.get("kind") == "rule" else set()
    if not cols:
        return prices
    from ..bonds.rates import RatesStore, attach
    st = RatesStore()
    if not st.ready():
        raise ValueError(pick(L("规则用到利率或利差，请先在「数据」页下载中债利率曲线。",
                                "Macro rate data is required; please download it on the Data page.")))
    return attach(prices, cols, st.load())


def _warmup_start(uni: str, start: str, spec: dict, store: StockStore | None = None) -> str:
    days = selection.panel_warmup_days(spec)
    s_ts = pd.Timestamp(start) - pd.Timedelta(days=days)
    avail_s, _ = _safe_range_of_universe(uni, store=store)
    if avail_s:
        s_ts = max(s_ts, pd.Timestamp(avail_s))
    return str(s_ts.date())


def run_research_backtest(
    plan: ResearchPlan,
    nl_res: NLResult,
    readiness: DataReadiness,
    broker: BrokerConfig | None = None,
    store: StockStore | None = None,
    lang: str = "zh",
) -> ResearchRunResult:
    """0 Token 执行回测与可信度体检（资金费率与预热口径与工作台/选股页保持一致）。"""
    spec = dict(nl_res.spec or {})
    name = nl_res.name or plan.summary or pick(L("AI 研究策略", "AI Research Strategy"), lang)

    if plan.kind == "timing":
        br = broker or default_broker("timing")
        need_warm = _uses_pct_warmup(spec) and bool(readiness.start and readiness.end)
        prices = {}
        for m in readiness.resolved_metas:
            df = library.load(m.id)
            if readiness.start and not need_warm:
                df = df.loc[pd.Timestamp(readiness.start):]
            if readiness.end:
                df = df.loc[:pd.Timestamp(readiness.end)]
            prices[m.symbol] = df
        prices = _attach_rates(prices, spec)
        cls, params = strategies.resolve(spec)
        trade_start = pd.Timestamp(readiness.start) if need_warm else None
        res = run_backtest(
            prices,
            cls,
            params,
            broker=br,
            trade_start=trade_start,
        )
        checks = check_backtest(res.metrics, res.trades, positions=res.positions, prices=res.prices)
        return ResearchRunResult(
            kind="timing",
            name=name,
            spec=spec,
            spec_text=strategies.describe(spec, lang),
            metrics=dict(res.metrics),
            checks=checks,
            result=res,
            metas=list(readiness.resolved_metas),
            start=readiness.start,
            end=readiness.end,
            broker=br,
        )

    br = broker or default_broker(plan.kind)
    uni = readiness.universe or spec.get("universe") or ("cb" if plan.kind == "cb" else "hs300")
    spec["universe"] = uni
    warm = _warmup_start(uni, readiness.start, spec, store=store)
    st = store or StockStore()
    from ..stocks import panel_cache
    ver = "|".join(str(f.stat().st_mtime) if f.exists() else "-" for f in U.data_files(uni, st))
    cache_dir = st.root.parent / "panel_cache"
    panel = panel_cache.load(cache_dir, uni, warm, readiness.end, ver)
    if panel is None:
        panel = U.build(uni, warm, readiness.end, store=st)
        try:
            panel_cache.save(cache_dir, uni, warm, readiness.end, ver, panel)
        except Exception:  # noqa: BLE001
            pass
    res = selection.run_selection(panel, spec, broker=br, start=readiness.start)
    checks = check_backtest(res.metrics, res.trades, positions=res.positions)
    return ResearchRunResult(
        kind=plan.kind,
        name=name,
        spec=spec,
        spec_text=strategies.describe(spec, lang),
        metrics=dict(res.metrics),
        checks=checks,
        result=res,
        universe=uni,
        start=readiness.start,
        end=readiness.end,
        broker=br,
        warmup_start=warm,
    )


def review_research(
    provider: Provider,
    run_res: ResearchRunResult,
    lang: str = "zh",
) -> str:
    """Call 3：复用 review_credibility 输出研报风综合评审。"""
    extra = None
    try:
        names = getattr(run_res.result, "names", None)
        td = trade_details(run_res.result, names=names)
        if td:
            extra = {"trade_summary": td}
    except Exception:  # noqa: BLE001
        extra = None
    return review_credibility(
        provider,
        run_res.spec_text,
        run_res.metrics,
        run_res.checks,
        extra=extra,
        lang=lang,
    )


def format_research_markdown(
    prompt: str,
    plan: ResearchPlan,
    factor_res: NLResult | None,
    nl_res: NLResult | None,
    run_res: ResearchRunResult,
    review_md: str,
    lang: str = "zh",
) -> str:
    """将一次全链路 AI 研究的规划、因子代码、策略、指标、可信度与评审整理为 Markdown 报告。"""
    zh = lang == "zh"
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    m = run_res.metrics or {}
    pct_s = lambda v: f"{float(v) * 100:.2f}%" if isinstance(v, (int, float)) else "—"
    num_s = lambda v: f"{float(v):.2f}" if isinstance(v, (int, float)) else "—"
    target = run_res.universe or (", ".join(m_item.symbol for m_item in run_res.metas) if run_res.metas else "—")
    lines = [
        f"# {run_res.name or ('AI 研究报告' if zh else 'AI Research Report')}",
        "",
        f"- **{'生成时间' if zh else 'Generated'}**: {now}",
        f"- **{'研究类型' if zh else 'Kind'}**: {run_res.kind}",
        f"- **{'目标标的 / 股票池' if zh else 'Target'}**: {target}",
        f"- **{'回测区间' if zh else 'Date range'}**: {run_res.start} ~ {run_res.end}",
        f"- **{'初始资金' if zh else 'Initial cash'}**: {run_res.broker.cash:,.0f}",
        "",
        f"## {'一、研究需求与规划' if zh else '1. Prompt & Plan'}",
        "",
        f"> {(prompt or '').strip()}",
        "",
        plan.summary or "",
        "",
    ]
    if factor_res and (factor_res.spec or {}).get("code"):
        lines += [
            f"## {'二、新建自定义因子' if zh else '2. Custom Factor'}",
            "",
            f"- **{'名称' if zh else 'Name'}**: {factor_res.name or '—'}",
            f"- **{'说明' if zh else 'Description'}**: {factor_res.understood or '—'}",
            "",
            "```python",
            factor_res.spec["code"].strip(),
            "```",
            "",
        ]
    lines += [
        f"## {'三、已编译策略' if zh else '3. Compiled Strategy'}",
        "",
        f"```text",
        run_res.spec_text or "",
        "```",
        "",
    ]
    if nl_res and nl_res.understood:
        lines += [nl_res.understood, ""]
    lines += [
        f"## {'四、回测绩效与可信度体检' if zh else '4. Performance & Credibility'}",
        "",
        f"| {'指标' if zh else 'Metric'} | {'数值' if zh else 'Value'} |",
        "|---|---|",
        f"| {'总收益率' if zh else 'Total return'} | {pct_s(m.get('total_return'))} |",
        f"| {'年化收益率' if zh else 'CAGR'} | {pct_s(m.get('cagr'))} |",
        f"| {'基准收益率' if zh else 'Benchmark'} | {pct_s(m.get('benchmark_return'))} |",
        f"| {'最大回撤' if zh else 'Max drawdown'} | {pct_s(m.get('max_drawdown'))} |",
        f"| {'夏普比率' if zh else 'Sharpe'} | {num_s(m.get('sharpe'))} |",
        f"| {'交易笔数' if zh else 'Trades'} | {m.get('trades', '—')} |",
        "",
    ]
    if run_res.checks:
        lines += [f"### {'可信度检查' if zh else 'Credibility Checks'}", ""]
        for c in run_res.checks:
            raw_args = c.get("args") or {}
            fmt_args = {k: f"{v * 100:.1f}%" if isinstance(v, float) else v for k, v in raw_args.items()}
            try:
                detail = tr(c["key"], lang, **fmt_args) if c.get("key") else c.get("detail", "")
            except (KeyError, ValueError):
                detail = c.get("detail") or str(c.get("key", ""))
            lines.append(f"- [{c.get('level', 'note')}] {detail}")
        lines.append("")
    if review_md:
        lines += [
            f"## {'五、AI 综合研报评审' if zh else '5. AI Research Review'}",
            "",
            review_md.strip(),
            "",
        ]
    lines += [
        "---",
        "仅供量化研究与历史回测参考，不构成任何投资建议。" if zh else "For quantitative research and backtesting only; not investment advice.",
        "",
    ]
    return "\n".join(lines)


@dataclass
class DeepIterateResult:
    diagnosis: str
    expected_effect: str
    caution: str
    v2_nl_res: NLResult
    v2_run_res: ResearchRunResult
    verdict: str
    headline: str
    compare_md: str


def _json_metrics(metrics: dict) -> dict:
    out = {}
    for k, v in (metrics or {}).items():
        if isinstance(v, float):
            if pd.isna(v):
                continue
            out[k] = round(v, 4)
        elif isinstance(v, (int, bool, str)):
            out[k] = v
    return out


def run_deep_iteration(
    plan: ResearchPlan,
    v1_run_res: ResearchRunResult,
    readiness: DataReadiness,
    api_key: str = "",
    preference: str = "",
    lang: str = "zh",
    store: StockStore | None = None,
) -> DeepIterateResult:
    """托管专属深度迭代：云端诊病生成 V2 → 本地同口径回测 V2 → 云端输出 V1 vs V2 对比研报。"""
    if plan.kind == "timing":
        if (v1_run_res.spec or {}).get("kind") != "rule":
            raise ValueError(pick(L("仅支持对规则类择时策略进行深度迭代。",
                                    "Deep iteration only supports rule-based timing strategies."), lang))
        from ..rules import INDICATORS
        avail_keys = list(INDICATORS.keys())
        base_spec = from_rule(v1_run_res.spec["rule"])
    else:
        from ..stocks import factors_for
        avail_keys = list(factors_for("cb" if plan.kind == "cb" else "stock"))
        base_spec = from_selection_spec(v1_run_res.spec)

    try:
        names = getattr(v1_run_res.result, "names", None)
        td = trade_details(v1_run_res.result, names=names)
    except Exception:  # noqa: BLE001
        td = None

    iter_resp = hosted.deep_iterate(
        {
            "kind": plan.kind,
            "lang": lang,
            "preference": (preference or "").strip()[:200],
            "available_keys": avail_keys,
            "spec_text": v1_run_res.spec_text,
            "metrics": _json_metrics(v1_run_res.metrics),
            "checks": _format_checks(v1_run_res.checks, lang),
            "trade_summary": td,
            "base_spec": base_spec,
        },
        api_key=api_key,
        lang=lang,
    )

    draft = iter_resp.get("draft") or {}
    if plan.kind == "timing":
        rule = to_rule(draft)
        errors = validate(rule, lang)
        if errors:
            raise ValueError("；".join(errors))
        v2_spec = {"kind": "rule", "rule": rule}
    else:
        raw_spec = to_selection_spec(draft)
        v2_spec = _merge_base(v1_run_res.spec, raw_spec, draft)
        v2_spec["universe"] = v1_run_res.universe or v2_spec.get("universe") or ("cb" if plan.kind == "cb" else "hs300")
        errors = validate_selection(v2_spec, lang)
        if errors:
            raise ValueError("；".join(errors))

    v2_nl_res = NLResult(
        spec=v2_spec,
        name=(draft.get("name") or f"{v1_run_res.name} V2").strip(),
        understood=(draft.get("understood") or "").strip(),
        unsupported=list(draft.get("unsupported") or []),
        errors=[],
        raw=draft,
    )
    v2_run_res = run_research_backtest(
        plan,
        v2_nl_res,
        readiness,
        broker=v1_run_res.broker,
        store=store,
        lang=lang,
    )

    cmp_resp = hosted.deep_compare(
        {
            "lang": lang,
            "diagnosis": iter_resp.get("diagnosis", ""),
            "v1_spec_text": v1_run_res.spec_text,
            "v2_spec_text": v2_run_res.spec_text,
            "v1_metrics": _json_metrics(v1_run_res.metrics),
            "v2_metrics": _json_metrics(v2_run_res.metrics),
            "v1_checks": _format_checks(v1_run_res.checks, lang),
            "v2_checks": _format_checks(v2_run_res.checks, lang),
        },
        api_key=api_key,
        lang=lang,
    )

    return DeepIterateResult(
        diagnosis=iter_resp.get("diagnosis", ""),
        expected_effect=iter_resp.get("expected_effect", ""),
        caution=iter_resp.get("caution", ""),
        v2_nl_res=v2_nl_res,
        v2_run_res=v2_run_res,
        verdict=cmp_resp.get("verdict", "tradeoff"),
        headline=cmp_resp.get("headline", ""),
        compare_md=cmp_resp.get("review_md", ""),
    )
