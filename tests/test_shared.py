"""ui/shared.py：与界面框架无关的页面逻辑"""

import ast
from pathlib import Path

import pandas as pd

from ui import shared

ROOT = Path(__file__).resolve().parents[1]


def test_no_ui_framework_imports():
    tree = ast.parse((ROOT / "ui" / "shared.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not mods & {"streamlit", "nicegui"}


def test_parse_symbols():
    assert shared.parse_symbols(["510300"], " 159915，510300, 518880 ,") == ["510300", "159915", "518880"]
    assert shared.parse_symbols([], "") == []


def test_slice_prices_includes_end_day():
    idx = pd.date_range("2024-01-01 09:31", periods=3 * 240, freq="min")
    df = pd.DataFrame({"close": range(len(idx))}, index=idx)
    out = shared.slice_prices({"x": df}, (pd.Timestamp("2024-01-01").date(), pd.Timestamp("2024-01-01").date()))
    assert out["x"].index.min().date() == out["x"].index.max().date() == pd.Timestamp("2024-01-01").date()
    assert len(out["x"]) > 0


def test_presets_clean_roundtrip():
    for key, make in shared.PRESETS.items():
        rule = make()
        cleaned = shared.clean(rule)
        assert all("_id" not in c for side in ("buy", "sell") for c in cleaned[side]["conditions"]), key
        assert all("_id" in c for side in ("buy", "sell") for c in rule[side]["conditions"]), key   # 原规则不被改
        again = shared.with_ids(cleaned)
        assert shared.clean(again) == cleaned


def test_formatting():
    assert shared.fmt_metric("total_return", 0.1234) == "12.34%"
    assert shared.fmt_metric("final_value", 123456.7) == "123,457"
    assert shared.fmt_metric("sharpe", float("nan")) == "—"
    assert shared.export_filename("模板：双均线 / MA") == "双均线_MA.py"
    assert shared.export_filename("：") == "strategy.py"


def test_tables_translate(tmp_path):
    orders = pd.DataFrame({"side": ["buy", "sell"], "price": [1.0, 1.1]})
    zh, en = shared.orders_table(orders, "zh"), shared.orders_table(orders, "en")
    assert list(zh.columns) != list(en.columns)
    assert zh.iloc[0, 0] != "buy" and en.iloc[0, 0] != "buy"


def test_asset_names_tell_same_symbol_apart():
    """同一代码的后复权与不复权数据在回测里是两个标的（第七期录屏发现组合回测只剩一份）"""
    from simplequant.data.library import DatasetMeta
    from simplequant.engine.limits import _code6
    from simplequant.engine.market import symbol_of
    metas = [DatasetMeta(id="a", name="515080", symbol="515080", source="akshare", freq="1d", adjust="hfq",
                         start="2020-01-02", end="2026-09-30"),
             DatasetMeta(id="b", name="515080", symbol="515080", source="akshare", freq="1d", adjust="",
                         start="2020-01-02", end="2026-09-30"),
             DatasetMeta(id="c", name="510300 沪深300ETF", symbol="510300", source="akshare", freq="1d", adjust="hfq",
                         start="2020-01-02", end="2026-09-30")]
    by_id = {m.id: m for m in metas}
    names = shared.asset_names(by_id, ["a", "b", "c"], "zh")
    assert len(set(names.values())) == 3
    assert names["c"] == "510300 沪深300ETF"                         # 不重名的不变
    assert "不复权" in names["b"] and "后复权" in names["a"]
    assert all(_code6(n) == symbol_of(n) == "515080" for n in (names["a"], names["b"]))   # 仍能识别代码
    assert shared.asset_names(by_id, ["a", "c"], "zh") == {"a": "515080", "c": "510300 沪深300ETF"}


def test_data_sources_and_fallback():
    """回测报告注明数据来源；东方财富连不上改用新浪的股票数据要提醒复权口径不同"""
    from simplequant.data.library import DatasetMeta
    em = DatasetMeta(id="a", name="510300", symbol="510300", source="akshare", freq="1d", adjust="hfq",
                     extra={"asset": "etf", "provider": "eastmoney"})
    sina = DatasetMeta(id="b", name="600519", symbol="600519", source="akshare", freq="1d", adjust="hfq",
                       extra={"asset": "stock", "provider": "sina+factors"})
    old = DatasetMeta(id="c", name="510500", symbol="510500", source="akshare", freq="1d", adjust="")
    csv = DatasetMeta(id="d", name="X", symbol="X", source="csv", freq="1d", adjust="hfq")
    assert shared.data_source_text(em, "zh") == "东方财富 · 后复权（加法）"       # 改为等比之前下载的
    assert shared.data_source_text(em, "en") == "Eastmoney · Back-adjusted (additive)"
    new = DatasetMeta(id="f", name="600519", symbol="600519", source="akshare", freq="1d", adjust="hfq",
                      extra={"asset": "stock", "provider": "eastmoney+factors", "adjust_method": "ratio"})
    assert shared.data_source_text(new, "zh") == "东方财富·不复权 × BaoStock 复权因子 · 后复权"
    assert shared.data_source_text(sina, "zh") == "新浪财经·等比复权 · 后复权"
    assert shared.data_source_text(old, "zh") == "AKShare · 不复权"          # 旧数据没记录接口
    assert shared.data_source_text(csv, "zh") == "CSV 导入"
    assert shared.sina_fallback(sina) and not shared.sina_fallback(em) and not shared.sina_fallback(old)
    idx = DatasetMeta(id="e", name="000300", symbol="000300", source="akshare", freq="1d", adjust="",
                      extra={"asset": "index", "provider": "sina"})
    assert not shared.sina_fallback(idx)                                      # 指数本来就先用新浪

    assert shared.sources_line({}, "zh") == ""
    assert shared.sources_line({"A": "东方财富 · 后复权", "B": "东方财富 · 后复权"}, "zh") == "数据来源：东方财富 · 后复权"
    line = shared.sources_line({"A": "东方财富 · 后复权", "B": "新浪财经 · 后复权"}, "zh")
    assert line == "数据来源：东方财富 · 后复权：A；新浪财经 · 后复权：B"
    many = shared.sources_line({str(i): "东方财富 · 后复权" for i in range(8)} | {"Z": "新浪财经 · 后复权"}, "en")
    assert many == "Data source: 东方财富 · 后复权: 8 assets; 新浪财经 · 后复权: Z"


def test_spec_matching_ignores_name_and_broker():
    """比较策略只看规则：名称、资金不同算同一个；同规则多个已保存时优先同名；模拟账户含暂停的、读坏的跳过"""
    from types import SimpleNamespace
    a = {"kind": "template", "template": "rsi", "params": {"n": 14}}
    saved = {"甲": dict(a), "RSI": {**a, "broker": {"cash": 5e4}}, "别的": {**a, "params": {"n": 6}}}
    assert shared.saved_name({**a, "name": "RSI"}, saved) == "RSI"
    assert shared.saved_name(a, saved) == "甲"
    assert shared.saved_name({**a, "params": {"n": 20}}, saved) is None

    class Broken:
        @property
        def spec(self):
            raise OSError("坏了")
    accs = [SimpleNamespace(spec={**a, "name": "x"}), SimpleNamespace(spec=saved["别的"]), Broken()]
    assert shared.paper_count(a, accs) == 1


def test_spec_key_fills_template_defaults():
    """模板参数没写（用默认值）、写全默认值、整数写成小数，都算同一个策略；参数真的不同时不算"""
    a = {"kind": "template", "template": "sma_cross", "params": {}}
    assert shared.spec_key(a) == shared.spec_key({**a, "params": {"fast": 5, "slow": 20.0, "position_pct": 95}})
    assert shared.spec_key(a) != shared.spec_key({**a, "params": {"fast": 7}})
    assert shared.spec_key({"kind": "template", "template": "no_such", "params": {}}) != shared.spec_key(a)


def test_timing_verify():
    """择时策略做过的检验：回测与策略规则相同才算随回测完成的几项；参数优化、滚动优化按各自的策略比对"""
    a = {"kind": "template", "template": "sma_cross", "params": {}}
    b = {**a, "params": {"fast": 7}}
    bt = {"result": object(), "spec": a, "checks": [{"key": "cred.random_ok"}, {"key": "cred.trades_few"}]}
    assert shared.timing_verify(a, bt, {}) == {"credibility": True, "random": True, "optimize": False, "walkforward": False}
    assert shared.timing_verify(b, bt, {}) is None                       # 回测的是另一组参数
    assert shared.timing_verify(a, {**bt, "phase_pending": {"n": 1, "of": 3}}, {})["phase"] is False
    bt["checks"].append({"key": "cred.phase_ok"})
    opt = {"result": {"spec": {**a, "name": "x"}}, "wf": ("res",), "wf_spec": b}
    assert shared.timing_verify(a, bt, opt) == {"credibility": True, "random": True, "phase": True,
                                                "optimize": True, "walkforward": False}
    assert shared.timing_verify(b, {}, opt) == {"optimize": False, "walkforward": True}
    opt["result"]["best_spec"] = b                   # 以最优参数回测：选出的组合也算做过参数优化
    assert shared.timing_verify(b, {}, opt) == {"optimize": True, "walkforward": True}


def test_progress_steps():
    """四步进度：完成的打勾，第一个没完成的是「建议下一步」；验证要做过参数优化或滚动优化才算完成"""
    def run(**kw):
        args = dict(saved="RSI", dirty=False, ret=0.4422, verify=None, paper=0) | kw
        return {s["key"]: s for s in shared.progress_steps("zh", **args)}

    s = run(verify={"credibility": True, "random": True, "phase": True, "optimize": False, "walkforward": False})
    assert [s[k]["done"] for k in shared.PROGRESS_STEPS] == [True, True, False, False]
    assert s["setup"]["v"] == "已保存" and "RSI" in s["setup"]["title"]
    assert s["backtest"]["v"] == "44.22%"
    assert s["verify"]["next"] and s["verify"]["k"] == "建议下一步 · 03" and s["verify"]["v"] == "验证"
    assert "3 / 5 项" in s["verify"]["title"]
    assert s["paper"]["v"] == "—" and not s["paper"]["next"]

    s = run(verify={"credibility": True, "optimize": True}, paper=2)
    assert all(x["done"] for x in s.values()) and not any(x["next"] for x in s.values())
    assert s["verify"]["v"] == "2 / 2 项" and s["paper"]["v"] == "2 个账户"

    s = run(dirty=True)                         # 有改动未保存：第一步没完成，建议先保存
    assert s["setup"]["next"] and "有改动未保存" in s["setup"]["title"]
    s = run(saved=None, ret=None)
    assert s["setup"]["next"] and s["backtest"]["v"] == "未运行" and not s["backtest"]["done"]
    assert run(verify=None)["verify"]["title"] == "03 验证"     # 不知道做了哪些：只写步骤名
    en = {x["key"]: x for x in shared.progress_steps("en", None, False, None, None, 0)}
    assert en["setup"]["k"] == "Suggested next · 01" and en["backtest"]["k"] == "02 Backtest"

    s = run(saved=None, current="verify", verify={"credibility": True, "optimize": True})
    assert [k for k, item in s.items() if item["current"]] == ["verify"]
    assert s["verify"]["done"] and s["verify"]["v"] == "2 / 2 项"
    assert not any(item["next"] for item in s.values())


# ---------------- 两次运行对比 ----------------
def _run(spec, **metrics):
    return {"spec": spec, "metrics": metrics}


def test_run_diff_same_strategy():
    spec = {"kind": "template", "template": "rsi_reversion", "params": {}}
    assert shared.run_diff(_run(spec), _run({**spec, "name": "改了名字"}), "zh") == ["策略未改动"]


def test_run_diff_template_param_and_defaults():
    old = {"kind": "template", "template": "rsi_reversion", "params": {}}
    same = {"kind": "template", "template": "rsi_reversion", "params": {"low": 30.0}}   # 写上默认值 = 没改
    assert shared.run_diff(_run(old), _run(same), "zh") == ["策略未改动"]
    new = {"kind": "template", "template": "rsi_reversion", "params": {"low": 25}}
    assert shared.run_diff(_run(old), _run(new), "zh") == ["超卖线（低于则买入） 30 → 25"]


def test_run_diff_switch_strategy():
    old = {"kind": "template", "template": "rsi_reversion"}
    assert shared.run_diff(_run(old), _run({"kind": "template", "template": "sma_cross"}), "zh") == \
        ["策略：RSI 超买超卖 → 双均线交叉"]
    rule = {"kind": "rule", "rule": shared.PRESETS["rsi"]()}
    assert shared.run_diff(_run(old), _run(rule), "en") == ["Strategy: RSI mean reversion → Rule strategy"]


def test_run_diff_rule_condition_added():
    import copy
    from simplequant.rules import make_ind
    r1 = shared.PRESETS["rsi"]()
    r2 = copy.deepcopy(r1)
    r2["buy"]["conditions"].append(shared.cond(make_ind("close"), ">", make_ind("sma", period=60)))
    out = shared.run_diff(_run({"kind": "rule", "rule": r1}), _run({"kind": "rule", "rule": r2}), "zh")
    assert len(out) == 1 and out[0].startswith("买入：RSI(14) 上穿 30 → ") and "MA(60)" in out[0]


def test_run_diff_selection_factor_added():
    s1 = {"kind": "selection", "universe": "hs300", "factors": [{"key": "ep", "weight": 1, "direction": 1}],
          "top_n": 10, "rebalance": "monthly", "position_pct": 95}
    s2 = {**s1, "factors": s1["factors"] + [{"key": "roe", "weight": 1, "direction": 1}]}
    out = shared.run_diff(_run(s1), _run(s2), "zh")
    assert len(out) == 1 and out[0].startswith("因子：") and "ROE" in out[0].split(" → ")[1]
    # 改的是说明里没写的设置：仍然说「有改动」，不说「未改动」
    assert shared.run_diff(_run(s1), _run({**s1, "cost": 0.001}), "zh") == ["策略的其他设置有改动"]


def test_run_diff_selection_only_changed_parts():
    """一段说明里只改了一项（持有数）：只写这一项，不整段重复"""
    s1 = {"kind": "selection", "universe": "hs300", "factors": [{"key": "ep", "weight": 1, "direction": 1}],
          "top_n": 10, "rebalance": "monthly", "position_pct": 95}
    assert shared.run_diff(_run(s1), _run({**s1, "top_n": 20}), "zh") == ["选股：持有前 10 只 → 持有前 20 只"]


def test_run_diff_setup():
    """策略之外的设置（数据、区间、资金）：逐项写出改了的，策略没改仍写「策略未改动」"""
    spec = {"kind": "template", "template": "rsi_reversion"}
    old = {"spec": spec, "setup": {"data": "沪深300ETF", "range": "2020-01-01 ~ 2024-12-31", "broker": "10 万"}}
    new = {"spec": spec, "setup": {"data": "沪深300ETF", "range": "2018-01-01 ~ 2024-12-31", "broker": "10 万"}}
    assert shared.run_diff(old, new, "zh") == ["策略未改动", "区间：2020-01-01 ~ 2024-12-31 → 2018-01-01 ~ 2024-12-31"]
    assert shared.run_diff(old, {"spec": spec, "setup": {**old["setup"], "broker": "1 万"}}, "en")[1] == \
        "Capital & costs: 10 万 → 1 万"
    assert shared.run_diff(old, old, "zh") == ["策略未改动"]


def test_run_diff_without_metrics():
    spec = {"kind": "template", "template": "rsi_reversion"}
    assert shared.run_diff(_run(spec, cagr=0.1), _run(spec, cagr=0.2), "zh", metrics=False) == ["策略未改动"]


def test_push_run_keeps_latest():
    runs = []
    for i in range(7):
        shared.push_run(runs, {"no": i})
    assert [r["no"] for r in runs] == [6, 5, 4, 3, 2]


def test_run_diff_metrics():
    spec = {"kind": "template", "template": "rsi_reversion"}
    out = shared.run_diff(_run(spec, cagr=0.10, max_drawdown=-0.20), _run(spec, cagr=0.123, max_drawdown=-0.185), "zh")
    assert out == ["策略未改动", "年化收益率 10.0% → 12.3%（+2.3 个百分点），最大回撤 -20.0% → -18.5%（+1.5 个百分点）"]
    out = shared.run_diff(_run(spec, cagr=0.10), _run(spec, cagr=0.1001), "en")
    assert out[1] == "CAGR 10.0% → 10.0% (unchanged)"


def test_run_diff_skips_missing_metrics():
    spec = {"kind": "template", "template": "rsi_reversion"}
    out = shared.run_diff(_run(spec, cagr=float("nan"), max_drawdown=-0.2), _run(spec, cagr=0.1), "zh")
    assert out == ["策略未改动"]                      # 一边是 NaN、一边没有：都不比
    assert shared.run_diff({}, {}, "zh") == ["策略未改动"]


def test_real_orders_handles_tz_aware_prices_and_duplicate_index():
    """行情索引带时区、成交时间无时区（或存在重复时间戳）时，real_orders 正常换算不报 TypeError"""
    idx = pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"]).tz_localize("Asia/Shanghai")
    prices = {
        "A": pd.DataFrame({
            "close": [10.0, 20.0, 22.0],
            "raw_close": [5.0, 10.0, 11.0],
        }, index=idx)
    }
    orders = pd.DataFrame({
        "time": [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")],
        "symbol": ["A", "A"],
        "side": ["buy", "sell"],
        "size": [100.0, 100.0],
        "price": [20.0, 22.0],
    })
    out = shared.real_orders(orders, prices)
    assert out["size"].tolist() == [200.0, 200.0]
    assert out["price"].tolist() == [10.0, 11.0]

