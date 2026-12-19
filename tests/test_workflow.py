import json
from dataclasses import dataclass

from simplequant.llm.config import LLMConfig
from simplequant.llm.providers import Provider
from simplequant.llm.workflow import (
    build_factor,
    check_data_readiness,
    collect_inventory,
    compile_strategy,
    confirm_and_save_factor,
    plan_research,
)
from simplequant.stocks import custom_factors
from simplequant.stocks.factors import FACTORS
from simplequant.stocks.store import StockStore


class _FakeProvider(Provider):
    def __init__(self, replies):
        super().__init__(LLMConfig())
        self._replies = list(replies)
        self.calls = []

    def chat(self, system: str, messages: list[dict], schema: dict | None = None) -> str:
        self.calls.append((system, messages, schema))
        if not self._replies:
            raise AssertionError("No fake reply left")
        r = self._replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)


@dataclass
class _FakeMeta:
    id: str
    symbol: str
    name: str
    source: str = "akshare"
    freq: str = "1d"
    adjust: str = "qfq"
    start: str = "2020-01-01"
    end: str = "2025-12-31"


def test_collect_inventory_reads_datasets_and_factors(tmp_path):
    store = StockStore(tmp_path / "stocks")
    fdir = tmp_path / "factors"
    custom_factors.save_factor(
        name="乖离率测试",
        code='def factor(p):\n    return p["close"] / p["close"].rolling(20, min_periods=15).mean() - 1\n',
        direction=-1,
        desc="20日乖离率",
        store_dir=fdir,
    )
    inv = collect_inventory(store=store, factor_dir=fdir, metas=[_FakeMeta("id1", "510300", "沪深300ETF")])
    assert len(inv["datasets"]) == 1
    assert inv["datasets"][0]["symbol"] == "510300"
    assert any(f["name"] == "乖离率测试" for f in inv["custom_factors"])
    assert any(u["key"] == "hs300" and u["ready"] is False for u in inv["universes"])


def test_timing_plan_compile_and_missing_symbol(tmp_path):
    plan_json = {
        "kind": "timing",
        "summary": "沪深300ETF双均线择时",
        "symbols": ["510300"],
        "universe": "",
        "start": "",
        "end": "",
        "need_new_factor": False,
        "factor_request": "",
        "strategy_prompt": "510300 20日均线上穿60日均线买入，下穿卖出",
        "unsupported": [],
    }
    rule_json = {
        "name": "双均线",
        "understood": "20日均线上穿60日均线买入，下穿卖出",
        "symbols": ["510300"],
        "unsupported": [],
        "buy": {"logic": "all", "conditions": [
            {"left": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 20}], "value": 0},
             "op": "cross_above",
             "right": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 60}], "value": 0},
             "days": 1}
        ]},
        "sell": {"logic": "all", "conditions": [
            {"left": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 20}], "value": 0},
             "op": "cross_below",
             "right": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 60}], "value": 0},
             "days": 1}
        ]},
        "position_pct": 95,
        "cooldown": 0,
        "scale": {"adds": 0, "when": "none", "pct": 0},
    }
    prov = _FakeProvider([plan_json, rule_json])
    inv = {"datasets": [], "universes": [], "custom_factors": []}
    plan = plan_research("帮我回测510300双均线", prov, inv)
    assert plan.ok and plan.kind == "timing"

    nl_res = compile_strategy(plan, prov)
    assert nl_res.ok

    readiness = check_data_readiness(plan, nl_res.spec, inv, metas=[])
    assert not readiness.ready
    assert readiness.status == "missing_symbol"
    assert readiness.missing_symbols == ["510300"]

    ready_metas = [_FakeMeta("id_300", "510300", "沪深300ETF")]
    readiness_ok = check_data_readiness(plan, nl_res.spec, inv, metas=ready_metas)
    assert readiness_ok.ready
    assert readiness_ok.status == "ready"
    assert readiness_ok.resolved_metas[0].symbol == "510300"


def test_selection_new_factor_requires_confirm_before_save(tmp_path):
    fdir = tmp_path / "factors"
    plan_json = {
        "kind": "selection",
        "summary": "自定义20日乖离率选股",
        "symbols": [],
        "universe": "hs300",
        "start": "",
        "end": "",
        "need_new_factor": True,
        "factor_request": "20日均线乖离率，越低越超跌",
        "strategy_prompt": "在沪深300中用该自定义因子每月选前10只",
        "unsupported": [],
    }
    factor_json = {
        "name": "20日乖离率",
        "understood": "收盘价相对20日均线的偏离度",
        "unsupported": [],
        "code": 'def factor(p):\n    return p["close"] / p["close"].rolling(20, min_periods=15).mean() - 1\n',
        "direction": "lower",
        "desc": "20日均线乖离率",
    }
    sel_json = {
        "name": "乖离率月度选股",
        "understood": "使用自定义乖离率因子每月选前10只",
        "unsupported": [],
        "universe": "hs300",
        "factors": [{"key": "ep", "weight": 1.0, "direction": 1}],
        "top_n": 10,
        "rebalance": "monthly",
        "rebalance_days": 20,
        "exclude_st": True,
        "min_list_days": 250,
        "position_pct": 95,
        "weighting": "manual",
        "neutralize_industry": False,
        "neutralize_size": False,
    }
    prov = _FakeProvider([plan_json, factor_json, sel_json])
    inv = {"datasets": [], "universes": [{"key": "hs300", "kind": "stock", "ready": True, "start": "2020-01-01", "end": "2025-12-31"}], "custom_factors": []}

    plan = plan_research("写一个20日乖离率因子并在沪深300回测", prov, inv)
    assert plan.ok and plan.need_new_factor

    f_res = build_factor(plan, prov)
    assert f_res.ok
    # 未确认前绝不写入磁盘
    assert custom_factors.list_factors(fdir) == {}

    key = confirm_and_save_factor(f_res, store_dir=fdir)
    try:
        assert key in custom_factors.list_factors(fdir)
        assert key in FACTORS
        nl_res = compile_strategy(plan, prov, extra_factor=(key, f_res.name))
        assert nl_res.ok
        assert any(f["key"] == key for f in nl_res.spec["factors"])
    finally:
        custom_factors.delete_factor(key, store_dir=fdir)


def test_cb_routing_and_non_quant_rejection():
    cb_plan = {
        "kind": "cb",
        "summary": "可转债双低策略",
        "symbols": [],
        "universe": "cb",
        "start": "",
        "end": "",
        "need_new_factor": True,
        "factor_request": "双低加剩余年限因子",
        "strategy_prompt": "可转债全市场每月选双低前15只",
        "unsupported": [],
    }
    cb_factor = {
        "name": "转债综合分",
        "understood": "双低与剩余年限组合",
        "unsupported": [],
        "code": 'def factor(p):\n    return p["double_low"]\n',
        "direction": "lower",
        "desc": "双低",
    }
    reject_plan = {
        "kind": "timing",
        "summary": "",
        "symbols": [],
        "universe": "",
        "start": "",
        "end": "",
        "need_new_factor": False,
        "factor_request": "",
        "strategy_prompt": "",
        "unsupported": ["仅支持量化策略研究与回测，不支持个股推荐。"],
    }
    prov = _FakeProvider([cb_plan, cb_factor, reject_plan])
    inv = {"datasets": [], "universes": [], "custom_factors": []}

    p_cb = plan_research("做个可转债双低自定义因子回测", prov, inv)
    assert p_cb.ok and p_cb.kind == "cb" and p_cb.universe == "cb"
    f_cb = build_factor(p_cb, prov)
    assert f_cb.ok
    # 确认传入了可转债字段提示词
    assert "double_low" in prov.calls[1][0]

    p_rej = plan_research("明天买哪只股票能涨停", prov, inv)
    assert not p_rej.ok
    assert p_rej.unsupported


def test_default_broker_matches_workbench_presets():
    from simplequant.engine import COST_PRESETS
    from simplequant.llm.workflow import default_broker

    bt = default_broker("timing")
    assert bt.cash == 100_000.0
    assert bt.commission == COST_PRESETS["etf"]["commission"]
    assert bt.stamp_duty == COST_PRESETS["etf"]["stamp_duty"]
    assert bt.slippage == 0.0005

    sel = default_broker("selection")
    assert sel.cash == 1_000_000.0
    assert sel.commission == COST_PRESETS["stock"]["commission"]
    assert sel.stamp_duty == COST_PRESETS["stock"]["stamp_duty"]

    cb = default_broker("cb")
    assert cb.cash == 1_000_000.0
    assert cb.commission == COST_PRESETS["bond"]["commission"]
    assert cb.stamp_duty == COST_PRESETS["bond"]["stamp_duty"]


def test_timing_backtest_matches_direct_run_without_warmup(tmp_path, monkeypatch):
    import numpy as np
    import pandas as pd
    from simplequant import strategies
    from simplequant.data import library
    from simplequant.engine.runner import run_backtest
    from simplequant.llm.nl import NLResult
    from simplequant.llm.workflow import DataReadiness, ResearchPlan, default_broker, run_research_backtest

    lib_dir = tmp_path / "lib"
    for fn in (library.save, library.load, library.exists, library.list_datasets, library.delete):
        monkeypatch.setattr(fn, "__defaults__", (lib_dir,))
    monkeypatch.setattr(library, "LIB_DIR", lib_dir)

    idx = pd.bdate_range("2022-01-03", periods=260)
    close = pd.Series(10.0 + np.sin(np.linspace(0, 12, len(idx))) * 1.5 + np.linspace(0, 2, len(idx)), index=idx)
    df = pd.DataFrame({
        "open": close * 0.999,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": 1_000_000.0,
    }, index=idx)
    meta = library.DatasetMeta(
        id=library.make_id("akshare", "510300", "1d", "hfq", str(idx[0].date()), str(idx[-1].date())),
        name="沪深300ETF", symbol="510300", source="akshare", freq="1d", adjust="hfq",
    )
    meta = library.save(df, meta)

    spec = {
        "kind": "rule",
        "rule": {
            "buy": {"logic": "all", "conditions": [
                {"left": {"ind": "sma", "params": {"period": 5}}, "op": "cross_above",
                 "right": {"ind": "sma", "params": {"period": 20}}}
            ]},
            "sell": {"logic": "all", "conditions": [
                {"left": {"ind": "sma", "params": {"period": 5}}, "op": "cross_below",
                 "right": {"ind": "sma", "params": {"period": 20}}}
            ]},
            "position_pct": 95, "cooldown": 0,
        },
    }
    start_s, end_s = str(idx[60].date()), str(idx[-1].date())
    plan = ResearchPlan(kind="timing", summary="双均线测试", symbols=["510300"])
    nl_res = NLResult(spec=spec, name="双均线", understood="5日上穿20日")
    readiness = DataReadiness(ready=True, status="ready", resolved_metas=[meta], start=start_s, end=end_s)

    ai_res = run_research_backtest(plan, nl_res, readiness)
    br = default_broker("timing")
    cls, params = strategies.resolve(spec)
    direct = run_backtest({"510300": df.loc[start_s:end_s]}, cls, params, broker=br, trade_start=None)

    assert ai_res.metrics["total_return"] == direct.metrics["total_return"]
    assert ai_res.metrics["max_drawdown"] == direct.metrics["max_drawdown"]
    assert ai_res.metrics["trades"] == direct.metrics["trades"]


def test_format_research_markdown_contains_sections():
    from simplequant.llm.nl import NLResult
    from simplequant.llm.workflow import ResearchPlan, ResearchRunResult, default_broker, format_research_markdown

    plan = ResearchPlan(kind="timing", summary="沪深300ETF双均线择时", symbols=["510300"])
    nl_res = NLResult(spec={"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20}},
                      name="双均线", understood="5日上穿20日买入")
    run_res = ResearchRunResult(
        kind="timing", name="双均线", spec=nl_res.spec, spec_text="5日均线上穿20日均线",
        metrics={"total_return": 0.1234, "cagr": 0.056, "benchmark_return": 0.04, "max_drawdown": -0.08,
                 "sharpe": 1.15, "trades": 6},
        checks=[{"level": "warn", "key": "cred.few_trades", "args": {"n": 6}}],
        result=None, start="2023-01-01", end="2025-12-31", broker=default_broker("timing"),
    )
    md = format_research_markdown("回测510300双均线", plan, None, nl_res, run_res, "- 样本量偏少。", lang="zh")
    assert "# 双均线" in md
    assert "12.34%" in md
    assert "5日均线上穿20日均线" in md
    assert "样本量偏少" in md


def test_run_deep_iteration_v1_to_v2(tmp_path, monkeypatch):
    import numpy as np
    import pandas as pd
    from simplequant.data import library
    from simplequant.llm import hosted
    from simplequant.llm.nl import NLResult
    from simplequant.llm.workflow import (
        DataReadiness,
        ResearchPlan,
        run_deep_iteration,
        run_research_backtest,
    )

    lib_dir = tmp_path / "lib"
    for fn in (library.save, library.load, library.exists, library.list_datasets, library.delete):
        monkeypatch.setattr(fn, "__defaults__", (lib_dir,))
    monkeypatch.setattr(library, "LIB_DIR", lib_dir)

    idx = pd.bdate_range("2022-01-03", periods=260)
    close = pd.Series(10.0 + np.sin(np.linspace(0, 14, len(idx))) * 1.5 + np.linspace(0, 2, len(idx)), index=idx)
    df = pd.DataFrame({
        "open": close * 0.999, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1_000_000.0,
    }, index=idx)
    meta = library.DatasetMeta(
        id=library.make_id("akshare", "510300", "1d", "hfq", str(idx[0].date()), str(idx[-1].date())),
        name="沪深300ETF", symbol="510300", source="akshare", freq="1d", adjust="hfq",
    )
    meta = library.save(df, meta)

    v1_spec = {
        "kind": "rule",
        "rule": {
            "buy": {"logic": "all", "conditions": [
                {"left": {"ind": "sma", "params": {"period": 5}}, "op": "cross_above",
                 "right": {"ind": "sma", "params": {"period": 20}}}
            ]},
            "sell": {"logic": "all", "conditions": [
                {"left": {"ind": "sma", "params": {"period": 5}}, "op": "cross_below",
                 "right": {"ind": "sma", "params": {"period": 20}}}
            ]},
            "position_pct": 95, "cooldown": 0,
        },
    }
    start_s, end_s = str(idx[60].date()), str(idx[-1].date())
    plan = ResearchPlan(kind="timing", summary="双均线测试", symbols=["510300"])
    nl_res = NLResult(spec=v1_spec, name="双均线", understood="5日上穿20日")
    readiness = DataReadiness(ready=True, status="ready", resolved_metas=[meta], start=start_s, end=end_s)
    v1_run = run_research_backtest(plan, nl_res, readiness)

    v2_draft = {
        "name": "双均线V2",
        "understood": "增加8%移动止损",
        "symbols": ["510300"],
        "unsupported": [],
        "buy": {"logic": "all", "conditions": [
            {"left": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 5}], "value": 0},
             "op": "cross_above",
             "right": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 20}], "value": 0},
             "days": 1}
        ]},
        "sell": {"logic": "any", "conditions": [
            {"left": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 5}], "value": 0},
             "op": "cross_below",
             "right": {"kind": "indicator", "ind": "sma", "line": "", "params": [{"name": "period", "value": 20}], "value": 0},
             "days": 1},
            {"left": {"kind": "indicator", "ind": "dd_from_high", "line": "", "params": [], "value": 0},
             "op": ">",
             "right": {"kind": "value", "ind": "close", "line": "", "params": [], "value": 8},
             "days": 1},
        ]},
        "position_pct": 95, "cooldown": 0, "scale": {"adds": 0, "when": "none", "pct": 0},
    }
    monkeypatch.setattr(hosted, "deep_iterate", lambda *a, **kw: {
        "diagnosis": "V1 缺乏移动止盈", "expected_effect": "控制回撤", "caution": "可能过早止盈", "draft": v2_draft,
    })
    monkeypatch.setattr(hosted, "deep_compare", lambda *a, **kw: {
        "verdict": "adopt_v2", "headline": "V2 回撤控制更佳", "review_md": "- V2 增加了 8% 移动止盈。",
    })

    deep = run_deep_iteration(plan, v1_run, readiness, api_key="sq-test", preference="控制回撤")
    assert deep.diagnosis == "V1 缺乏移动止盈"
    assert deep.verdict == "adopt_v2"
    assert deep.v2_run_res.broker == v1_run.broker
    assert "total_return" in deep.v2_run_res.metrics


def test_confirm_and_save_factor_truncates_long_name_and_desc(tmp_path):
    import re
    from simplequant.llm.nl import NLResult

    fdir = tmp_path / "factors"
    long_res = NLResult(
        spec={
            "kind": "factor",
            "code": 'def factor(p):\n    return p["close"] / p["close"].rolling(20, min_periods=15).mean() - 1\n',
            "direction": -1,
            "desc": "这是一个非常非常长的自定义因子中文描述，用来测试保存时是否会自动截断以免触发托管白名单长度限制",
        },
        name="这是一个超过十二个字的超长中文因子名称",
        understood="测试",
    )
    key = confirm_and_save_factor(long_res, store_dir=fdir)
    try:
        saved = custom_factors.list_factors(fdir)[key]
        assert len(saved["name"]) <= 10
        assert len(saved["desc"]) <= 10
        cjk_name = len(re.findall(r"[\u4e00-\u9fff]", saved["name"]))
        cjk_desc = len(re.findall(r"[\u4e00-\u9fff]", saved["desc"]))
        assert 2 * cjk_name + cjk_desc <= 30
    finally:
        custom_factors.delete_factor(key, store_dir=fdir)
