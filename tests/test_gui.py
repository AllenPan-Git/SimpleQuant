"""NiceGUI 界面测试"""

import asyncio
import importlib
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from nicegui import ui
from nicegui.testing import User

from simplequant import strategies
from simplequant.data import library, names
from gui import state
from gui.layout import PAGES
from conftest import make_prices

pytestmark = pytest.mark.nicegui_main_file(str(Path(__file__).with_name("gui_main.py")))


def patch_page(monkeypatch, route: str, name: str, value):
    """替换某个页面模块里的全局名字。
    NiceGUI 的测试工具在每个测试后会把页面模块从 sys.modules 删掉，测试里 import 到的可能是新的一份，
    而 gui.app 注册的页面函数还用着旧的那份；所以按路由找到页面函数实际使用的全局变量来改。"""
    monkeypatch.setitem(routes()[route].__globals__, name, value)


def routes() -> dict:
    """gui.app 里注册的路由 → 页面函数（gui 包被重新导入后没有 app 属性，所以从 sys.modules 取）"""
    import sys
    import gui.app  # noqa: F401  首次导入
    return sys.modules["gui.app"].ROUTES


async def settle():
    """ui.refreshable 的 refresh() 在下一轮事件循环才重画；点击后先等它画完再操作新控件"""
    for _ in range(3):
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """每个测试：界面状态清空；保存的策略写到临时目录；首页「经典界面已移除」提示与侧栏回到默认"""
    from nicegui import app
    for k in ("ui", "side_open", "ui_switch_seen"):
        app.storage.general.pop(k, None)
    state.reset()
    d = tmp_path / "strategies"
    for fn in (strategies.save_strategy, strategies.list_strategies, strategies.delete_strategy,
               strategies.strategy_brokers):
        monkeypatch.setattr(fn, "__defaults__", (d,))
    from simplequant.stocks import custom_factors
    monkeypatch.setattr(custom_factors, "FACTOR_DIR", tmp_path / "factors")
    from simplequant import allocation
    monkeypatch.setattr(allocation, "ROOT", tmp_path / "allocation")      # 风险测评与配置设置
    custom_factors.load_all()
    yield
    for k in ("ui", "side_open", "ui_switch_seen"):
        app.storage.general.pop(k, None)
    state.reset()
    monkeypatch.undo()
    custom_factors.load_all()


@pytest.fixture
def lib_dir(tmp_path, monkeypatch):
    """本地数据库改到临时目录（lib_dir 是默认参数，只能改函数的默认值）"""
    d = tmp_path / "lib"
    for fn in (library.save, library.load, library.exists, library.list_datasets, library.delete):
        monkeypatch.setattr(fn, "__defaults__", (d,))
    monkeypatch.setattr(library, "LIB_DIR", d)             # 替换旧数据（replace / resolve）调用时才读目录
    monkeypatch.setattr(names, "fetch", lambda: names_table())     # 数据页后台补简称：不连 BaoStock
    return d


def names_table():
    return pd.DataFrame({"code": ["sh.601318"], "name": ["中国平安"], "type": ["1"]})


def test_every_gui_text_key_exists():
    """新界面代码里 t("…") 用到的每个键都必须有中英文"""
    import re
    from simplequant.i18n import TEXT
    root = Path(__file__).resolve().parents[1] / "gui"
    keys = set()
    for f in root.rglob("*.py"):
        keys |= set(re.findall(r'\bt\("([\w.]+)"', f.read_text(encoding="utf-8")))
    assert len(keys) > 100
    missing = sorted(k for k in keys if k not in TEXT or not TEXT[k].get("en") or not TEXT[k].get("zh"))
    assert not missing, missing


async def test_home_migrate_card(user: User, tmp_path, monkeypatch):
    """打包版第一次运行：首页提示导入旧数据，点「导入」后复制并不再提示"""
    from simplequant import migrate
    src, dst = tmp_path / "old", tmp_path / "new"
    (src / "data_cache").mkdir(parents=True)
    (src / "data_cache" / "a.json").write_text("{}")
    monkeypatch.setattr(migrate, "DATA_ROOT", dst)
    monkeypatch.setattr(migrate, "MARK", dst / ".migrated")
    monkeypatch.setattr(migrate, "FROZEN", True)
    monkeypatch.setattr(migrate, "candidates", lambda: [src])
    await user.open("/")
    await user.should_see("导入旧版数据")
    user.find(marker="mig_go").click()
    assert await _wait(lambda: (dst / "data_cache" / "a.json").exists() and migrate.MARK.exists())
    await user.open("/")
    await user.should_not_see("导入旧版数据")


async def test_home(user: User, lib_dir, monkeypatch):
    from gui import history
    history.clear()
    patch_page(monkeypatch, "/", "list_accounts", lambda: [])
    await user.open("/")
    await user.should_see("开始新的工作")
    await user.should_see("本地尚无数据")
    await user.should_see(marker="home_sample")      # 第一次使用：介绍 + 用示例数据完成第一次回测
    await user.should_see("尚未创建模拟账户")
    user.find(marker="start:code").click()
    await user.should_see(marker="mode")
    assert state.strategy()["mode"] == "code"


@pytest.mark.parametrize("route", [r for r, _, _ in PAGES])
async def test_every_route_opens(user: User, route: str):
    await user.open(route)
    await user.should_see(marker="logo")


@pytest.mark.parametrize("route,tab", [("/strategy", "report"), ("/backtest", "report"), ("/optimize", "verify")])
async def test_old_routes_open_workbench(user: User, lib_dir, route, tab):
    """经典界面的旧地址（4.8 移除）转到择时工作台对应的地方：策略 → 展开设置区，回测 → 报告，参数优化 → 验证标签"""
    _save_prices()
    await user.open(route)
    await user.should_see(marker="timing_tabs")
    assert state.STATE.get("timing_tab") == tab
    assert user.find(marker="timing_tabs").elements.pop().value == tab
    assert "timing_open" not in state.STATE         # 工作台打开时已取走


async def test_nav_goes_to_page(user: User):
    await user.open("/")
    user.find(marker="nav:/data").click()
    await user.should_see("在线下载")
    user.find(marker="nav:/settings").click()
    await user.should_see(marker="llm_preset")


async def test_tools_page_entries(user: User, tmp_path, monkeypatch):
    """工具页：侧栏「工具」进入，切换后标签记住；选股页不再有个股概览、持仓诊断"""
    from simplequant.stocks import diagnosis as D
    monkeypatch.setattr(D, "HOLDINGS_FILE", tmp_path / "holdings.json")

    async def on_tab(tab):
        await user.should_see(marker="tools_tabs")
        assert user.find(marker="tools_tabs").elements.pop().value == tab
    await user.open("/selection")
    await user.should_not_see(marker="hd_query")          # 选股页不再有这两个标签
    await user.should_not_see(marker="ov_query")
    user.find(marker="nav:/tools").click()
    await on_tab("ov")
    user.find(marker="tools_tabs").elements.pop().set_value("hd")
    await settle()
    user.find(marker="nav:/settings").click()
    await user.should_see(marker="llm_preset")
    user.find(marker="nav:/tools").click()
    await on_tab("hd")                                    # 记住上次的标签






# ---------------- 数据页 ----------------
async def test_data_empty_library(user: User, lib_dir):
    await user.open("/data")
    await user.should_see("暂无数据")


async def test_data_import_csv_from_path(user: User, lib_dir, tmp_path):
    f = tmp_path / "demo_1d.csv"
    make_prices(n=60).reset_index().to_csv(f, index=False)
    await user.open("/data")
    user.find(marker="csv-mode").elements.pop().set_value("path")
    user.find("文件或文件夹路径").type(str(f)).trigger("keydown.enter")
    await user.should_see("识别为")            # 预览：识别出数据类型
    user.find("导入至本地数据库").click()
    await user.should_see("已导入 60 根 K 线")
    metas = library.list_datasets()
    assert [m.name for m in metas] == ["demo"] and metas[0].rows == 60


async def test_data_preview_serializes_csv_timestamps_with_timezone(user: User, lib_dir, tmp_path):
    from nicegui import json as nicegui_json
    from ui.shared import import_csv

    file = tmp_path / "timezone_1d.csv"
    prices = make_prices(n=20).tz_localize("Asia/Shanghai")
    prices.reset_index().to_csv(file, index=False)
    import_csv([file], None, "timezone")

    await user.open("/data")
    user.find(marker="data_lib_preview").elements.pop().set_value(True)
    await user.should_see(kind=ui.plotly, retries=30)
    chart = user.find(kind=ui.plotly).elements.pop()
    options = nicegui_json.loads(nicegui_json.dumps(chart.props["options"]))
    assert options["data"][0]["x"][0] == prices.index[0].isoformat()


async def test_data_download_uses_selected_options(user: User, lib_dir, monkeypatch):
    calls = []

    def fake_fetch(src, sym, start, end, **kw):
        calls.append((src, sym, start, end, kw))
        df = make_prices(n=20)
        return library.save(df, library.DatasetMeta(id=f"x_{sym}", name=kw["name"], symbol=sym, source=src, freq="1d"))
    patch_page(monkeypatch, "/data", "fetch_to_library", fake_fetch)

    await user.open("/data")
    await user.should_see("复权用于消除分红、送转等造成的价格跳变")
    user.find(marker="data_adjust_help_toggle").click()
    await user.should_see("不复权保留原始报价")
    user.find("其他代码（6 位，以逗号分隔）").type("159915，510300")
    user.find("下载至本地数据库").click()
    await user.should_see("159915：20 根 K 线")
    assert [c[1] for c in calls] == ["510300", "159915"]          # 常用 + 手填，去重保序
    assert calls[0][0] == "akshare" and calls[0][4]["adjust"] == "hfq" and calls[0][4]["asset"]
    assert len(library.list_datasets()) == 2


async def test_data_download_fills_security_name(user: User, lib_dir, monkeypatch):
    """手填的代码（不在热门列表里）下载后名称只有代码，后台用证券列表补上简称"""
    def fake_fetch(src, sym, start, end, **kw):
        return library.save(make_prices(n=20), library.DatasetMeta(id=f"x_{sym}", name=kw["name"], symbol=sym,
                                                                   source=src, freq="1d"))
    patch_page(monkeypatch, "/data", "fetch_to_library", fake_fetch)
    await user.open("/data")
    user.find("其他代码（6 位，以逗号分隔）").type("601318")
    user.find("下载至本地数据库").click()
    await user.should_see("601318：20 根 K 线")
    got = {}
    for _ in range(50):
        got = {m.symbol: m.name for m in library.list_datasets()}
        if got.get("601318") != "601318":
            break
        await asyncio.sleep(0.1)
    assert got == {"510300": "510300 沪深300ETF", "601318": "601318 中国平安"}


async def test_data_delete_asks_first(user: User, lib_dir):
    library.save(make_prices(n=20), library.DatasetMeta(id="x_1", name="甲", symbol="1", source="csv", freq="1d"))
    await user.open("/data")
    user.find("删除此数据").click()
    await user.should_see("取消")
    user.find("取消").click()
    await user.should_not_see("取消")
    assert len(library.list_datasets()) == 1
    user.find("删除此数据").click()
    await user.should_see(marker="confirm-delete")
    user.find(marker="confirm-delete").click()
    # 不能只等「暂无数据」：没有选股数据时（CI）「选股数据」标签页一打开就有「该股票池暂无数据」，删除还没完成就通过了
    assert await _wait(lambda: library.list_datasets() == [])
    await user.should_see(t_("data.empty"))


async def test_data_merge_split_button(user: User, lib_dir):
    """同一标的有区间重叠的几份数据时才出现「合并分段数据」，点了拼成一份并在对话框里说明"""
    full = make_prices(n=120, start="2025-01-02")

    def put(s, e, sym="1"):
        m = library.DatasetMeta(id=library.make_id("csv", sym, "1d", "", s, e), name=f"甲{sym}", symbol=sym, source="csv", freq="1d")
        return library.save(full.loc[s:e], m)
    put("2025-01-02", "2025-03-31")
    put("2025-03-01", "2025-05-30", sym="2")                # 不同代码：不算
    await user.open("/data")
    await user.should_see("甲1")
    await user.should_not_see(marker="data_lib_merge")
    put("2025-03-01", "2025-05-30")
    await user.open("/data")
    user.find(marker="data_lib_merge").click()
    await user.should_see(marker="merge-ok")
    await user.should_see("合并为 2025-01-02 ~ 2025-05-30")
    assert sorted((m.symbol, m.start, m.end) for m in library.list_datasets()) == [
        ("1", "2025-01-02", "2025-05-30"), ("2", "2025-03-03", "2025-05-30")]   # 03-01 是周六
    user.find(marker="merge-ok").click()
    await user.should_not_see(marker="merge-ok")
    await user.should_not_see(marker="data_lib_merge")       # 关掉对话框后刷新：按钮消失
    await user.should_not_see(marker="data_lib_update")      # 只有 CSV 数据：没有可在线更新的


async def test_data_update_to_latest(user: User, lib_dir, monkeypatch):
    """「全部更新到最新」：在线下载的数据补到最近一个收盘日，对话框里写出前后区间"""
    from simplequant.data import SOURCES, valuation
    from simplequant.paper import calendar as cal_mod
    full = make_prices(n=120, start="2025-01-02")

    class Fake(type(SOURCES["akshare"])):        # 数据页要显示来源名称、说明
        def fetch(self, symbol, start, end, **kw):
            out = full.loc[start:end].copy()
            out.attrs.update(provider="eastmoney+dividends", adjust_method="ratio")
            return out
    monkeypatch.setitem(SOURCES, "akshare", Fake())
    monkeypatch.setattr(valuation, "try_attach", lambda df, *a, **k: df)
    monkeypatch.setattr(cal_mod, "load_calendar", lambda *a, **k: full.index)
    monkeypatch.setattr(cal_mod, "latest_expected_day", lambda cal: full.index[-1])
    m = library.DatasetMeta(id=library.make_id("akshare", "510300", "1d", "hfq", "2025-01-02", "2025-03-31"),
                            name="510300 沪深300ETF", symbol="510300", source="akshare", freq="1d", adjust="hfq",
                            extra={"asset": "etf", "adjust_method": "ratio"})
    library.save(full.loc["2025-01-02":"2025-03-31"], m)
    end = full.index[-1].strftime("%Y-%m-%d")
    await user.open("/data")
    user.find(marker="data_lib_update").click()
    await user.should_see(marker="update-ok")
    await user.should_see(f"510300 沪深300ETF：2025-01-02 ~ 2025-03-31 → 2025-01-02 ~ {end}")
    assert [(x.symbol, x.end) for x in library.list_datasets()] == [("510300", end)]
    user.find(marker="update-ok").click()
    await user.should_not_see(marker="update-ok")


async def test_switch_language(user: User):
    await user.open("/")
    user.find("EN").click()
    await user.open("/")
    await user.should_see("Start something new")
    await user.should_not_see("开始新的工作")
    await user.open("/timing")
    await user.should_see("Timing workbench")
    assert user.find(marker="page_eyebrow").elements.pop().text == "Timing strategies"
    user.find("中").click()


async def test_theme_cycles_and_persists(user: User):
    from gui.common import dark
    await user.open("/")
    assert dark() is None                       # 默认跟随系统
    user.find("brightness_auto").click()
    assert dark() is False
    await user.open("/")
    user.find("light_mode").click()
    assert dark() is True


# ---------------- 择时工作台：策略编辑器 ----------------
async def test_strategy_template_save_and_load(user: User, lib_dir):
    """没有数据时工作台只有编辑器与保存"""
    await user.open("/timing")
    await user.should_see("买入持有")                     # 默认模板及其描述预览
    save = user.find(marker="bt_save").elements.pop()
    assert not save.enabled                               # 没有名字不能保存
    user.find("策略名称").type("我的均线")
    assert save.enabled
    user.find(marker="bt_save").click()
    assert "我的均线" in strategies.list_strategies()
    await user.should_see("已保存的策略（1）")

    state.reset()
    await user.open("/timing")
    user.find("载入").click()
    assert state.strategy()["name"] == "我的均线"


async def test_strategy_rule_builder(user: User, lib_dir):
    _save_prices()                                         # 有数据时工作台才有「开始回测」
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    S = state.strategy()
    for preset in ["macd", "breakout", "boll"]:
        user.find(marker="preset").elements.pop().set_value(preset)
        user.find("载入示例").click()
        await settle()
    n = len(S["rule"]["buy"]["conditions"])
    user.find(marker="add:buy").click()
    assert len(S["rule"]["buy"]["conditions"]) == n + 1
    cid = S["rule"]["buy"]["conditions"][-1]["_id"]
    user.find(marker=f"del:{cid}").click()
    assert len(S["rule"]["buy"]["conditions"]) == n
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert state.STATE["bt"]["spec"]["kind"] == "rule"


async def test_strategy_rule_pacing(user: User, lib_dir):
    """条件「连续 N 根 K 线」、卖出后冷却、分批建仓：界面改的设置进入规则和预览"""
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    S = state.strategy()
    user.find(marker="preset").elements.pop().set_value("breakout")       # 突破：大于 / 小于，可以设连续
    user.find("载入示例").click()
    await settle()
    user.find(marker="days").elements.pop().set_value(3)
    user.find(marker="cooldown").elements.pop().set_value(10)
    user.find(marker="scale").elements.pop().set_value(True)
    await settle()
    rule = S["rule"]
    assert any(c.get("days") == 3 for side in ("buy", "sell") for c in rule[side]["conditions"])
    assert rule["cooldown"] == 10 and rule["scale"] == {"adds": 2, "when": "drop", "pct": 5.0}
    await user.should_see("连续 3 根 K 线")
    await user.should_see("卖出后 10 根 K 线内不再买入")
    await user.should_see("仓位分 3 份")
    user.find(marker="scale_when").elements.pop().set_value("signal")
    await settle()
    assert "pct" not in rule["scale"]
    await user.should_see("买入条件再次满足时加仓 1 份")
    user.find(marker="scale").elements.pop().set_value(False)
    user.find(marker="cooldown").elements.pop().set_value(0)
    await settle()
    assert "scale" not in rule and "cooldown" not in rule


async def test_strategy_rule_invalid_blocks_backtest(user: User, lib_dir):
    _save_prices()
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    S = state.strategy()
    for c in list(S["rule"]["buy"]["conditions"]):
        user.find(marker=f"del:{c['_id']}").click()
    await settle()
    assert not user.find(marker="run").elements.pop().enabled


async def test_strategy_template_to_code_save_and_load(user: User, lib_dir):
    await user.open("/timing")
    S = state.strategy()
    S["tpl_key"], S["tpl_params"] = "sma_cross", {"sma_cross": {"fast": 7}}
    await user.open("/timing")
    user.find("转换为代码编辑").click()
    await settle()
    assert S["mode"] == "code" and "class Strategy(PerAsset)" in S["code"] and "('fast', 7)" in S["code"]
    await user.should_see("【自定义代码】")
    user.find("策略名称").type("代码均线")
    user.find(marker="bt_save").click()
    saved = strategies.list_strategies()["代码均线"]
    assert saved["kind"] == "code" and saved["code"] == S["code"]

    state.reset()
    await user.open("/timing")
    user.find("载入").click()
    await settle()
    assert state.strategy()["mode"] == "code" and state.strategy()["code"] == saved["code"]


async def test_strategy_code_errors_block_save(user: User, lib_dir):
    _save_prices()
    S = state.strategy()
    S["mode"] = "code"
    await user.open("/timing")
    assert "class Strategy(PerAsset)" in S["code"]                   # 第一次打开放入带注释的示例
    user.find("策略名称").type("坏代码")
    editor = user.find(marker="code").elements.pop()
    editor.set_value("class Strategy(PerAsset)\n    pass\n")
    await user.should_see("第 1 行")
    await settle()
    assert not user.find(marker="run").elements.pop().enabled
    user.find(marker="bt_save").click()                                 # 有语法错误：不保存
    assert "坏代码" not in strategies.list_strategies()

    editor.set_value("class Strategy(PerAsset):\n    x = no_such_name\n")   # 语法对，但执行定义时出错
    await settle()
    user.find(marker="bt_save").click()
    await user.should_see("NameError")
    assert "坏代码" not in strategies.list_strategies()


async def test_strategy_code_start_from_template(user: User, lib_dir):
    S = state.strategy()
    S["mode"] = "code"
    await user.open("/timing")
    user.find(marker="code_start").elements.pop().set_value("tpl:boll_breakout")
    user.find(marker="code_start_load").click()
    assert "BollingerBands" in S["code"]
    assert user.find(marker="code").elements.pop().value == S["code"]
    user.find(marker="code_check").click()
    await user.should_see("已识别的参数")


async def test_backtest_code_strategy_and_runtime_error(user: User, lib_dir):
    from simplequant.strategies import code_strategy
    _save_prices()
    good = code_strategy.skeleton()
    await _open_timing(user, {"name": "代码", "kind": "code", "code": good})
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert not state.STATE["bt"]["result"].orders.empty

    await _open_timing(user, {"name": "代码", "kind": "code",
                              "code": good.replace("holding = self.getposition(d).size > 0", "holding = 1 / 0")})
    user.find(marker="run").click()
    await user.should_see("策略代码第")
    user.find("导出策略").click()
    await user.should_see("导出 Python 脚本")


AI_REPLY = {
    "name": "放量突破", "understood": "收盘价突破20日新高且量比>2买入；跌破10日最低或亏损5%卖出。",
    "symbols": ["510300"], "unsupported": ["ROE 大于 15%"],
    "buy": {"logic": "all", "conditions": [
        {"left": {"kind": "indicator", "ind": "close", "line": "", "params": [], "value": 0}, "op": ">",
         "right": {"kind": "indicator", "ind": "highest", "line": "", "params": [{"name": "period", "value": 20}], "value": 0}},
        {"left": {"kind": "indicator", "ind": "vol_ratio", "line": "", "params": [], "value": 0}, "op": ">",
         "right": {"kind": "value", "ind": "close", "line": "", "params": [], "value": 2}}]},
    "sell": {"logic": "any", "conditions": [
        {"left": {"kind": "indicator", "ind": "close", "line": "", "params": [], "value": 0}, "op": "<",
         "right": {"kind": "indicator", "ind": "lowest", "line": "", "params": [{"name": "period", "value": 10}], "value": 0}},
        {"left": {"kind": "indicator", "ind": "pnl_pct", "line": "", "params": [], "value": 0}, "op": "<",
         "right": {"kind": "value", "ind": "close", "line": "", "params": [], "value": -5}}]},
    "position_pct": 90}


@pytest.fixture
def fake_llm(monkeypatch):
    import json
    import simplequant.llm as llm

    class Fake:
        calls = 0

        def chat(self, system, messages, schema=None):
            Fake.calls += 1
            return json.dumps(AI_REPLY, ensure_ascii=False)
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    return Fake


async def test_strategy_ai_flow(user: User, fake_llm, lib_dir):
    ds = library.save(make_prices(n=20), library.DatasetMeta(id="x_510300", name="沪深300ETF", symbol="510300",
                                                             source="akshare", freq="1d"))
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("ai")
    await settle()
    user.find("描述买卖规则").type("放量突破20日新高买入，跌破10日低点或亏5%卖出，要求ROE>15%")
    user.find(marker="generate").click()
    await user.should_see("ROE 大于 15%")                  # 不支持的要求被明确列出
    await user.should_see("量比")                          # 规则预览
    assert fake_llm.calls == 1
    assert user.find("策略名称").elements.pop().value == "放量突破"
    user.find("在条件组件中编辑").click()
    await settle()
    S = state.strategy()
    assert S["mode"] == "rule" and len(S["rule"]["buy"]["conditions"]) == 2
    assert user.find(marker="bt_ids").elements.pop().value == [ds.id]     # AI 识别出的 510300 被选中


async def test_strategy_ai_condition_kinds_and_changes(user: User, fake_llm, lib_dir):
    """AI 生成的规则逐条标出状态 / 事件；说「上穿」却生成「大于」时提醒；同一描述两次结果不同时提醒"""
    import copy
    import json
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("ai")
    await settle()
    user.find("描述买卖规则").type("收盘价上穿20日新高买入")
    user.find(marker="generate").click()
    await user.should_see("条件解读")
    await user.should_see("状态")
    await user.should_see("描述中包含「上穿 / 金叉」等表述")
    await user.should_not_see("本次生成的规则与上一次不同")

    reply = copy.deepcopy(AI_REPLY)
    reply["buy"]["conditions"][0]["op"] = "cross_above"
    second = json.dumps(reply, ensure_ascii=False)
    fake_llm.chat = lambda self, system, messages, schema=None: second
    user.find(marker="generate").click()
    await user.should_see("事件")
    await user.should_see("本次生成的规则与上一次不同")
    await user.should_not_see("描述中包含「上穿 / 金叉」等表述")


async def test_strategy_ai_without_config(user: User, lib_dir, monkeypatch):
    import simplequant.llm as llm
    # 未保存 llm.json 时默认使用免配置托管接口，直接可用
    monkeypatch.setattr(llm, "load_config", lambda: None)
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("ai")
    await settle()
    await user.should_not_see("前往模型设置")
    user.find("描述买卖规则").type("均线金叉买入")
    assert user.find(marker="generate").elements.pop().enabled

    # 配置不完整（如自有接口未填模型名）时提示前往设置并禁用生成
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig(preset="openai", provider="openai", model=""))
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("ai")
    await settle()
    await user.should_see("前往模型设置")
    user.find("描述买卖规则").type("均线金叉买入")
    assert not user.find(marker="generate").elements.pop().enabled


# ---------------- 择时工作台：回测 ----------------
def _save_prices(sym="510300", n=400, name="沪深300ETF"):
    return library.save(make_prices(n=n), library.DatasetMeta(id=f"x_{sym}", name=name, symbol=sym,
                                                               source="akshare", freq="1d"))


async def _open_timing(user: User, spec: str | dict | None = None, tab: str | None = None):
    """打开择时工作台；spec（模板名或带 name 的策略）先放进编辑器（与其他页面带策略过来相同，见 gui/routes.py）；
    tab：report / verify"""
    if isinstance(spec, str):
        spec = {"name": "", "kind": "template", "template": spec, "params": {}}
    if spec:
        state.STATE["timing_spec"] = spec
    if tab:
        state.STATE["timing_tab"] = tab
    await user.open("/timing")
    await user.should_see(marker="timing_tabs")


async def test_backtest_needs_data(user: User, lib_dir):
    """没有数据：工作台就地提供示例数据下载，可以先写策略、导入方案"""
    await user.open("/timing")
    await user.should_see(marker="md:market_go")
    await user.should_see(marker="plan_import")
    await user.should_not_see(marker="run")


async def _check_report_metrics(user: User, *, dca: bool = False):
    def labels(row):
        return [label.text for cell in row.default_slot.children
                for label in cell.default_slot.children if "k" in label.classes]

    await user.should_see(marker="report_metrics_summary")
    summary = user.find(marker="report_metrics_summary").elements.pop()
    assert labels(summary) == (
        ["总收益率", "年化收益率（XIRR）", "相对基准收益", "最大回撤"] if dca else
        ["总收益率", "年化收益率", "相对基准收益", "最大回撤", "夏普比率"]
    )
    metrics = user.find(marker="report_metrics").elements.pop()
    assert metrics.value is False
    metrics.set_value(True)
    await settle()
    assert metrics.value is True
    first = user.find(marker="report_metrics_row:0").elements.pop()
    second = user.find(marker="report_metrics_row:1").elements.pop()
    columns = 4 if dca else 3
    assert first.style["grid-template-columns"] == second.style["grid-template-columns"] == (
        f"repeat({columns}, minmax(0, 1fr))"
    )
    assert labels(first) + labels(second) == (
        ["累计投入", "最终资产", "基准收益率", "基准年化收益率（XIRR）", "时间加权收益率", "夏普比率", "累计盈亏"]
        if dca else ["最终资产", "基准收益率", "年化波动率", "交易次数", "胜率", "盈亏比"]
    )
    assert len(labels(first)) == columns and len(labels(second)) == 3
    metrics.set_value(False)
    assert metrics.value is False


async def _open_report_details(user: User):
    details = user.find(marker="report_details").elements.pop()
    assert details.value is False
    details.set_value(True)
    await settle()
    assert details.value is True
    await user.should_see("成交记录")


async def test_backtest_run_and_results(user: User, lib_dir):
    _save_prices()
    await _open_timing(user, "sma_cross")
    user.find(marker="run").click()
    for _ in range(100):                                  # 回测在后台线程里跑
        if state.STATE.get("bt", {}).get("result") is not None:
            break
        await asyncio.sleep(0.05)
    await _check_report_metrics(user)
    await _open_report_details(user)
    await user.should_see("可信度检查")
    res = state.STATE["bt"]["result"]
    assert not res.orders.empty
    assert any(c["key"].startswith("cred.") for c in state.STATE["bt"]["checks"])

    user.find(marker="native").click()
    for _ in range(200):
        if state.STATE["bt"].get("native_png"):
            break
        await asyncio.sleep(0.05)
    assert state.STATE["bt"]["native_png"][1:4] == b"PNG"             # PNG 文件头


async def test_support_dialog_after_runs(user: User, lib_dir):
    """第 FIRST_ASK 次回测后弹「支持 SimpleQuant」；点「不再提示」后不再弹"""
    from nicegui import app
    from gui import support
    _save_prices()
    g = app.storage.general
    g["runs"] = support.FIRST_ASK - 1
    await _open_timing(user, "sma_cross")

    async def run_once():
        state.STATE.pop("bt", None)
        user.find(marker="run").click()
        for _ in range(100):
            if state.STATE.get("bt", {}).get("result") is not None:
                break
            await asyncio.sleep(0.05)
        await settle()

    await run_once()
    await user.should_see("觉得 SimpleQuant 有用吗？")
    await user.should_see(marker="link:sup.star")
    await user.should_see(marker="link:sup.sponsor")
    user.find(marker="support_never").click()
    await settle()
    assert g["support_done"] and g["runs"] == support.FIRST_ASK
    g["support_next"] = 0                                 # 就算到了次数，也不再弹
    await run_once()
    assert g["runs"] == support.FIRST_ASK + 1
    await user.should_not_see("觉得 SimpleQuant 有用吗？")


async def test_backtest_phase_check(user: User, lib_dir):
    """动量轮动：报告出来后在后台做调仓日检验，结果补进可信度检查"""
    for i, sym in enumerate(("510300", "510500")):
        library.save(make_prices(n=300, seed=i + 1, period=40 + 15 * i),
                     library.DatasetMeta(id=f"x_{sym}", name=sym, symbol=sym, source="akshare", freq="1d"))
    state.STATE["bt_ids"] = ["x_510300", "x_510500"]
    await _open_timing(user, {"kind": "template", "template": "momentum_rotation", "name": "轮动",
                              "params": {"period": 20, "rebalance_bars": 3}})        # 2 个相位，单进程
    user.find(marker="run").click()
    BT = lambda: state.STATE.get("bt", {})
    assert await _wait(lambda: BT().get("result") is not None and "phase_pending" not in BT()
                       and any(c["key"].startswith("cred.phase_") for c in BT().get("checks", [])))
    await asyncio.sleep(0.7)                              # 检验进行时可信度检查每 0.5 秒重画一次
    await user.should_see("调仓日检验")
    await user.should_not_see(marker="cred_pending")


async def test_backtest_batch_mode(user: User, lib_dir):
    """选两个标的、分别回测：区间取并集，结果给出跑赢比例与明细；可打开单个标的的完整回测"""
    _save_prices()
    library.save(make_prices(n=300, seed=5, start="2021-06-01"),
                 library.DatasetMeta(id="x_510500", name="中证500ETF", symbol="510500", source="akshare", freq="1d"))
    state.STATE["bt_ids"] = ["x_510300", "x_510500"]
    await _open_timing(user, "sma_cross")
    user.find(marker="bt_mode").elements.pop().set_value("batch")
    await settle()
    assert str(state.STATE["bt_range"][0]) == "2021-01-04"           # 并集：从较早的那个标的开始
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("batch") is not None)
    await user.should_see("跑赢买入持有")
    await user.should_see("中证500ETF")
    df = state.STATE["bt"]["batch"]
    assert len(df) == 2 and df["error"].isna().all()
    assert df.loc[df["symbol"] == "中证500ETF", "start"].iloc[0] == pd.Timestamp("2021-06-01")

    await user.should_see(marker="batch_open")
    user.find(marker="batch_open").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert state.STATE["bt_ids"] == ["x_510300"] and state.STATE["bt_mode"] == "portfolio"


async def test_backtest_same_symbol_two_datasets(user: User, lib_dir):
    """同一代码的后复权与不复权两份数据：组合回测和分别回测都当作两个标的（第七期录屏发现只剩一份）"""
    for i, adj in (("x_hfq", "hfq"), ("x_raw", "")):
        library.save(make_prices(n=300, seed=7 if adj else 8),
                     library.DatasetMeta(id=i, name="515080", symbol="515080", source="akshare", freq="1d", adjust=adj))
    state.STATE["bt_ids"] = ["x_hfq", "x_raw"]
    await _open_timing(user, "buy_hold")
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    res = state.STATE["bt"]["result"]
    assert sorted(res.prices) == ["515080 (不复权)", "515080 (后复权)"]
    assert set(res.orders["symbol"]) == set(res.prices)

    state.STATE.pop("bt", None)
    state.STATE["bt_ids"] = ["x_hfq", "x_raw"]
    await user.open("/timing")
    user.find(marker="bt_mode").elements.pop().set_value("batch")
    await settle()
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("batch") is not None)
    assert len(state.STATE["bt"]["batch"]) == 2


async def test_plan_export_and_import(user: User, lib_dir, monkeypatch):
    """回测后导出方案；在没有数据的电脑上导入：下载数据 → 还原设置 → 自动回测并与方案记录的结果核对"""
    from simplequant import plan as plan_mod
    from gui import plan_io
    _save_prices()
    await _open_timing(user, "sma_cross")
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    got = {}
    monkeypatch.setattr(ui.download, "content", lambda data, name, *a, **k: got.update(data=data, name=name))
    user.find(marker="plan_export").click()
    plan = plan_mod.loads(got["data"])
    assert got["name"].endswith(".sqplan") and plan["strategy"]["template"] == "sma_cross"
    assert plan["result"]["total_return"] == state.STATE["bt"]["result"].metrics["total_return"]

    # 换一台「电脑」：数据库清空，下载时返回同一份行情
    for f in list(lib_dir.iterdir()):
        f.unlink()
    state.reset()
    fetched = []

    def fake_fetch(source, symbol, start, end, freq="1d", adjust="", name=None, **kw):
        fetched.append((source, symbol, start, end))
        return library.save(make_prices(), library.DatasetMeta(id="dl_510300", name=name, symbol=symbol,
                                                               source=source, freq=freq, adjust=adjust))
    monkeypatch.setattr(plan_io, "fetch_to_library", fake_fetch)
    await user.open("/timing")
    await user.should_see(marker="md:market_go")
    user.find(marker="plan_import").click()
    up = user.find(marker="plan_upload").elements.pop()
    await up.handle_uploads([up.SmallFileUpload("x.sqplan", "application/json", got["data"])])
    await user.should_see(marker="plan_review")
    await user.should_see("需要下载")
    user.find(marker="plan_go").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert fetched and fetched[0][1] == "510300"
    assert state.STATE["bt"]["plan_check"][0] == "same"
    await user.should_see("记录的结果一致")


async def test_backtest_cash_dividend(user: User, lib_dir, monkeypatch):
    """工作台选「现金分红」：分红到账、显示分红指标；不支持的 CSV 数据保留原样并提示"""
    from simplequant.data import cash_dividend
    df = make_prices()
    monkeypatch.setattr(cash_dividend, "fund_dividends",
                        lambda s: pd.DataFrame({"ex_date": [df.index[200]], "cash": [0.2], "bonus": [0.0],
                                                "reserve": [0.0]}))
    _save_prices()
    library.save(make_prices(seed=3), library.DatasetMeta(id="x_csv", name="自导入", symbol="自导入", source="csv",
                                                          freq="1d"))
    state.STATE["bt_ids"] = ["x_510300", "x_csv"]
    await _open_timing(user, "buy_hold")
    await user.should_see("为不复权数据")                  # 测试数据都是不复权的：提示假信号
    user.find(marker="bt_dividend").elements.pop().set_value("cash")
    await settle()
    assert state.STATE["bt_broker"]["dividend"] == "cash"
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    res = state.STATE["bt"]["result"]
    assert res.metrics["dividend_cash"] > 0
    await user.should_see("收到现金分红")
    await user.should_see("无法使用现金分红")


async def test_backtest_dca(user: User, lib_dir):
    """定投：没填追加金额时提示等同于买入持有；填了以后显示累计投入、XIRR，资金曲线带累计投入"""
    _save_prices()
    await _open_timing(user, "dca")
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    await user.should_see("等同于买入持有")

    state.STATE.pop("bt", None)
    await user.open("/timing")
    user.find(marker="bt_contribution").elements.pop().set_value(2000)
    await settle()
    assert state.STATE["bt_broker"]["contribution"] == 2000
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    res = state.STATE["bt"]["result"]
    assert res.metrics["contributions"] > 0 and "invested" in res.equity
    await _check_report_metrics(user, dca=True)
    await user.should_see("累计投入")
    await user.should_see("资金加权年化")
    await user.should_see("每月追加 2,000 元")


async def test_backtest_saved_strategy_keeps_cash(user: User, lib_dir):
    """工作台保存策略时记下资金与费率；改了资金后再载入它，恢复成保存时的（控件也跟着变）"""
    _save_prices()
    state.STATE["bt_broker"] = {"cash": 50_000, "preset": "etf", "t1": True, "slippage": 3.0,
                                "custom": {"etf": {"commission": 0.5, "min_commission": 0, "stamp_duty": 0}}}
    await _open_timing(user, "sma_cross")
    await settle()
    user.find(marker="bt_save_name").elements.pop().set_value("均线5万")
    await settle()
    user.find(marker="bt_save").click()
    b = strategies.strategy_brokers()["均线5万"]
    assert b["cash"] == 50_000 and b["commission"] == pytest.approx(0.5e-4) and b["slippage"] == pytest.approx(3e-4)
    assert "broker" not in strategies.list_strategies()["均线5万"]

    state.STATE["bt_broker"].update(cash=200_000, slippage=10.0)
    await _open_timing(user, "buy_hold")
    user.find(marker="load_saved:均线5万").click()
    await settle()
    saved = state.STATE["bt_broker"]
    assert saved["cash"] == 50_000 and saved["slippage"] == pytest.approx(3) and saved["custom"]["etf"]["commission"] == 0.5
    cash = next(e for e in user.find(kind=ui.number).elements if e.props.get("label") == "初始资金（元）")
    assert cash.value == 50_000


async def test_optimize_cash_dividend(user: User, lib_dir, monkeypatch):
    from simplequant.data import cash_dividend
    monkeypatch.setattr(cash_dividend, "fund_dividends", lambda s: cash_dividend.EMPTY)
    _save_prices(n=700)
    _opt_setup()
    state.STATE["bt_broker"] = {"cash": 100_000, "preset": "etf", "t1": True, "slippage": 5.0, "custom": {},
                                "dividend": "cash"}
    await _open_timing(user, "sma_cross", tab="verify")
    user.find(marker="opt_run").click()
    assert await _wait(lambda: state.STATE["opt"].get("result"))
    assert state.STATE["opt"]["result"]["compare"]["is_best"]["dividend_cash"] == 0


async def test_backtest_recorded_and_reopened_from_home(user: User, lib_dir):
    """跑完的回测出现在首页「继续上次的工作」和「最近的报告」；重启后点开会恢复设置并自动重新运行"""
    from gui import history
    history.clear()
    _save_prices()
    await _open_timing(user, "sma_cross")
    user.find(marker="run").click()
    await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    await user.should_see("下一步")
    first = state.STATE["bt"]["result"].metrics["total_return"]
    assert history.recent()[0]["kind"] == "bt" and history.recent()[0]["ret"] == pytest.approx(first)

    state.reset()                                        # 相当于重启程序：界面状态清空，历史还在
    await user.open("/")
    await user.should_see("继续上次的工作")
    await user.should_see(marker="recent")
    user.find(marker="open_report").click()
    await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert state.STATE["bt"]["result"].metrics["total_return"] == pytest.approx(first)
    assert len(history.recent()) == 1                    # 同一份报告不重复记录


async def test_timing_report_tracks_data_range_and_broker(user: User, lib_dir):
    meta = _save_prices()
    other = _save_prices("510880", name="红利ETF")
    state.STATE["bt_ids"] = [meta.id]
    await _open_timing(user, "sma_cross")
    user.find(marker="run").click()
    await user.should_see(marker="next_paper")
    assert state.STATE["bt"]["sig"][1][0] == (meta.id,)

    selector = user.find(marker="bt_ids").elements.pop()
    selector.set_value([other.id])
    await user.should_see(marker="timing_stale")
    await user.should_not_see(marker="next_paper")
    selector.set_value([meta.id])
    await user.should_see(marker="next_paper")

    start = user.find(marker="bt_start").elements.pop()
    date = start.value
    start.set_value(str(pd.Timestamp(date).date() + pd.Timedelta(days=30)))
    assert str(state.STATE["bt_range"][0]) == start.value
    await user.should_see(marker="timing_stale")
    start.set_value(date)
    await user.should_see(marker="next_paper")
    start.set_value("")
    await user.should_see(marker="timing_stale")
    assert not user.find(marker="run").elements.pop().enabled
    start.set_value(date)
    await user.should_see(marker="next_paper")

    user.find(marker="bt_cash_yield").elements.pop().set_value(2)
    await user.should_see(marker="timing_stale")
    assert "ok" not in user.find(marker="prog:backtest").elements.pop().classes
    user.find(marker="prog:verify").click()
    user.find(marker="vf:credibility").click()
    await user.should_see(marker="vf_run")


async def test_selection_history_restores_settings(user: User, lib_dir, paper_dir, monkeypatch):
    from gui import history
    from gui.pages.selection import sp_state, current_spec
    from simplequant.stocks import universe as U
    from test_stocks import make_panel
    from types import SimpleNamespace

    history.clear()
    panel = make_panel(n=16, days=130)
    g = routes()["/selection"].__globals__
    monkeypatch.setitem(g["universe_bar"].__globals__, "universe_ready", lambda u: True)
    monkeypatch.setitem(g["panel_loader"].__globals__, "get_panel", lambda *a: panel)
    monkeypatch.setattr(U, "load_benchmark", lambda *a: panel.benchmark)
    monkeypatch.setattr(U, "ready", lambda *a: True)
    start, end = (d.date().isoformat() for d in (panel.calendar[10], panel.calendar[-1]))
    SP = sp_state()
    SP["universe"], SP["top_n"] = "zz500", 5
    SP["ranges"]["zz500"] = tuple(pd.Timestamp(d).date() for d in (start, end))
    state.STATE["sp_broker"] = {"cash": 230_000, "preset": "stock", "t1": True, "slippage": 5.0, "custom": {}}
    spec = current_spec(SP)
    await user.open("/selection")
    await user.should_see(marker="sp_run")
    user.find(marker="sp_run").click()
    assert await _wait(lambda: bool(history.recent()))
    entry = history.recent()[0]
    assert entry["restore"]["broker"]["cash"] == 230_000
    assert entry["restore"]["range"] == [start, end]

    await user.open("/")
    user.find(marker="open_report").click()
    await user.should_see(marker="next_paper")
    await user.should_not_see(marker="sp_history_notice")
    await _check_report_metrics(user)
    await _open_report_details(user)
    user.find(marker="next_paper").click()
    await user.should_see(marker="pp_create")
    assert _expanded(user, "pp_new")
    assert state.STATE["pp"]["draft"]["spec"] == spec
    assert state.STATE["pp_selection_broker"]["cash"] == 230_000

    state.reset()
    state.STATE["sp_tab"] = "verify"
    sp_state()["result"] = (SimpleNamespace(), {"kind": "selection"}, 0)
    await user.open("/")
    user.find(marker="open_report").click()
    await user.should_see(marker="sp_history_notice")
    await user.should_see(marker="sp_run")
    restored = sp_state()
    assert restored.get("result") is None and current_spec(restored) == spec
    assert user.find(marker="sp_tabs").elements.pop().value == "bt"
    assert user.find(marker="sp_universe").elements.pop().value == "zz500"
    assert user.find(marker="sp_start").elements.pop().value == start
    assert user.find(marker="sp_end").elements.pop().value == end
    assert state.STATE["sp_broker"]["cash"] == 230_000


async def test_backtest_export_menu(user: User, lib_dir):
    _save_prices()
    await _open_timing(user, "sma_cross")
    await settle()
    user.find("导出策略").click()
    await user.should_see("聚宽 JoinQuant")
    await user.should_see("迅投 QMT")
    user.find("导出 Python 脚本").click()
    user.download.http_responses  # noqa: B018  下载已触发即可


async def test_backtest_mixed_freq_blocks_run(user: User, lib_dir):
    _save_prices()
    library.save(make_prices(n=300, freq="min"), library.DatasetMeta(id="x_m", name="分钟", symbol="m",
                                                                       source="csv", freq="1m"))
    await user.open("/timing")
    user.find(marker="bt_ids").elements.pop().set_value(["x_510300", "x_m"])
    await user.should_see("K 线周期不一致")
    assert not user.find(marker="run").elements.pop().enabled


async def test_backtest_ai_explain(user: User, lib_dir, monkeypatch):
    import simplequant.llm as llm

    class Fake:
        sent = []

        def chat(self, system, messages, schema=None):
            Fake.sent.append(messages[-1]["content"])
            return "- 表现一般\n- 回撤可控"
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    _save_prices()
    await user.open("/timing")
    user.find(marker="run").click()
    for _ in range(100):
        if state.STATE.get("bt", {}).get("result") is not None:
            break
        await asyncio.sleep(0.05)
    await user.should_see(marker="explain")
    user.find(marker="explain").click()
    await user.should_see("回撤可控")
    assert "Trade details" in Fake.sent[-1] and "closed_trades" in Fake.sent[-1]     # 交易明细与期末持仓一起发给模型


# ---------------- 参数优化（工作台「验证」标签） ----------------
async def _wait(cond, n=400):
    for _ in range(n):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


def _opt_setup(item: str = "optimize"):
    """单进程、小网格，测试跑得快；工作台打开「验证」标签的参数优化（item="walkforward"：滚动优化）"""
    state.STATE["opt"] = {"mode": "grid", "chosen": {}, "ranges": {}, "metric": "sharpe", "oos": 30, "workers": 1,
                          "train": 12, "test": 6, "window": "rolling", "stitch": "continuous"}
    state.STATE["timing_vf"] = item


async def test_optimize_grid_flow(user: User, lib_dir):
    _save_prices(n=700)
    _opt_setup()
    await _open_timing(user, "sma_cross", tab="verify")
    await user.should_see("组参数")                      # 组合数估算
    user.find(marker="opt_run").click()
    assert await _wait(lambda: state.STATE["opt"].get("result"))
    await user.should_see("优化结果")
    await user.should_see("样本外检验")
    await user.should_see("可信度检查")
    res = state.STATE["opt"]["result"]
    assert len(res["axes"]) == 2 and not res["df"].empty
    assert any(c["key"] in ("cred.oos_ok", "cred.oos_worse") for c in res["checks"])
    # 以最优参数回测：放进编辑器、回到报告标签并运行；提示这组参数是从多少组里挑出来的
    user.find(marker="use_best").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None)
    assert state.STATE["bt"]["spec"]["template"] == "sma_cross"
    assert user.find(marker="timing_tabs").elements.pop().value == "report"
    tuned = [c for c in state.STATE["bt"]["checks"] if c["key"] == "cred.tuned"]
    assert tuned and tuned[0]["args"]["n"] == res["tried"] > 1
    await user.should_see("组组合中的最优者")


async def test_optimize_param_pick_limits_and_strategy_change(user: User, lib_dir):
    _save_prices(n=300)
    _opt_setup()
    await _open_timing(user, "sma_cross", tab="verify")
    sel = user.find(marker="opt_params").elements.pop()
    sel.set_value([])
    await settle()
    assert not user.find(marker="opt_run").elements.pop().enabled     # 没选参数不能跑
    load_spec = routes()["/timing"].__globals__["load_spec"]           # 编辑器里换一个策略
    load_spec(state.strategy(), {"kind": "template", "template": "buy_hold", "params": {}}, "")
    user.find(marker="tab:report").click()
    user.find(marker="tab:verify").click()
    await settle()
    assert user.find(marker="opt_params").elements                     # 换策略后参数区重画、不报错


async def test_optimize_walkforward_flow(user: User, lib_dir):
    _save_prices(n=900)
    _opt_setup("walkforward")
    O = state.STATE["opt"]
    O["mode"] = "wf"
    tbs_key = None
    await _open_timing(user, "sma_cross", tab="verify")
    await user.should_see("个窗口")                      # 窗口数和回测次数估算
    # 把网格缩小到每个参数 2 个取值
    for k, ranges in O["ranges"].items():
        tbs_key = k
        for path, (a, b, s) in list(ranges.items()):
            ranges[path] = (a, a + s, s)
    assert tbs_key
    user.find(marker="wf_run").click()
    assert await _wait(lambda: O.get("wf"))
    await user.should_see("滚动优化结果")


# ---------------- 多因子选股（用本机已下载的沪深300数据，只读） ----------------
def _hs300_ready():
    from simplequant.stocks import StockStore
    st_ = StockStore()
    return st_.has_universe("hs300") and len(list((st_.root / "daily").glob("*.parquet"))) > 200


needs_stocks = pytest.mark.skipif(not _hs300_ready(), reason="沪深300数据未下载")


def _sel_route(tab: str) -> str:
    """tab：选股页的 bt / verify / wf（验证标签的滚动优化），或因子实验室的 res / cf / mine；返回要打开的页面"""
    if tab in ("res", "cf", "mine"):
        state.STATE["lab_tab"] = tab
        return "/factors"
    if tab == "wf":
        tab, state.STATE["sp_vf"] = "verify", "walkforward"
    state.STATE["sp_tab"] = tab
    return "/selection"


async def _open_selection(user: User, tab="bt"):
    """从 2022 年开始，打开选股页（研究类的 tab 打开因子实验室）并等面板载入完成"""
    import datetime as dt
    from gui.pages.selection import sp_state
    SP = sp_state()
    SP["ranges"]["hs300"] = (dt.date(2022, 1, 4), dt.date(2100, 1, 1))     # 结束日会被截到数据末尾
    await user.open(_sel_route(tab))
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400), "面板没有载入"
    await settle()
    return SP


@needs_stocks
async def test_selection_hints(user: User):
    """长说明收成一行：默认显示短句，点「详细说明」换成全文，再点「收起」换回"""
    from gui.common import t, p
    from simplequant.stocks import UNIVERSES
    await _open_selection(user, "bt")
    assert user.find(marker="page_hint_text").elements.pop().text == t("sp.intro_short")
    index = p(UNIVERSES["hs300"]["label"])
    text = user.find(marker="sp_market_hint_text").elements.pop()
    toggle = lambda: user.find(marker="sp_market_hint_toggle")     # 每次重新找：.elements.pop() 会把元素从集合里拿走
    assert text.text == t("sp.market_help_short", index=index) and toggle().elements.pop().text == t("hint.more")
    toggle().click()
    await settle()
    assert text.text == t("sp.market_help", index=index) and toggle().elements.pop().text == t("hint.less")
    toggle().click()
    await settle()
    assert text.text == t("sp.market_help_short", index=index)


async def test_site_hints(user: User, lib_dir, paper_dir):
    """4.6 全站说明收短：模拟盘、资产配置的页面说明，数据页的 AKShare 来源与利率说明，都先显示短句"""
    from gui.common import t
    from simplequant.data import SOURCES
    for route, key in (("/paper", "pp.intro"), ("/allocation", "al.intro")):
        await user.open(route)
        assert user.find(marker="page_hint_text").elements.pop().text == t(f"{key}_short")
    await user.open("/data")
    text = user.find(marker="data_src_hint_text").elements.pop()
    assert text.text == t("data.src_short_akshare")
    user.find(marker="data_src_hint_toggle").click()
    await settle()
    assert text.text == SOURCES["akshare"].description["zh"]
    user.find(marker="data_tabs").elements.pop().set_value("rates")
    await settle()
    assert user.find(marker="rates_hint_text").elements.pop().text == t("rates.note_short")


@needs_stocks
async def test_selection_research(user: User):
    SP = await _open_selection(user, "res")
    user.find(marker="sp_res_factor").elements.pop().set_value("ret20")
    user.find(marker="sp_analyze").click()
    assert await _wait(lambda: SP.get("report"), n=1200)
    await user.should_see("IC 均值")
    user.find(marker="sp_overview").click()
    assert await _wait(lambda: SP.get("overview"), n=2400)
    assert len(SP["overview"][1]) >= 10


@needs_stocks
async def test_selection_backtest(user: User):
    SP = await _open_selection(user)
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    res = SP["result"][0]
    assert len(res.schedule.picks) >= 20 and not res.orders.empty
    buys = res.orders[res.orders["side"] == "buy"]
    assert (buys["size"] % 100 == 0).all()
    await user.should_see("调仓次数")
    await user.should_see("可信度检查")


@needs_stocks
async def test_selection_stale_factor_does_not_break_form(user: User):
    """SP['factors'] 残留无效/已删除因子 key 时，表单能正常渲染且不报 ValueError/NameError"""
    from gui.pages.selection import sp_state
    SP = sp_state()
    valid_key = SP["factors"][0]["key"]
    SP["factors"].append({"key": "deleted_custom_factor_xyz", "weight": 1.0, "direction": 1})
    SP = await _open_selection(user)
    assert all(f["key"] != "deleted_custom_factor_xyz" for f in SP["factors"])
    assert any(f["key"] == valid_key for f in SP["factors"])
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)


@needs_stocks
async def test_selection_setup_bar(user: User, monkeypatch):
    """选股回测设置条：摘要标签跟着设置变；回测成功后收起，重新打开页面仍收起；回测出错时展开"""
    def chip(name):                                               # 摘要标签的值（标签下面第二个文字）
        return user.find(marker=f"sp_chip:{name}").elements.pop().default_slot.children[1].text

    SP = await _open_selection(user)
    setup = user.find(marker="sp_setup").elements.pop()
    assert setup.value is True                                    # 还没有结果：展开
    assert chip("hold") == "前 10 只" and chip("reb") == "每月" and chip("cond") == "无"
    assert chip("factors") == "盈利收益率 EP (1/PE)、20日收益" and chip("broker") == "100 万元 · A股股票"
    user.find(marker="sp_top_n").elements.pop().set_value(15)
    user.find(marker="sp_keep_n").elements.pop().set_value(20)
    user.find(marker="sp_skip").elements.pop().set_value([4, 1])
    user.find(marker="add:dd_stop").click()
    await settle()
    assert chip("hold") == "前 15 只 · 保留前 20 名"
    assert chip("reb") == "每月 · 空仓 1、4 月"
    assert chip("cond") == "回撤停手 15%"

    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    await settle()
    assert setup.value is False and SP["setup_open"] is False      # 成功：收起
    await user.should_see("回测结果")

    state.STATE["sp_panel_key"] = None                             # 离开再回来：表单重画，仍是收起的
    await user.open("/selection")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400)
    await settle()
    setup = user.find(marker="sp_setup").elements.pop()
    assert setup.value is False

    def boom(*a, **k):
        raise RuntimeError("测试用的错误")
    # run_selection 在选股回测子模块里用；页面模块会被测试工具重新导入，所以从页面函数一路找到它实际用的那份
    sel_globals = routes()["/selection"].__globals__["_backtest"].__globals__
    monkeypatch.setitem(sel_globals, "run_selection", boom)
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result") is None, n=600)
    await settle()
    assert setup.value is True and SP["setup_open"] is True        # 出错：展开，方便改设置


@needs_stocks
async def test_selection_market_condition(user: User):
    """大盘条件：加一条空仓条件（默认「收盘价 小于 均线 MA(20)」）后写进策略，回测里空仓日名单为空"""
    from gui.pages.selection import current_spec
    SP = await _open_selection(user)
    SP["market"] = {"sell": {"logic": "any", "conditions": []}, "buy": {"logic": "all", "conditions": []}}
    await user.open("/selection")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400)
    await settle()
    assert "market" not in current_spec(SP)
    await user.should_see("没有空仓条件")
    user.find(marker="add:market_sell").click()
    await settle()
    spec = current_spec(SP)
    assert spec["market"]["sell"]["conditions"][0]["right"]["ind"] == "sma"
    assert "_id" not in spec["market"]["sell"]["conditions"][0] and "buy" not in spec["market"]
    await user.should_see("【大盘空仓条件】收盘价 小于 均线 MA(20)")
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    assert any(v == [] for v in SP["result"][0].schedule.picks.values())
    SP["market"] = {"sell": {"logic": "any", "conditions": []}, "buy": {"logic": "all", "conditions": []}}


@needs_stocks
async def test_selection_drawdown_stop_ui(user: User):
    """回撤停手：在选股页添加回撤停手（15%），写进策略并在策略描述中展示，亦可删除"""
    from gui.pages.selection import current_spec
    SP = await _open_selection(user, "bt")
    SP["dd_stop"] = 0
    await settle()
    assert "drawdown_stop" not in current_spec(SP)

    # 风格对齐：未设置时展示“添加回撤停手”按钮
    user.find(marker="add:dd_stop").click()
    await settle()

    user.find(marker="sp_dd_stop").elements.pop().set_value(15)
    await settle()
    spec = current_spec(SP)
    assert spec.get("drawdown_stop") == 15.0
    await user.should_see("【回撤停手】")

    # 点击删除按钮移除停手条件
    user.find(marker="del:dd_stop").click()
    await settle()
    assert "drawdown_stop" not in current_spec(SP)


@needs_stocks
async def test_selection_risk_screen_needs_data(user: User):
    """排雷条件：填了值才写进策略；本机没有排雷数据时提示先下载、回测报错，不当成不限；数据页估计要下几天"""
    from gui.pages.selection import current_spec
    from simplequant.stocks import StockStore
    if (StockStore().root / "risk").exists():
        pytest.skip("本机已有排雷数据")
    SP = await _open_selection(user)
    assert "max_debt_ratio" not in current_spec(SP)["filters"]
    user.find(marker="sp_add_filter").click()           # 先打开菜单
    user.find(marker="sp_add_filter:max_debt_ratio").click()
    await settle()
    user.find(marker="sp_max_debt_ratio").elements.pop().set_value(60)
    await settle()
    assert current_spec(SP)["filters"]["max_debt_ratio"] == 60
    await user.should_see("资产负债率上限（%） 60")
    await user.should_see("需要先在「数据」页勾选「同时下载排雷数据」")
    user.find(marker="sp_run").click()
    await settle()
    assert await _wait(lambda: SP.get("result") is None, n=200)
    SP["riskf"]["max_debt_ratio"] = None
    state.STATE["sp_tab"] = "data"
    await user.open("/selection")
    assert await _wait(lambda: user.find(marker="sp_with_risk").elements, n=600)
    user.find(marker="sp_with_risk").elements.pop().set_value(True)
    await settle()
    await user.should_see("排雷数据还需约", retries=40)


@needs_stocks
async def test_selection_filter_add_edit_delete(user: User):
    """过滤条件：没设的不画输入框；从「添加条件」菜单加上（填建议值）→ 改值 → 删除后策略里没有这一项"""
    from gui.pages.selection import current_spec, sp_state
    sp_state()["stockf"]["max_price"] = None
    SP = await _open_selection(user, "bt")
    await user.should_not_see(marker="sp_max_price")
    user.find(marker="sp_add_filter").click()           # 先打开菜单
    user.find(marker="sp_add_filter:max_price").click()
    await settle()
    assert current_spec(SP)["filters"]["max_price"] == 50
    user.find(marker="sp_max_price").elements.pop().set_value(30)
    await settle()
    assert SP["stockf"]["max_price"] == 30 and current_spec(SP)["filters"]["max_price"] == 30
    await user.should_not_see(marker="sp_add_filter:max_price")       # 已设的条件不再出现在菜单里
    user.find(marker="sp_del_filter:max_price").click()
    await settle()
    assert "max_price" not in current_spec(SP)["filters"]
    await user.should_not_see(marker="sp_max_price")


@needs_stocks
async def test_selection_ext_filters_ui(user: User):
    """待办 49：行业筛选、排雷金融业豁免开关、因子区间筛选（含非法上下限校验与删除清理）"""
    from gui.pages.selection import current_spec, sp_state
    s = sp_state()
    s["indf"], s["risk_exempt_fin"], s["factorf"] = None, False, []
    s["riskf"]["max_debt_ratio"] = None
    SP = await _open_selection(user, "bt")

    # 1) 添加行业筛选并选择排除行业
    user.find(marker="sp_add_filter").click()
    user.find(marker="sp_add_filter:industry").click()
    await settle()
    ind_sel = user.find(marker="sp_ind_items").elements.pop()
    first_ind = next(iter(ind_sel.options))
    ind_sel.set_value([first_ind])
    await settle()
    assert current_spec(SP)["filters"]["industry"] == {"mode": "exclude", "items": [first_ind]}

    # 2) 添加资产负债率上限 → 出现金融业豁免复选框 → 删除排雷条件后豁免自动清零
    user.find(marker="sp_add_filter").click()
    user.find(marker="sp_add_filter:max_debt_ratio").click()
    await settle()
    user.find(marker="sp_risk_exempt_fin").elements.pop().set_value(True)
    await settle()
    assert current_spec(SP)["filters"].get("risk_exempt_fin") is True
    user.find(marker="sp_del_filter:max_debt_ratio").click()
    await settle()
    assert "risk_exempt_fin" not in current_spec(SP)["filters"]

    # 3) 添加因子区间筛选（默认 ret5 百分位 10~90）→ 输错下限>上限禁用回测按钮 → 修正 → 删除
    user.find(marker="sp_add_filter").click()
    user.find(marker="sp_add_filter:factor").click()
    await settle()
    assert current_spec(SP)["filters"]["factor_filters"] == [{"key": "ret5", "mode": "pct", "min": 10.0, "max": 90.0}]
    user.find(marker="sp_ff_min:0").elements.pop().set_value(95)
    await settle()
    assert not user.find(marker="sp_run").elements.pop().enabled
    user.find(marker="sp_ff_min:0").elements.pop().set_value(15)
    await settle()
    assert user.find(marker="sp_run").elements.pop().enabled
    assert current_spec(SP)["filters"]["factor_filters"][0]["min"] == 15.0
    user.find(marker="sp_del_ff:0").click()
    user.find(marker="sp_del_filter:industry").click()
    await settle()
    assert "factor_filters" not in current_spec(SP)["filters"] and "industry" not in current_spec(SP)["filters"]


@needs_stocks
async def test_selection_advanced_settings(user: User):
    """高级设置：都是默认值时收起、标题无小字；载入改过空仓月份等的已保存策略后自动展开，标题列出改过的项；
    在表单里改回默认值，小字随之消失"""
    from gui.pages.selection import current_spec
    SP = await _open_selection(user, "bt")
    adv = user.find(marker="sp_advanced").elements.pop()
    fadv = user.find(marker="sp_factor_advanced").elements.pop()
    assert adv.value is False and fadv.value is False
    await user.should_see("因子处理")
    await user.should_see("仓位、持仓与分红")
    assert user.find(marker="sp_advanced_summary").elements.pop().text == ""

    spec = {**current_spec(SP), "skip_months": [1, 4], "keep_n": 15, "position_pct": 80,
            "neutralize": {"industry": True, "size": False}}
    strategies.save_strategy("空仓1和4月", spec)
    state.STATE["sp_panel_key"] = None
    await user.open("/selection")                       # 重新打开页面，「载入已保存的策略」才列出它
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400)
    await settle()
    user.find(marker="sp_load_saved").click()
    await settle()
    adv = user.find(marker="sp_advanced").elements.pop()
    assert adv.value is True
    assert user.find(marker="sp_advanced_summary").elements.pop().text == "· 保留前 15 名、空仓 1、4 月、买入资金 80%"
    assert user.find(marker="sp_factor_advanced").elements.pop().value is True
    assert user.find(marker="sp_factor_advanced_summary").elements.pop().text == "· 行业中性"

    user.find(marker="sp_skip").elements.pop().set_value([])
    user.find(marker="sp_keep_n").elements.pop().set_value(None)
    await settle()
    assert user.find(marker="sp_advanced_summary").elements.pop().text == "· 买入资金 80%"
    assert "skip_months" not in current_spec(SP) and "keep_n" not in current_spec(SP)


@needs_stocks
async def test_selection_phase_check(user: User):
    """选股：点按钮做调仓日检验（每 3 天调仓 → 2 个相位）"""
    from gui.pages.selection import sp_state
    SP = sp_state()
    SP["reb"], SP["reb_n"] = "n", 3
    await _open_selection(user)
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    await settle()
    user.find(marker="phase_run").click()
    assert await _wait(lambda: SP.get("phase", {}).get("found"), n=2400)
    await settle()
    assert SP["phase"]["found"][0]["args"]["n"] == 3
    await user.should_see("调仓日检验")
    await user.should_not_see(marker="phase_run")


@needs_stocks
async def test_selection_plan_export_and_import(user: User, monkeypatch):
    """选股回测后导出方案（含自定义因子代码）；换一台电脑导入：确认代码 → 登记因子 → 自动回测并核对结果"""
    from simplequant import plan as plan_mod
    from simplequant.stocks import FACTORS, custom_factors as cf
    from gui.pages.selection import sp_state
    code = 'def factor(p):\n    return p["close"] / p["close"].shift(60) - 1\n'
    key = cf.save_factor("60日动量", code)
    SP = sp_state()
    SP["factors"] = [{"key": "ep", "weight": 1.0, "direction": 1}, {"key": key, "weight": 1.0, "direction": -1}]
    SP["name"] = "低估值反转"
    await _open_selection(user)
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    await settle()
    got = {}
    monkeypatch.setattr(ui.download, "content", lambda data, name, *a, **k: got.update(data=data, name=name))
    user.find(marker="sp_exp_plan").click()
    plan = plan_mod.loads(got["data"])
    metrics = SP["result"][0].metrics
    assert got["name"] == "低估值反转.sqplan" and plan["strategy"]["universe"] == "hs300"
    assert plan["custom_factors"][key]["code"] == code
    assert plan["result"]["total_return"] == metrics["total_return"]
    assert plan["range"][0] == "2022-01-04" and plan["warmup_start"] <= "2022-01-04"

    # 换一台「电脑」：自定义因子和界面状态都没有（选股数据相同）
    cf.delete_factor(key)
    state.reset()
    await user.open("/timing")                            # 择时工作台也能导入选股方案
    user.find(marker="plan_import").click()
    up = user.find(marker="plan_upload").elements.pop()
    await up.handle_uploads([up.SmallFileUpload("x.sqplan", "application/json", got["data"])])
    await user.should_see(marker="plan_review")
    await user.should_see("60日动量")
    go = user.find(marker="plan_go").elements.pop()
    assert not go.enabled                                 # 先确认代码
    user.find(marker="plan_trust").elements.pop().set_value(True)
    await settle()
    assert go.enabled
    user.find(marker="plan_go").click()
    assert await _wait(lambda: state.STATE.get("sp", {}).get("result"), n=2400)
    SP = state.STATE["sp"]
    assert key in FACTORS and FACTORS[key]["code"] == code
    assert SP["plan_check"][0] == "same", (SP["result"][0].metrics["total_return"], metrics["total_return"])
    await user.should_see("记录的结果一致")


@needs_stocks
async def test_selection_ml_weighting(user: User, monkeypatch):
    """机器学习合成：选岭回归 → 回测 → 显示样本外 IC 对比与因子重要性；导出的方案为第 3 版"""
    from simplequant import plan as plan_mod
    SP = await _open_selection(user)
    user.find(marker="sp_weighting").elements.pop().set_value("ml")
    await settle()
    user.find(marker="sp_ml_model").elements.pop().set_value("ridge")
    await settle()
    await user.should_see("岭回归：线性模型")
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=2400)
    await settle()
    res, spec, _ = SP["result"]
    assert spec["ml"] == {"model": "ridge", "window": 756, "alpha": 1.0}
    assert res.schedule.ml["model"] == "ridge" and res.schedule.ml["trainings"]
    await user.should_see("机器学习模型：岭回归")
    await user.should_see("样本外 IC 对比")
    await user.should_see("因子重要性")
    assert SP["result_range"][2] <= SP["result_range"][0]         # 有更早的数据时面板往前多取训练窗口
    got = {}
    monkeypatch.setattr(ui.download, "content", lambda data, name, *a, **k: got.update(data=data))
    user.find(marker="sp_exp_plan").click()
    plan = plan_mod.loads(got["data"])
    assert plan["version"] == 3 and plan["strategy"]["ml"]["model"] == "ridge"
    assert plan["warmup_start"] == SP["result_range"][2] and plan["result"]


@needs_stocks
async def test_selection_cash_dividend(user: User):
    SP = await _open_selection(user)
    user.find(marker="sp_dividend").elements.pop().set_value("cash")
    await settle()
    assert SP["dividend"] == "cash"
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    res, spec, _ = SP["result"]
    assert spec["dividend"] == "cash" and "dividend_cash" in res.metrics
    await user.should_see("收到现金分红")
    SP["dividend"] = "reinvest"


@needs_stocks
async def test_selection_run_script_menu(user: User):
    await _open_selection(user)
    from gui.pages.selection import run_script_dialog
    with user:
        run_script_dialog()      # 对话框能正常打开（上传后的运行流程见 tests/test_packaging.py）
    await user.should_see("选择导出的 .py 文件")


@needs_stocks
async def test_selection_custom_factor(user: User):
    from simplequant.stocks import FACTORS, custom_factors
    SP = await _open_selection(user, tab="cf")
    assert "def factor(p)" in SP["cf"]["code"]                      # 第一次打开放入带注释的示例
    user.find(marker="cf_trial").click()
    assert await _wait(lambda: SP.get("cf_trial"), n=600)
    await user.should_see("覆盖率")
    assert SP["cf_trial"][0] > 0.9

    user.find(marker="cf_save").click()                              # 没有名字不能保存
    assert not custom_factors.list_factors()
    user.find(marker="cf_name").type("乖离率")
    user.find(marker="cf_save").click()
    (key, d), = custom_factors.list_factors().items()
    assert d["name"] == "乖离率" and key in FACTORS
    await settle()
    SP["factors"] = [{"key": key, "weight": 1.0, "direction": 1}]
    SP["res"]["fkey"] = key

    user.find(marker="cf_code").elements.pop().set_value("def factor(p):\n    return p['nope']\n")
    user.find(marker="cf_trial").click()
    await user.should_see("第 2 行")

    import types                       # 刚分析过这个因子（线上 3.5.0：删除后重画因子研究 KeyError）
    SP["report"] = (key, 20, types.SimpleNamespace(summary=None))

    user.find(marker=f"cf_del:{key}").click()
    await user.should_see(marker="confirm-delete")
    user.find(marker="confirm-delete").click()
    assert await _wait(lambda: key not in FACTORS)
    await settle()
    assert all(f["key"] in FACTORS for f in SP["factors"]) and SP["res"]["fkey"] == "ep"
    assert SP["report"] is None



CF_AI_CODE = ('def factor(p):\n    """近 20 天上涨日成交额占比"""\n'
              '    up = p["amount"].where(p["close"] > p["close"].shift(1), 0.0)\n'
              '    total = p["amount"].rolling(20, min_periods=15).sum()\n'
              '    return up.rolling(20, min_periods=15).sum() / total.where(total > 0)\n')


@needs_stocks
async def test_selection_custom_factor_ai(user: User, monkeypatch):
    import json
    import simplequant.llm as llm
    from simplequant.stocks import custom_factors

    class Fake:
        sent = []

        def chat(self, system, messages, schema=None):
            Fake.sent.append(messages[-1]["content"])
            code = CF_AI_CODE if len(Fake.sent) == 1 else CF_AI_CODE.replace("shift(1)", "shift(-1)")
            return json.dumps({"name": "放量上涨", "understood": "上涨日成交额占 20 天总成交额的比例。",
                               "unsupported": ["新闻情绪"], "code": code, "direction": "higher",
                               "desc": "上涨日成交额占比"}, ensure_ascii=False)
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    SP = await _open_selection(user, tab="cf")
    user.find(marker="cf_ai_text").type("近20天放量上涨的程度，加上新闻情绪")
    user.find(marker="cf_ai_go").click()
    assert await _wait(lambda: SP["cf_ai"]["result"])
    await user.should_see("新闻情绪")
    await user.should_see("不会自动运行")
    assert SP["cf"]["code"] != CF_AI_CODE                            # 点「填入编辑器」之前不动编辑器
    user.find(marker="cf_ai_apply").click()
    await settle()
    assert SP["cf"]["code"] == CF_AI_CODE and SP["cf"]["name"] == "放量上涨" and SP["cf"]["key"] is None
    user.find(marker="cf_trial").click()
    assert await _wait(lambda: SP.get("cf_trial"), n=600)
    user.find(marker="cf_save").click()
    (key, d), = custom_factors.list_factors().items()
    assert d["name"] == "放量上涨" and d["desc"] == "上涨日成交额占比"
    # 在编辑器的代码基础上修改：代码一起发给模型；修正不了的偷看未来在编辑器下方提示
    user.find(marker="cf_ai_base").elements.pop().set_value(True)
    user.find(marker="cf_ai_go").click()
    assert await _wait(lambda: len(Fake.sent) >= 3)
    assert Fake.sent[1].startswith("Current code:") and "rolling(20" in Fake.sent[1]
    await _wait(lambda: not SP["cf_ai"]["result"].ok)
    user.find(marker="cf_ai_apply").click()
    await settle()
    assert SP["cf"]["key"] == key and "shift(-1)" in SP["cf"]["code"]
    await user.should_see("会用到未来的数据")
    custom_factors.delete_factor(key)
    SP["cf_ai"].update(text="", base=False, result=None)


MINE_VOL = ('def factor(p):\n    """20 日波动率"""\n'
            '    return p["pct_chg"].rolling(20, min_periods=15).std()\n')
MINE_LEAK = 'def factor(p):\n    """整段历史里的排名"""\n    return p["close"].rank(axis=0, pct=True)\n'


@needs_stocks
async def test_selection_mining(user: User, monkeypatch, tmp_path):
    import json
    import simplequant.llm as llm
    from simplequant.stocks import custom_factors

    class Fake:
        sent = []

        def chat(self, system, messages, schema=None):
            Fake.sent.append(messages[-1]["content"])
            time.sleep(1.5)                           # 等回复期间离开页面再回来
            return json.dumps({"factors": [{"name": "短期波动", "idea": "低波动", "code": MINE_VOL, "desc": "20 日波动率"},
                                           {"name": "历史排名", "idea": "x", "code": MINE_LEAK, "desc": ""}],
                               "notes": "先试低波动"}, ensure_ascii=False)
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    monkeypatch.setattr(custom_factors, "FACTOR_DIR", tmp_path / "factors")
    from gui.pages.selection import sp_state
    from simplequant.stocks import mining as MN
    from dataclasses import asdict
    sp_state()["mine"] = {"cfg": {**asdict(MN.MineConfig()), "rounds": 1, "per_round": 2, "min_t": 0.0,
                                  "max_corr": 0.99}, "miner": None, "saved": {}, "running": False}
    SP = await _open_selection(user, tab="mine")
    await user.should_see("自动运行")
    await user.should_see("检验期")
    user.find(marker="mine_start").click()
    assert await _wait(lambda: Fake.sent)
    await user.open("/factors")                       # 挖掘仍在后台跑：新页面接着显示，结束后刷新结果
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400)
    assert SP["mine"]["running"]
    await asyncio.sleep(1)
    await user.should_see("请模型提出")                 # 新页面接上了后台写的日志
    assert await _wait(lambda: not SP["mine"]["running"], n=1200)
    await asyncio.sleep(0.6)                          # 页面定时器发现结束、刷新结果
    miner = SP["mine"]["miner"]
    assert len(Fake.sent) == 1 and miner.result["calls"] == 1
    assert [c.status for c in miner.candidates] == ["accepted", "lookahead"]
    await user.should_see("入选因子")
    await user.should_see("与现有因子比较")
    await user.should_see("达到门槛")
    user.find(marker="mine_export")
    c = miner.accepted[0]
    user.find(marker=f"mine_save:{c.name}").click()
    if not c.held:                                    # 检验期没保持住时先确认
        await settle()
        user.find(marker="confirm-save").click()
    assert await _wait(lambda: custom_factors.list_factors())
    (key, d), = custom_factors.list_factors().items()
    assert d["name"] == "短期波动" and d["code"] == MINE_VOL and d["direction"] == c.direction
    monkeypatch.undo()
    custom_factors.load_all()


SEL_AI_REPLY = {"name": "低估值高质量", "understood": "每月选 15 只 EP 高、ROE 高的股票，行业中性。",
                "unsupported": ["股息率"], "universe": "hs300",
                "factors": [{"key": "ep", "direction": "higher", "weight": 1}, {"key": "roe", "direction": "higher", "weight": 1}],
                "weighting": "manual", "top_n": 15, "rebalance": "monthly", "rebalance_days": 20, "exclude_st": True,
                "min_list_days": 250, "neutralize_industry": True, "neutralize_size": False, "position_pct": 95}


@needs_stocks
async def test_selection_ai_and_ic_weighting(user: User, monkeypatch):
    import json
    import simplequant.llm as llm

    class Fake:
        sent = []

        def chat(self, system, messages, schema=None):
            if schema is None:
                Fake.explained = messages[-1]["content"]
                return "- 跑赢基准\n- 换手偏高"
            Fake.sent.append(messages[-1]["content"])
            return json.dumps(SEL_AI_REPLY, ensure_ascii=False)
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    SP = await _open_selection(user)
    user.find(marker="sp_ai_text").type("每月选15只便宜、ROE高的，行业分散，最好高股息")
    user.find(marker="sp_ai_go").click()
    assert await _wait(lambda: SP.get("ai"))
    await user.should_see("股息率")
    user.find(marker="sp_ai_apply").click()
    await settle()
    assert [f["key"] for f in SP["factors"]] == ["ep", "roe"] and SP["top_n"] == 15 and SP["ni"] is True
    # 在当前方案基础上修改：表单里的方案随描述一起发给模型
    user.find(marker="sp_ai_base").elements.pop().set_value(True)
    user.find(marker="sp_ai_go").click()
    assert await _wait(lambda: len(Fake.sent) == 2)
    assert Fake.sent[-1].startswith("Current strategy:") and '"roe"' in Fake.sent[-1]
    user.find(marker="sp_weighting").elements.pop().set_value("ic")
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    res, spec, _ = SP["result"]
    assert spec["weighting"] == "ic" and spec["neutralize"]["industry"]
    await user.should_see(marker="sp_explain")                     # AI 解读选股回测结果
    user.find(marker="sp_explain").click()
    assert await _wait(lambda: SP.get("explanation"))
    assert "open_positions_at_end" in Fake.explained and "pnl_by_symbol_top" in Fake.explained
    from simplequant.stocks import StockStore
    ind = StockStore().load_industry()
    for codes in list(res.schedule.picks.values())[-5:]:
        assert ind.reindex(codes).nunique() >= 5                       # 每期分散在多个行业


def _cb_ready():
    from simplequant.stocks import universe
    return universe.ready("cb")


needs_cb = pytest.mark.skipif(not _cb_ready(), reason="可转债数据未下载")


async def _open_cb(user: User, tab="bt"):
    """切换到「可转债（全市场）」，从 2021 年开始"""
    import datetime as dt
    from gui.pages.selection import sp_state
    SP = sp_state()
    SP["ranges"]["cb"] = (dt.date(2021, 1, 4), dt.date(2100, 1, 1))
    await user.open(_sel_route(tab))
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=1200)
    await settle()
    state.STATE["sp_panel_key"] = None
    user.find(marker="sp_universe").elements.pop().set_value("cb")
    assert await _wait(lambda: (state.STATE.get("sp_panel_key") or (None,))[0] == "cb", n=1200), "转债面板没有载入"
    await settle()
    return SP


@needs_cb
async def test_selection_cb_backtest(user: User):
    SP = await _open_cb(user)
    assert [f["key"] for f in SP["factors"]] == ["cb_double_low"]      # 切换后默认「双低」
    assert SP["excl_st"] is False and SP["min_list"] == 0
    cond = user.find(marker="sp_chip:cond").elements.pop().default_slot.children[1].text
    assert cond == "过滤 3 项"                                   # 默认的价格上限、成交额下限、剩余期限下限
    user.find(marker="cb_max_price").elements.pop().set_value(125)
    await settle()
    assert SP["cbf"]["max_price"] == 125
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    res, spec, _ = SP["result"]
    assert spec["universe"] == "cb" and spec["filters"]["max_price"] == 125 and "dividend" not in spec
    assert (res.orders["size"] % 10 == 0).all() and (res.orders["size"] % 100 != 0).any()
    await user.should_see("中证转债指数")
    # 切回股票池：股票的因子和条件还在
    if _hs300_ready():
        user.find(marker="sp_universe").elements.pop().set_value("hs300")
        await settle()
        assert SP["excl_st"] is True and "cb_double_low" not in [f["key"] for f in SP["factors"]]


@needs_cb
@needs_stocks
async def test_selection_load_saved_cb_strategy_switches_universe(user: User):
    """在沪深300下载入可转债策略：股票池下拉框、面板、因子和条件都换成可转债的"""
    strategies.save_strategy("转债双低", {
        "kind": "selection", "universe": "cb", "factors": [{"key": "cb_double_low", "weight": 1, "direction": -1}],
        "top_n": 15, "rebalance": "monthly", "position_pct": 95,
        "filters": {"exclude_st": False, "min_list_days": 0, "max_price": 120.0, "min_amount": None},
        "broker": {"cash": 50_000.0, "commission": 0.00005, "min_commission": 1.0, "stamp_duty": 0.0}})
    SP = await _open_selection(user)
    user.find(marker="sp_load_saved").click()
    assert await _wait(lambda: (state.STATE.get("sp_panel_key") or (None,))[0] == "cb", n=1200)
    await settle()
    assert user.find(marker="sp_universe").elements.pop().value == "cb"
    assert SP["top_n"] == 15 and SP["cbf"]["max_price"] == 120 and SP["cbf"]["min_amount"] is None
    assert [f["key"] for f in SP["factors"]] == ["cb_double_low"]
    b = state.STATE["sp_cb_broker"]                                      # 资金与费率一起恢复
    assert b["cash"] == 50_000 and b["custom"][b["preset"]]["commission"] == 0.5


@needs_cb
async def test_selection_saved_strategy_keeps_cash(user: User):
    """保存时记下资金与费率；改了资金再载入，恢复成保存时的；较早保存、没记资金的策略不动当前资金"""
    SP = await _open_cb(user)

    async def reopen():                                   # 重新打开页面，等面板载入完
        state.STATE["sp_panel_key"] = None
        await user.open("/selection")
        assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=1200)
        await settle()
    state.STATE["sp_cb_broker"]["cash"] = 50_000
    await reopen()
    user.find(marker="sp_name").type("双低5万")
    user.find(marker="sp_save").click()
    assert strategies.strategy_brokers()["双低5万"]["cash"] == 50_000
    assert "broker" not in strategies.list_strategies()["双低5万"]           # 策略描述本身不带资金
    strategies.save_strategy("旧策略", strategies.list_strategies()["双低5万"])
    state.STATE["sp_cb_broker"]["cash"] = 200_000
    await reopen()
    for name, cash in (("旧策略", 200_000), ("双低5万", 50_000)):    # 载入后表单重画，下拉框每次重新找
        next(e for e in user.find(kind=ui.select).elements if e.props.get("label") == "载入已保存的选股策略")             .set_value(name)
        user.find(marker="sp_load_saved").click()
        await settle()
        assert SP["name"] == name and state.STATE["sp_cb_broker"]["cash"] == cash
    await user.should_see("双低5万")


@needs_cb
async def test_selection_cb_research_and_data_tab(user: User):
    SP = await _open_cb(user, "res")
    assert SP["res"]["fkey"].startswith("cb_") or SP["res"]["fkey"] in ("ret5", "ret20")
    user.find(marker="sp_res_factor").elements.pop().set_value("cb_double_low")
    user.find(marker="sp_analyze").click()
    assert await _wait(lambda: SP.get("report"), n=1200)
    await user.should_see("IC 均值")
    state.STATE["data_tab"] = "cb"                    # 数据中心的「可转债」标签
    await user.open("/data")
    await user.should_see("可转债总数")
    await user.should_see("回测规则说明")


@needs_stocks
async def test_selection_walkforward(user: User):
    from gui.pages.selection import sp_state
    SP = sp_state()
    SP["wf_cfg"].update(workers=1, train=12, test=12)
    SP = await _open_selection(user, "wf")
    W = SP["wf_cfg"]
    W["ranges"]["top_n"] = (5, 13, 8)                  # 缩小网格：持股数 5 / 13，只按月调仓
    W["reb"] = ["monthly"]
    ctx_reload = user.find(marker="spwf_workers").elements.pop()
    ctx_reload.set_value(1)                            # 触发重新估算
    await user.should_see("每组仅需完整回测一次")
    user.find(marker="spwf_run").click()
    assert await _wait(lambda: SP.get("wf"), n=3000)
    res = SP["wf"]["res"]
    assert len(res.windows) >= 2 and len(res.grid) == 2
    await user.should_see("滚动效率 WFE")
    user.find(marker="spwf_apply").click()
    await settle()
    assert SP["top_n"] == int(res.windows["top_n"].iloc[-1])


# ---------------- 设置 ----------------
def test_masthead_date():
    """侧栏报头日期：中文「年月日　星期」，英文「星期, 月 日, 年」"""
    import datetime as dt
    from nicegui import app
    from gui import common, layout
    day = dt.date(2026, 11, 3)                       # 星期二
    common.set_lang("zh")
    assert layout._masthead_date(day) == "2026年11月3日　星期二"
    common.set_lang("en")
    assert layout._masthead_date(day) == "Tuesday, Nov. 3, 2026"
    app.storage.general.pop("lang", None)


async def test_home_ui_switched_note(user: User, lib_dir):
    """经典界面移除后：已有数据的老用户（没选过界面、或选的是经典）首页提示一次，点「知道了」后不再出现；
    3.x 里明确选过新版的、新装的（之后有了数据也）不提示"""
    from nicegui import app
    await user.open("/")
    await user.should_not_see(marker="home_ui_switched")         # 新装：没有数据，也没有报告
    _save_prices()
    await user.open("/")
    await user.should_not_see(marker="home_ui_switched")         # 新装后下了数据（如首页的示例回测）：仍不提示
    app.storage.general.pop("ui_switch_seen")                    # 老用户：升级上来时已有数据
    await user.open("/")
    await user.should_see(marker="home_ui_switched")
    user.find(marker="home_ui_switched_ok").click()
    await settle()
    assert app.storage.general["ui_switch_seen"]
    await user.open("/")
    await user.should_not_see(marker="home_ui_switched")
    app.storage.general.pop("ui_switch_seen")
    app.storage.general["ui"] = "classic"                    # 3.x 里选了经典：也提示
    await user.open("/")
    await user.should_see(marker="home_ui_switched")
    app.storage.general["ui"] = "new"                        # 选过新版：不提示
    await user.open("/")
    await user.should_not_see(marker="home_ui_switched")


@pytest.fixture
def tele_on(tmp_path, monkeypatch):
    """启用使用统计（写临时文件）；后台发送换成只记次数，测试里不联网"""
    from simplequant import telemetry
    monkeypatch.delenv("SIMPLEQUANT_UI_SCRIPT", raising=False)
    monkeypatch.delenv("SIMPLEQUANT_TELEMETRY", raising=False)
    telemetry.activate(path=tmp_path / "telemetry.json")
    sent = []
    monkeypatch.setattr(telemetry, "send_async", lambda delay=5: sent.append(delay))
    yield telemetry, sent
    telemetry.deactivate()


async def test_home_telemetry_ask_once(user: User, tele_on):
    """首页首次展示默认开启告知条：点「知道了」确认开启并收起，之后不再提示；没启用统计时不提示"""
    telemetry, sent = tele_on
    await user.open("/")
    await user.should_see(marker="home_tele")
    await user.should_see(marker="home_tele_decline")
    assert telemetry.consent() is None and telemetry.due()   # 默认开启
    user.find(marker="home_tele_ok").click()
    await settle()
    assert telemetry.consent() is True and sent == [1]
    await user.open("/")
    await user.should_not_see(marker="home_tele")
    telemetry.deactivate()
    await user.open("/")
    await user.should_not_see(marker="home_tele")


async def test_home_telemetry_decline(user: User, tele_on):
    telemetry, sent = tele_on
    await user.open("/")
    user.find(marker="home_tele_decline").click()
    await settle()
    assert telemetry.consent() is False and sent == []
    telemetry.count("page:/")
    assert telemetry.payload()["days"][0]["counts"] == {}


async def test_telemetry_preview_shows_payload(user: User, tele_on):
    """「查看会发送什么」显示的就是 payload() 原文"""
    telemetry, _ = tele_on
    await user.open("/")
    user.find(marker="home_tele_preview").click()
    await user.should_see(marker="tele_preview_dialog")
    await user.should_see(telemetry.payload()["install_id"])


async def test_settings_telemetry_and_feedback(user: User, tele_on, monkeypatch):
    """设置页：默认开启，关闭即停止并清空，重新打开可恢复；反馈框提交成功后清空，失败显示原因"""
    telemetry, sent = tele_on
    got = []
    results = iter(["ok", "rate_limited"])
    monkeypatch.setattr(telemetry, "send_feedback", lambda text: got.append(text) or next(results))
    await user.open("/settings")
    sw = user.find(marker="set_tele").elements.pop()
    assert sw.value is True
    sw.set_value(False)
    assert telemetry.consent() is False and sent == []
    sw.set_value(True)
    assert telemetry.consent() is True and sent == [1]
    box = user.find(marker="set_fb_text").elements.pop()
    box.set_value("回测很快")
    user.find(marker="set_fb_send").click()
    await user.should_see(t_("set.fb_ok"))
    assert got == ["回测很快"] and box.value == ""
    box.set_value("再来一条")
    user.find(marker="set_fb_send").click()
    await user.should_see(t_("set.fb_rate_limited"))


async def test_settings_feedback_without_telemetry(user: User):
    """没启用统计（如源码版设了 SIMPLEQUANT_TELEMETRY=0）：不显示开关，反馈框照常可用"""
    await user.open("/settings")
    await user.should_not_see(marker="set_tele")
    await user.should_see(marker="set_fb_text")


def t_(key: str) -> str:
    from gui.common import t
    return t(key)


async def test_settings_no_ui_switch(user: User):
    """经典界面移除后：设置页没有「界面」开关，每页都是侧栏"""
    await user.open("/settings")
    await user.should_see(marker="sq_sidebar")
    await user.should_see(marker="llm_preset")
    await user.should_not_see(marker="set_ui")


async def test_new_ui_page_eyebrow(user: User):
    """页面眉标：所在栏目，与标题相同时用英文大写"""

    async def eyebrow(route):
        await user.open(route)
        await user.should_see(marker="page_eyebrow")
        return user.find(marker="page_eyebrow").elements.pop().text

    assert await eyebrow("/timing") == "择时策略"
    assert await eyebrow("/factors") == "FACTOR LAB"
    assert await eyebrow("/paper") == "PAPER TRADING"
    assert await eyebrow("/settings") == "SETTINGS"


def test_narrow_rules_shared_by_media_and_container():
    """窄宽度规则：按内容区（@container sqpage），老内核退回按窗口（@media），两边用同一份规则"""
    from gui import theme
    for w, rules in ((1150, theme._NARROW_1150), (860, theme._NARROW_860), (640, theme._NARROW_640)):
        assert f"@media (max-width: {w}px) {{" in theme.CSS and f"@container sqpage (max-width: {w}px) {{" in theme.CSS
        assert theme.CSS.count(rules) == 2
    assert ".sq-new .q-page-container { container: sqpage / inline-size; }" in theme.CSS


async def test_new_ui_home_progress(user: User, paper_dir):
    """新版首页：「继续上次的工作」显示四步进度（未保存 → 建议先设置；保存并开了模拟账户 → 只差验证），
    点一步去对应的页面；「工具」那一行不显示（侧栏有）"""
    from gui import history
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account
    history.clear()
    spec = {"kind": "template", "template": "sma_cross", "params": {}}
    history.add("bt", "均线", "510300 · 日线", {"total_return": 0.25}, data="510300", strategy="均线",
                restore={"spec": {"name": "均线", **spec}, "ids": [], "range": ["2024-01-02", "2024-12-31"], "broker": {}})

    def cell(k):
        return user.find(marker=f"prog:{k}").elements.pop()

    await user.open("/")
    await user.should_see(marker="home_continue")
    await user.should_not_see(marker="home_tools:ov")
    assert "next" in cell("setup").classes and "ok" in cell("backtest").classes
    assert cell("verify").props["title"] == "03 验证"          # 内存里没有这次回测：不知道做了哪些检验

    strategies.save_strategy("均线", spec)
    create_account("均线账户", spec, BrokerConfig(), "2026-01-05",
                   assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    await user.open("/")
    assert [k for k in ("setup", "backtest", "verify", "paper") if "ok" in cell(k).classes] == ["setup", "backtest", "paper"]
    assert "next" in cell("verify").classes
    user.find(marker="prog:paper").click()
    await user.should_see(marker="pp_run_all")


def _expanded(user: User, marker: str) -> bool:
    return bool(user.find(marker=marker).elements.pop().value)


async def test_new_ui_timing_workbench(user: User, lib_dir):
    """择时工作台：改策略 → 运行 → 设置收起、报告出来 → 点进度「设置」展开 → 写到一半的条件还在 → 再运行；
    运行不自动保存；保存后进度「设置」打勾，再改规则变成「有改动未保存」"""
    _save_prices()
    S = state.strategy()
    BT = lambda: state.STATE.get("bt", {})
    cell = lambda k: user.find(marker=f"prog:{k}").elements.pop()

    await user.open("/timing")
    await user.should_see(marker="timing_strategy")
    assert "on" in user.find(marker="nav:/timing").elements.pop().classes
    assert _expanded(user, "bt_setup")                       # 还没有结果：设置展开
    assert "current" in cell("setup").classes
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    user.find(marker="add:buy").click()                      # 多加一条买入条件（写到一半）
    await settle()
    n = len(S["rule"]["buy"]["conditions"])
    user.find(marker="run").click()
    assert await _wait(lambda: BT().get("result") is not None)
    await settle()
    assert not _expanded(user, "bt_setup")                   # 运行完收起
    await user.should_see("可信度检查")
    await user.should_see("验证 →")                           # 报告的「下一步」与四步进度同编号（03 验证）
    await user.should_not_see("参数优化 →")
    assert BT()["spec"]["kind"] == "rule" and len(BT()["spec"]["rule"]["buy"]["conditions"]) == n
    assert not strategies.list_strategies()                  # 运行不自动保存
    assert {"ok", "current"} <= set(cell("backtest").classes)

    user.find(marker="prog:verify").click()
    await settle()
    assert "current" in cell("verify").classes

    user.find(marker="prog:setup").click()
    await settle()
    assert _expanded(user, "bt_setup")
    assert "current" in cell("setup").classes and "current" not in cell("verify").classes
    cid = S["rule"]["buy"]["conditions"][-1]["_id"]
    assert len(S["rule"]["buy"]["conditions"]) == n and user.find(marker=f"del:{cid}").elements

    user.find(marker="bt_save_name").elements.pop().set_value("均线条件")
    await settle()
    assert S["name"] == "均线条件"                           # 名称框与编辑器同一个名字
    user.find(marker="bt_save").click()
    await settle()
    assert strategies.list_strategies()["均线条件"]["kind"] == "rule"
    assert "均线条件" in strategies.strategy_brokers()          # 连同资金与费率一起保存
    assert "ok" in cell("setup").classes
    await user.should_see("已保存的策略（1）")

    user.find(marker=f"del:{cid}").click()                   # 再改规则
    await settle()
    assert "有改动未保存" in cell("setup").props["title"] and "ok" not in cell("backtest").classes
    first = BT()["result"]
    user.find(marker="run").click()
    assert await _wait(lambda: BT().get("result") is not None and BT()["result"] is not first)
    assert len(BT()["spec"]["rule"]["buy"]["conditions"]) == n - 1


async def test_new_ui_run_compare(user: User, lib_dir):
    """择时工作台「与上次相比」：第一次运行不显示；再运行一次写「策略未改动」；换成规则策略后写出换了什么；
    「最近 n 次运行」弹窗列出每次运行"""
    from ui.shared import run_diff
    _save_prices()
    BT = lambda: state.STATE.get("bt", {})
    runs = lambda: state.STATE["runs"]["timing"]

    async def run_once():
        before = BT().get("result")
        user.find(marker="run").click()
        assert await _wait(lambda: BT().get("result") is not None and BT()["result"] is not before)
        await settle()

    await user.open("/timing")
    await run_once()
    await user.should_not_see(marker="run_diff")             # 只运行过一次
    await run_once()
    await user.should_see(marker="run_diff")
    await user.should_see("策略未改动")

    user.find(marker="prog:setup").click()
    await settle()
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    await run_once()
    lines = run_diff(runs()[1], runs()[0], "zh")
    assert lines[0].endswith("→ 规则策略") and lines[-1].startswith("年化收益率")
    await user.should_see(lines[0])

    user.find(marker="run_history").click()
    await settle()
    await user.should_see(marker="run_history_dialog")
    await user.should_see("最近 3 次运行")
    await user.should_see("本次启动后的第一次运行")
    assert len(user.find(marker="run_item:2").elements) == 1



async def test_new_ui_timing_errors_and_saved(user: User, lib_dir):
    """工作台：规则有错时不能运行；载入已保存的策略恢复它的资金；没有数据时只显示编辑器，也能保存"""
    from simplequant.engine import BrokerConfig
    from dataclasses import asdict
    strategies.save_strategy("五万均线", {"kind": "template", "template": "sma_cross", "params": {"fast": 7}},
                             broker=asdict(BrokerConfig(cash=50_000)))
    await user.open("/timing")                               # 还没有数据
    await user.should_see("前往数据页")
    await user.should_see(marker="mode")
    user.find(marker="bt_save_name").elements.pop().set_value("草稿")
    user.find(marker="bt_save").click()
    assert "草稿" in strategies.list_strategies()

    _save_prices()
    await user.open("/timing")
    user.find(marker="mode").elements.pop().set_value("rule")
    await settle()
    S = state.strategy()
    for c in list(S["rule"]["buy"]["conditions"]):
        user.find(marker=f"del:{c['_id']}").click()
    await settle()
    assert not user.find(marker="run").elements.pop().enabled
    user.find(marker="load_saved:五万均线").click()
    await settle()
    assert S["mode"] == "template" and S["name"] == "五万均线"
    assert user.find(marker="run").elements.pop().enabled
    assert state.STATE["bt_broker"]["cash"] == 50_000
    assert user.find(marker="bt_save_name").elements.pop().value == "五万均线"
    assert "ok" in user.find(marker="prog:setup").elements.pop().classes


async def test_new_ui_entries_open_workbench(user: User, lib_dir):
    """各入口都到择时工作台并停在对应的位置：首页「开始新的工作」（设置展开、对应的编写方式）、
    首页「打开回测报告」（恢复策略并重新运行）"""
    from gui import history
    history.clear()
    _save_prices(n=700)
    S = state.strategy
    BT = lambda: state.STATE.get("bt", {})

    await user.open("/")
    user.find(marker="start:code").click()
    await user.should_see(marker="timing_strategy")
    assert S()["mode"] == "code" and _expanded(user, "bt_setup")

    await _open_timing(user, "boll_breakout")
    user.find(marker="run").click()
    assert await _wait(lambda: BT().get("result") is not None)
    assert history.recent()[0]["restore"]["spec"]["template"] == "boll_breakout"

    state.reset()                                            # 相当于重启
    await user.open("/")
    user.find(marker="open_report").click()
    await user.should_see(marker="timing_strategy")
    assert await _wait(lambda: BT().get("result") is not None)
    assert S()["mode"] == "template" and S()["tpl_key"] == "boll_breakout"


async def test_new_ui_timing_verify_tab(user: User, lib_dir):
    """工作台「验证」标签：用设置区的数据与策略做参数优化 → 以最优参数回测（回到报告、提示挑选次数）→ 报告「下一步」
    回到验证 → 滚动优化；做过的检验记进报告记录，重启后首页进度的「验证」仍是完成"""
    from gui import history
    history.clear()
    _save_prices(n=900)
    _opt_setup()
    S = state.strategy()
    S["tpl_key"] = "sma_cross"
    O, BT = state.STATE["opt"], lambda: state.STATE.get("bt", {})
    tab = lambda: user.find(marker="timing_panels").elements.pop().value
    sub = lambda k: next(e for e in user.find(marker=f"vf:{k}").elements.pop().descendants() if "sq-vf-sub" in e.classes)

    await user.open("/timing")
    user.find(marker="tab:verify").click()
    await settle()
    assert tab() == "verify"
    await user.should_see("组参数")                         # 默认选中参数优化
    assert sub("credibility").text == "回测后自动完成"
    user.find(marker="opt_run").click()
    assert await _wait(lambda: O.get("result"))
    await user.should_see("优化结果")
    await settle()
    assert "ok" in sub("optimize").classes
    assert "ok" in user.find(marker="prog:verify").elements.pop().classes

    await user.should_see(marker="use_best")
    user.find(marker="use_best").click()
    assert await _wait(lambda: BT().get("result") is not None)
    assert tab() == "report"
    best = O["result"]["best_spec"]
    assert S["tpl_params"]["sma_cross"] == best["params"]
    tuned = [c for c in BT()["checks"] if c["key"] == "cred.tuned"]
    assert tuned and tuned[0]["args"]["n"] == O["result"]["tried"]
    assert history.recent()[0]["verify"]["optimize"] is True      # 最优组合也算做过参数优化

    await user.should_see(marker="next_opt")
    user.find(marker="next_opt").click()
    await settle()
    assert tab() == "verify"

    for ranges in O["ranges"].values():                     # 每个参数 2 个取值，滚动优化跑得快
        for path, (a, b, s) in list(ranges.items()):
            ranges[path] = (a, a + s, s)
    user.find(marker="vf:walkforward").click()
    await settle()
    assert O["mode"] == "wf"
    await user.open("/timing")                               # 重画一次，范围生效；仍停在验证标签的滚动优化
    assert tab() == "verify"
    await user.should_see("个窗口")
    user.find(marker="wf_run").click()
    assert await _wait(lambda: O.get("wf"))
    await settle()
    assert "ok" in sub("walkforward").classes
    assert history.recent()[0]["verify"]["walkforward"] is True

    state.reset()                                            # 重启：内存里的结果没了，首页按记录显示
    await user.open("/")
    assert "ok" in user.find(marker="prog:verify").elements.pop().classes


def _body_classes(user: User) -> list:
    """ui.query("body") 加到 body 上的 class"""
    from nicegui.elements.query import QueryElement
    return next(e.props["classes"] for e in user.client.elements.values()
                if isinstance(e, QueryElement) and e.props["selector"] == "body")


async def test_new_ui_sidebar(user: User, paper_dir):
    """新版侧栏：当前栏目高亮；模拟盘旁显示全部账户的待执行交易合计（暂停的不算，没有时不显示）；
    窄窗口的展开 / 收起记住状态，换页后仍然有效"""
    from nicegui import app
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account
    spec = {"kind": "template", "template": "buy_hold", "params": {}}
    asset = [{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}]

    def make(name, signals, status="active"):
        acc = create_account(name, spec, BrokerConfig(), "2026-01-05", assets=asset)
        acc.status = status
        acc.save()
        acc.save_state({"as_of": "2026-01-20", "execute_on": "2026-01-21", "value": 100_000.0, "positions": [],
                        "signals": [{"symbol": "510300", "side": "buy", "size": 100, "ref_price": 4.0}] * signals})

    await user.open("/")
    await user.should_see(marker="sq_sidebar")
    await user.should_see(marker="side_date")                  # 报头日期
    await user.should_see("研究")                               # 分组名
    await user.should_not_see(marker="nav_badge")              # 没有模拟账户
    assert "on" in user.find(marker="nav:/").elements.pop().classes

    make("两笔", 2)
    make("一笔", 1)
    make("暂停", 4, status="paused")
    await user.open("/data")
    assert user.find(marker="nav_badge").elements.pop().text == "3"
    paper = user.find(marker="nav:/paper").elements.pop()
    assert paper.props["aria-label"] == "模拟盘 · 3 笔待执行交易" and "aria-current" not in paper.props
    assert user.find(marker="nav:/data").elements.pop().props["aria-current"] == "page"

    assert "sq-side-open" not in _body_classes(user)
    user.find(marker="nav_collapse").click()                  # 展开
    assert app.storage.general["side_open"] is True
    assert "sq-side-open" in _body_classes(user)
    user.find(marker="nav:/tools").click()                    # 换页后仍是展开的
    await user.should_see(marker="tools_tabs")
    assert "sq-side-open" in _body_classes(user)
    user.find(marker="nav_collapse").click()                  # 收起
    assert app.storage.general["side_open"] is False
    assert "sq-side-open" not in _body_classes(user)


async def test_settings_preset_and_save(user: User, monkeypatch, tmp_path):
    import simplequant.llm as llm
    from simplequant.llm.config import load_config as real_load
    real_save = llm.save_config
    monkeypatch.setattr(llm, "load_config", lambda: None)
    monkeypatch.setattr(llm, "save_config", lambda cfg: real_save(cfg, tmp_path / "llm.json"))
    await user.open("/settings")
    assert user.find(marker="llm_preset").elements.pop().value == "hosted"
    await user.should_not_see(marker="llm_model")
    await user.should_see(marker="llm_quota")
    user.find(marker="llm_preset").elements.pop().set_value("deepseek")
    await user.should_see(marker="llm_model")
    assert user.find(marker="llm_base_url").elements.pop().value == "https://api.deepseek.com"
    assert user.find(marker="llm_json_mode").elements.pop().value == "json_object"
    user.find(marker="llm_api_key").elements.pop().set_value("sk-test")
    user.find(marker="llm_save").click()
    await user.should_see("已保存。")
    await user.should_not_see(str(llm.CONFIG_PATH))          # 本机路径只在「打开所在文件夹」的悬停提示里
    cfg = real_load(tmp_path / "llm.json")
    assert cfg.provider == "openai" and cfg.model == "deepseek-chat" and cfg.api_key == "sk-test"


async def test_settings_hosted_quota(user: User, monkeypatch, tmp_path):
    """托管模式查询 AI 余量，测试连接不消耗额度，切换预设时保留各自的密钥。"""
    import simplequant.llm as llm
    from simplequant.llm.config import load_config as real_load, save_config as real_save
    path = tmp_path / "llm.json"
    monkeypatch.setattr(llm, "load_config", lambda: real_load(path))
    monkeypatch.setattr(llm, "save_config", lambda cfg: real_save(cfg, path))
    calls = []

    def fake_quota(key, timeout=10.0, lang="zh"):
        calls.append(key)
        if key:
            return {"mode": "voucher", "ai_total": 100, "ai_left": 88, "pack_total": 3, "pack_left": 2}
        return {"mode": "trial", "ai_total": 5, "ai_left": 4}

    monkeypatch.setattr(llm, "query_quota", fake_quota)
    monkeypatch.setattr(llm, "ping", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("hosted test must not call ping")))
    await user.open("/settings")
    # 托管模式下点「测试连接」走免费余量查询，不消耗 AI 次数
    user.find(marker="llm_test").click()
    await user.should_see("本次测试未消耗额度")
    await user.should_see("剩余 AI 次数 4 / 5 次")
    assert calls == [""]
    # 旧服务端仍可能返回数据包字段，界面只显示 AI 余量。
    user.find(marker="llm_api_key").elements.pop().set_value("sq-AIVOUCHER")
    user.find(marker="llm_quota").click()
    await user.should_see("剩余 AI 次数 88 / 100 次")
    await user.should_not_see("剩余云端数据包下载")
    await user.should_not_see(marker="set_go_cloud_pack")
    # 切到 DeepSeek 填自有 key，再切回 hosted 与 DeepSeek 时各自自动带出，无需重输
    user.find(marker="llm_preset").elements.pop().set_value("deepseek")
    assert user.find(marker="llm_api_key").elements.pop().value == ""
    user.find(marker="llm_api_key").elements.pop().set_value("sk-deepseek-key")
    user.find(marker="llm_preset").elements.pop().set_value("hosted")
    assert user.find(marker="llm_api_key").elements.pop().value == "sq-AIVOUCHER"
    user.find(marker="llm_preset").elements.pop().set_value("deepseek")
    assert user.find(marker="llm_api_key").elements.pop().value == "sk-deepseek-key"
    user.find(marker="llm_save").click()
    await user.should_see("已保存。")
    saved = real_load(path)
    assert saved.preset_keys["hosted"] == "sq-AIVOUCHER"
    assert saved.preset_keys["deepseek"] == "sk-deepseek-key"


async def test_settings_test_then_save(user: User, monkeypatch, tmp_path):
    """连接测试还没返回就点了保存（线上 3.5.0：转圈已被 msg.clear() 删掉，再删报 RuntimeError）"""
    import threading
    import simplequant.llm as llm
    real_save = llm.save_config
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek"))
    monkeypatch.setattr(llm, "save_config", lambda cfg: real_save(cfg, tmp_path / "llm.json"))
    gate = threading.Event()
    monkeypatch.setattr(llm, "ping", lambda provider: gate.wait(10) and "pong")
    await user.open("/settings")
    user.find(marker="llm_api_key").elements.pop().set_value("sk-test")
    user.find(marker="llm_test").click()
    await user.should_see("正在")
    user.find(marker="llm_save").click()
    await user.should_see("已保存。")
    gate.set()
    await user.should_see("连接成功，模型回复：pong")


async def test_settings_library_sync_switch(user: User, monkeypatch, tmp_path):
    """设置页「模拟盘更新后，同时将本地数据库更新至最新」：默认开，关掉后存进 paper/options.json"""
    from simplequant.paper import account as acc_mod, library_sync
    monkeypatch.setattr(acc_mod, "PAPER_ROOT", tmp_path)
    await user.open("/settings")
    sw = user.find(marker="set_lib_sync").elements.pop()
    assert sw.value is True
    sw.value = False
    await settle()
    assert not library_sync.enabled()


async def test_settings_keeps_saved_key(user: User, monkeypatch, tmp_path):
    """已保存的 key：打开设置页能看到，不改直接保存、换页再回来都不会丢"""
    import simplequant.llm as llm
    from simplequant.llm.config import load_config as real_load, save_config as real_save
    path = tmp_path / "llm.json"
    real_save(llm.LLMConfig.from_preset("deepseek", api_key="sk-abc"), path)
    monkeypatch.setattr(llm, "load_config", lambda: real_load(path))
    monkeypatch.setattr(llm, "save_config", lambda cfg: real_save(cfg, path))
    await user.open("/settings")
    await settle()
    assert user.find(marker="llm_api_key").elements.pop().value == "sk-abc"
    assert user.find(marker="llm_preset").elements.pop().value == "deepseek"
    user.find(marker="llm_save").click()
    await settle()
    assert real_load(path).api_key == "sk-abc"
    await user.open("/")
    await user.open("/settings")
    await settle()
    assert user.find(marker="llm_api_key").elements.pop().value == "sk-abc"


async def test_settings_update_section_and_banner(user: User, monkeypatch):
    """设置页：版本、检查更新；安装版下载好新版本后，其他页面顶部显示提示条，「稍后」可隐藏"""
    from simplequant.update.client import UPDATER, Status
    monkeypatch.setattr(UPDATER, "status", Status(state="latest"))
    checks, applied = [], []
    monkeypatch.setattr(UPDATER, "check_async", lambda: checks.append(1))
    await user.open("/settings")
    await user.should_see(marker="version")
    await user.should_see("当前已是最新版本")
    assert user.find(marker="link:set.issues").elements.pop().props["href"].endswith("/issues")
    user.find(marker="update_check").click()
    assert checks

    monkeypatch.setattr(UPDATER, "frozen", True)
    monkeypatch.setattr(UPDATER, "system", "windows")          # macOS / Linux 还要检查程序目录能否写入
    monkeypatch.setattr(UPDATER, "status", Status(state="ready", version="9.9.9", notes="- 修复"))
    monkeypatch.setattr(UPDATER, "apply", lambda: applied.append(1) or False)
    await user.open("/")
    await user.should_see("新版本 9.9.9 已下载完成")
    user.find(marker="update_restart").click()
    assert applied
    user.find(marker="update_later").click()
    await settle()
    await user.should_not_see(marker="update_restart")


# ---------------- 模拟盘 ----------------
@pytest.fixture
def paper_dir(tmp_path, monkeypatch):
    """模拟账户写到临时目录；不查询、不创建真实的 Windows 定时任务"""
    from simplequant.paper import account as account_mod, schedule
    monkeypatch.setattr(account_mod, "PAPER_ROOT", tmp_path / "paper")
    monkeypatch.setattr(schedule, "task_exists", lambda: False)
    monkeypatch.setattr(schedule, "create_task", lambda at="18:30": (True, "ok"))
    return tmp_path / "paper"


async def test_paper_new_account_uses_saved_strategy_cash(user: User, lib_dir, paper_dir):
    """新建模拟账户选一个记有资金的已保存策略时填上它的资金；手动改了的保留到再换策略；模板不动当前设置"""
    _save_prices()
    strategies.save_strategy("均线3万", {"kind": "template", "template": "sma_cross", "params": {}},
                             broker={"cash": 30_000.0, "commission": 0.0001, "min_commission": 0.0, "stamp_duty": 0.0})
    await user.open("/paper")
    user.find(marker="pp_strategy").elements.pop().set_value("saved:均线3万")
    await settle()
    b = state.STATE["pp_single_broker"]
    assert b["cash"] == 30_000
    b["cash"] = 40_000                                    # 手动改过：选标的会重画表单，但不覆盖
    user.find(marker="pp_assets").elements.pop().set_value(list(library.list_datasets()[0:1] and [library.list_datasets()[0].id]))
    await settle()
    assert state.STATE["pp_single_broker"]["cash"] == 40_000
    user.find(marker="pp_strategy").elements.pop().set_value("tpl:rsi_reversion")
    await settle()
    assert state.STATE["pp_single_broker"]["cash"] == 40_000
    user.find(marker="pp_strategy").elements.pop().set_value("saved:均线3万")
    await settle()
    assert state.STATE["pp_single_broker"]["cash"] == 30_000


async def test_paper_single_account_flow(user: User, lib_dir, paper_dir, monkeypatch):
    """从过去某天开始的单标的模拟账户：创建 → 运行 → 信号/持仓/资产曲线（行情用本地数据库代替下载）"""
    from simplequant.paper import runner, list_accounts
    meta = _save_prices(n=700)
    prices = library.load(meta.id)
    calendar = pd.bdate_range(prices.index[0], periods=len(prices) + 20)
    monkeypatch.setattr(runner, "load_calendar", lambda *a, **kw: calendar)
    monkeypatch.setattr(runner, "latest_expected_day", lambda c: prices.index[-1])
    if "load_calendar" in routes()["/paper"].__globals__:
        patch_page(monkeypatch, "/paper", "load_calendar", lambda *a, **kw: calendar)

    def fake_refresh(acc, today=None, **kw):
        (acc.dir / "prices").mkdir(parents=True, exist_ok=True)
        out = {}
        for a in acc.assets:
            df = library.load(meta.id)
            df.to_parquet(acc.dir / "prices" / f"{a['symbol']}.parquet")
            out[a["name"]] = df
        return out
    monkeypatch.setattr(runner, "refresh_single_data", fake_refresh)
    runs = []
    real_run_all = routes()["/paper"].__globals__["run_all"]

    def counting_run_all(*a, **kw):
        out = real_run_all(*a, **kw)
        runs.append(out)
        return out
    patch_page(monkeypatch, "/paper", "run_all", counting_run_all)

    await user.open("/paper")
    user.find(marker="pp_strategy").elements.pop().set_value("tpl:sma_cross")
    await settle()
    user.find(marker="pp_assets").elements.pop().set_value([meta.id])
    await settle()
    user.find(marker="pp_mode").elements.pop().set_value("past")
    user.find(marker="pp_past").elements.pop().set_value(str(meta.start if hasattr(meta, "start") else "2022-01-03"))
    user.find(marker="pp_name").elements.pop().set_value("均线模拟")
    user.find(marker="pp_create").click()
    assert await _wait(lambda: any("完成" in m for m in user.notify.messages), n=600)
    accs = list_accounts()
    assert len(accs) == 1 and not accs[0].fills().empty
    await user.should_see("总资产")
    await user.should_see("信号执行日")
    await settle()
    # 再运行一次（没有新数据）：账本不变、无不一致提示
    n = len(accs[0].fills())
    user.find(marker="pp_run_this").click()
    assert await _wait(lambda: len(runs) >= 2, n=600), (len(runs), user.notify.messages)
    assert not any(runs[-1].values())                    # 没有失败的账户
    assert len(list_accounts()[0].fills()) == n and not list_accounts()[0].state()["divergence"]
    # 更新做完后页面会重画一次：等它画完再点菜单
    assert await _wait(lambda: sum("完成" in m for m in user.notify.messages) >= 2), user.notify.messages
    await asyncio.sleep(0.5)
    # 暂停、删除（先确认）：都在「⋯」菜单里
    await settle()
    user.find(marker="pp_more").click()
    user.find(marker="pp_pause").click()
    await settle()
    assert list_accounts()[0].status == "paused"
    user.find(marker="pp_more").click()
    user.find(marker="pp_delete").click()
    await user.should_see(marker="pp_delete_yes")
    user.find(marker="pp_delete_yes").click()
    assert await _wait(lambda: not list_accounts())


async def test_paper_backtest_prefill_and_retry_initialization(user: User, lib_dir, paper_dir, monkeypatch):
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account, runner, list_accounts

    meta = _save_prices()
    prices = library.load(meta.id)
    calendar = pd.bdate_range(prices.index[0], periods=len(prices) + 20)
    monkeypatch.setattr(runner, "load_calendar", lambda: calendar)
    monkeypatch.setattr(runner, "latest_expected_day", lambda c: prices.index[-1])
    attempts = []

    def fetch(acc, **kwargs):
        attempts.append(acc.id)
        if len(attempts) == 1:
            raise OSError("initial download unavailable")
        return {acc.assets[0]["name"]: prices}

    monkeypatch.setattr(runner, "refresh_single_data", fetch)
    spec = {"kind": "template", "template": "sma_cross", "params": {"fast": 12, "slow": 36}}
    create_account("已有模拟账户", spec, BrokerConfig(), meta.start)
    state.STATE["bt_broker"] = {"cash": 180_000, "preset": "etf", "t1": True, "slippage": 5.0, "custom": {}}
    await _open_timing(user, {"name": "报告策略", **spec})
    user.find(marker="run").click()
    await user.should_see(marker="next_paper")
    report_spec = state.STATE["bt"]["spec"]
    user.find(marker="next_paper").click()
    await user.should_see(marker="pp_create")
    assert _expanded(user, "pp_new")
    assert user.find(marker="pp_assets").elements.pop().value == [meta.id]
    assert user.find(marker="pp_name").elements.pop().value == "报告策略"
    assert state.STATE["pp_single_broker"]["cash"] == 180_000
    assert not strategies.list_strategies()

    user.find(marker="pp_create").click()
    await user.should_see("首次行情下载失败", retries=200)
    failed = next(a for a in list_accounts() if a.name == "报告策略")
    assert failed.start_on_latest and failed.error()
    user.find(marker="pp_run_this").click()
    assert await _wait(lambda: any(a.id == failed.id and a.data_through for a in list_accounts()), n=600)
    accounts = list_accounts()
    account = next(a for a in accounts if a.id == failed.id)
    assert len(accounts) == 2 and attempts == [failed.id, failed.id]
    assert not account.start_on_latest and not account.error()
    assert account.start == prices.index[-1].date().isoformat() and account.broker["cash"] == 180_000
    assert account.spec == report_spec


async def test_home_paper_warnings(user: User, paper_dir, monkeypatch):
    """首页模拟账户卡片：没有定时任务、上次运行失败、多日未更新时提示；模拟盘页显示失败原因"""
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account
    spec = {"kind": "template", "template": "buy_hold", "params": {}}
    asset = [{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}]
    old = create_account("旧账户", spec, BrokerConfig(), "2026-01-05", assets=asset)
    old.data_through = "2026-01-05"
    old.save()
    bad = create_account("出错账户", spec, BrokerConfig(), "2026-01-05", assets=asset)
    bad.data_through = "2026-01-05"
    bad.save()
    bad.save_error("ValueError: 数据源断开")
    cal = pd.bdate_range("2026-01-01", "2026-01-31")
    from simplequant.paper import health, schedule
    monkeypatch.setattr(health, "latest_expected_day", lambda c, now=None: pd.Timestamp("2026-01-20"))
    patch_page(monkeypatch, "/", "load_calendar", lambda refresh_if_stale=True: cal)
    await user.open("/")
    await user.should_see(marker="paper_warn:no_task")
    await user.should_see("「旧账户」已有 11 个交易日未更新")
    await user.should_see("「出错账户」上次运行失败")
    await user.should_see("数据源断开")
    # 有定时任务、没有异常时不提示
    monkeypatch.setattr(schedule, "task_exists", lambda: True)
    bad.clear_error()
    old.data_through = bad.data_through = "2026-01-20"
    old.save()
    bad.save()
    await user.open("/")
    await user.should_see(marker="paper_warn")
    await asyncio.sleep(0.3)
    await user.should_not_see(marker="paper_warn:no_task")
    await user.should_not_see(marker="paper_warn:stale")
    # 模拟盘页：失败原因
    bad.save_error("ValueError: 数据源断开")
    state.STATE.setdefault("pp", {"kind": "single", "strategy": None, "assets": [], "sel": None, "mode": "now",
                                  "past": "2026-01-05", "name": "", "account": bad.id, "task_time": "19:00"})
    patch_page(monkeypatch, "/paper", "load_calendar", lambda refresh_if_stale=True: cal)
    await user.open("/paper")
    await user.should_see(marker="pp_failed")


async def test_home_accounts_table(user: User, paper_dir, monkeypatch):
    """首页模拟账户：一个账户时显示资产大数字；两个及以上时右上角显示待执行交易合计，
    中间列出账户一览（有信号的排前面），点一行跳到模拟盘页并选中该账户"""
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account, health
    spec = {"kind": "template", "template": "buy_hold", "params": {}}
    asset = [{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}]
    cal = pd.bdate_range("2026-01-01", "2026-01-31")
    monkeypatch.setattr(health, "latest_expected_day", lambda c, now=None: pd.Timestamp("2026-01-20"))
    patch_page(monkeypatch, "/", "load_calendar", lambda refresh_if_stale=True: cal)
    patch_page(monkeypatch, "/paper", "load_calendar", lambda refresh_if_stale=True: cal)

    def make(name, signals):
        acc = create_account(name, spec, BrokerConfig(), "2026-01-05", assets=asset)
        acc.data_through = "2026-01-20"
        acc.save()
        acc.save_state({"as_of": "2026-01-20", "execute_on": "2026-01-21", "value": 105_000.0, "positions": [],
                        "cash": 105_000.0, "metrics": {}, "divergence": None, "started": True,
                        "signals": [{"symbol": "510300", "name": "510300", "side": "buy", "size": 100 * (i + 1),
                                     "ref_price": 4.0, "est_value": 400.0 * (i + 1), "reason": ""}
                                    for i in range(signals)]})
        return acc

    quiet = make("没有信号", 0)
    await user.open("/")
    await user.should_see(marker="home_paper")
    await user.should_see("模拟账户 · 没有信号")
    await user.should_not_see(marker="acct_table")          # 只有一个账户：不列一览表

    busy = make("有两笔", 2)
    await user.open("/")
    await user.should_see("今天的模拟盘")
    assert user.find(marker="home_paper_trades").elements.pop().text == "2"
    await user.should_see("2 个模拟账户 · 01-21 开盘执行")
    await user.should_see(marker="acct_table")
    table = user.find(marker="acct_table").elements.pop()
    order = [m for row in table.default_slot.children for m in row._markers if m.startswith("acct:")]
    assert order == [f"acct:{busy.id}", f"acct:{quiet.id}"]
    await user.should_see("2 笔 · 01-21 开盘")
    user.find(marker=f"acct:{quiet.id}").click()
    await user.should_see(marker="pp_detail_name")
    assert user.find(marker="pp_detail_name").elements.pop().text == "没有信号"
    assert state.STATE["pp"]["account"] == quiet.id


async def test_paper_schedule_status(user: User, paper_dir, monkeypatch):
    from simplequant.paper import schedule

    scheduled = False

    def create(at):
        nonlocal scheduled
        assert at == "19:00"
        scheduled = True
        return True, ""

    def delete():
        nonlocal scheduled
        scheduled = False
        return True, ""

    monkeypatch.setattr(schedule, "task_exists", lambda: scheduled)
    monkeypatch.setattr(schedule, "create_task", create)
    monkeypatch.setattr(schedule, "delete_task", delete)
    await user.open("/paper")
    await user.should_see("尚未设置自动运行")
    await user.should_not_see(marker="pp_task_create")
    user.find(marker="pp_schedule").elements.pop().open()
    await user.should_see(marker="pp_task_create")
    user.find(marker="pp_task_create").click()
    await user.should_see("已设置每日自动运行")
    await user.should_see(marker="pp_task_delete")
    user.find(marker="pp_task_delete").click()
    await user.should_see("尚未设置自动运行")
    await user.should_not_see(marker="pp_task_delete")


async def test_paper_accounts_overview(user: User, paper_dir, monkeypatch):
    """模拟盘页：顶部列出全部账户，默认显示最需要处理的那个；点一行换成该账户的详情并高亮该行；
    暂停、删除收在「⋯」菜单里，暂停后「更新并运行」变灰、显示暂停说明，删除后改选剩下的账户"""
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account, health, list_accounts
    spec = {"kind": "template", "template": "buy_hold", "params": {}}
    asset = [{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}]
    cal = pd.bdate_range("2026-01-01", "2026-01-31")
    monkeypatch.setattr(health, "latest_expected_day", lambda c, now=None: pd.Timestamp("2026-01-20"))
    patch_page(monkeypatch, "/paper", "load_calendar", lambda refresh_if_stale=True: cal)
    patch_page(monkeypatch, "/paper", "latest_expected_day", lambda c, now=None: pd.Timestamp("2026-01-20"))

    def make(name, signals):
        acc = create_account(name, spec, BrokerConfig(), "2026-01-05", assets=asset)
        acc.data_through = "2026-01-20"
        acc.save()
        acc.save_state({"as_of": "2026-01-20", "execute_on": "2026-01-21", "value": 105_000.0, "positions": [],
                        "cash": 105_000.0, "metrics": {}, "divergence": None, "started": True,
                        "signals": [{"symbol": "510300", "name": "510300", "side": "buy", "size": 100,
                                     "ref_price": 4.0, "est_value": 400.0, "reason": ""}] * signals})
        return acc

    quiet, busy = make("没有信号", 0), make("有一笔", 1)

    def detail_name():
        return user.find(marker="pp_detail_name").elements.pop().text

    def selected_rows():
        table = user.find(marker="acct_table").elements.pop()
        return [m for row in table.default_slot.children if "sq-acct-sel" in row.classes
                for m in row._markers if m.startswith("acct:")]

    await user.open("/paper")
    await user.should_see(marker="pp_run_all")
    assert detail_name() == "有一笔"                      # 有待执行交易的排在第一行，默认显示它
    assert selected_rows() == [f"acct:{busy.id}"]

    user.find(marker=f"acct:{quiet.id}").click()
    await settle()
    assert state.STATE["pp"]["account"] == quiet.id and detail_name() == "没有信号"
    assert selected_rows() == [f"acct:{quiet.id}"]
    await user.should_not_see(marker="pp_paused_note")

    user.find(marker="pp_more").click()
    user.find(marker="pp_pause").click()
    await settle()
    assert next(a for a in list_accounts() if a.id == quiet.id).status == "paused"
    await user.should_see(marker="pp_paused_note")
    assert not user.find(marker="pp_run_this").elements.pop().enabled
    assert selected_rows() == [f"acct:{quiet.id}"]        # 暂停的账户排到最后，仍是选中的那个
    await user.should_see("已暂停")

    user.find(marker="pp_more").click()
    user.find(marker="pp_pause").click()                  # 再点一次是「恢复」
    await settle()
    assert next(a for a in list_accounts() if a.id == quiet.id).status == "active"
    assert user.find(marker="pp_run_this").elements.pop().enabled

    user.find(marker="pp_more").click()
    user.find(marker="pp_delete").click()
    await user.should_see(marker="pp_delete_yes")
    user.find(marker="pp_delete_yes").click()
    assert await _wait(lambda: [a.id for a in list_accounts()] == [busy.id])
    await settle()
    assert detail_name() == "有一笔" and state.STATE["pp"]["account"] == busy.id


async def test_paper_single_cash_dividend_account(user: User, lib_dir, paper_dir, monkeypatch):
    """单标的模拟账户选「现金分红」：账户记住设置，页面显示累计分红和没能改用现金分红的标的"""
    import json
    from simplequant.data import cash_dividend as cd
    from simplequant.paper import runner, list_accounts
    meta = _save_prices(n=700)
    prices = library.load(meta.id)
    calendar = pd.bdate_range(prices.index[0], periods=len(prices) + 20)
    monkeypatch.setattr(runner, "load_calendar", lambda *a, **kw: calendar)
    monkeypatch.setattr(runner, "latest_expected_day", lambda c: prices.index[-1])
    if "load_calendar" in routes()["/paper"].__globals__:
        patch_page(monkeypatch, "/paper", "load_calendar", lambda *a, **kw: calendar)

    def fake_refresh(acc, today=None, **kw):
        (acc.dir / "prices").mkdir(parents=True, exist_ok=True)
        df = library.load(meta.id)
        ev = pd.DataFrame({"ex_date": [df.index[650]], "cash": [0.3], "bonus": [0.0], "reserve": [0.0]})
        df = cd.build(df, df, ev, taxed=False)
        out = {}
        for a in acc.assets:
            df.to_parquet(acc.dir / "prices" / f"{a['symbol']}.parquet")
            out[a["name"]] = df
        (acc.dir / "prices" / "dividend_notes.json").write_text(
            json.dumps({"skipped": {"某指数": "index"}, "patched": {}}), encoding="utf-8")
        return out
    monkeypatch.setattr(runner, "refresh_single_data", fake_refresh)

    await user.open("/paper")
    user.find(marker="pp_strategy").elements.pop().set_value("tpl:buy_hold")
    await settle()
    user.find(marker="pp_assets").elements.pop().set_value([meta.id])
    await settle()
    user.find(marker="pp_single_dividend").elements.pop().set_value("cash")
    user.find(marker="pp_mode").elements.pop().set_value("past")
    user.find(marker="pp_past").elements.pop().set_value(str(library.load(meta.id).index[600].date()))
    user.find(marker="pp_name").elements.pop().set_value("现金分红模拟")
    user.find(marker="pp_create").click()
    assert await _wait(lambda: any("完成" in m for m in user.notify.messages), n=600)
    acc = list_accounts()[0]
    assert acc.broker["dividend"] == "cash" and acc.state()["metrics"]["dividend_cash"] > 0
    await user.should_see(marker="pp_dividends")
    await user.should_see("指数不分红")


@needs_stocks
async def test_paper_selection_account_flow(user: User, paper_dir):
    from simplequant.paper import list_accounts
    spec = {"kind": "selection", "universe": "hs300", "factors": [{"key": "ep", "weight": 1, "direction": 1}],
            "top_n": 10, "rebalance": "monthly", "filters": {"exclude_st": True, "min_list_days": 250},
            "position_pct": 95}
    strategies.save_strategy("__test_sel__", spec)
    state.STATE["pp"] = {"kind": "selection", "strategy": None, "assets": [], "sel": "__test_sel__", "mode": "past",
                         "past": "2025-06-03", "name": "sel", "account": None, "task_time": "19:00"}
    await user.open("/paper")
    user.find(marker="pp_create").click()
    # 等运行结束的提示再读账本（运行中去读，可能读到写了一半的文件）
    assert await _wait(lambda: any("完成" in m for m in user.notify.messages), n=2400)
    acc = list_accounts()[0]
    fills = acc.fills()
    assert (fills.loc[fills["side"] == "buy", "size"] % 100 == 0).all()
    assert acc.state()["positions"]


# ---------------- 资产配置 ----------------
async def test_allocation_flow(user: User, lib_dir):
    from simplequant import allocation as A
    _save_prices("511010", n=600, name="国债ETF")
    _save_prices("510300", n=600, name="沪深300ETF")
    cfg = A.load_config()
    cfg["enabled"] = ["cash", "hold_511010", "hold_510300"]
    A.save_config(cfg)

    await user.open("/allocation")
    await user.should_see("风险约束")
    await user.should_see(marker="al_profile")
    # 切换风险档位会自动联动默认回撤上限并保存
    user.find(marker="al_level").elements.pop().set_value(4)
    await settle()
    cfg = A.load_config()
    assert cfg["level"] == 4 and cfg["max_dd"] == A.DEFAULT_MAX_DD[4]
    user.find(marker="al_max_dd").elements.pop().set_value(18)
    await settle()
    assert A.load_config()["max_dd"] == 0.18

    await user.should_not_see(marker="al_download")            # 选用的候选数据都在本地
    user.find(marker="al_run").click()
    AL = state.STATE["al"]
    assert await _wait(lambda: AL.get("result"))
    r = AL["result"]
    assert set(r["R"].columns) == {"cash", "hold_511010", "hold_510300"} and not r["errors"]
    assert r["level"] == 4 and r["max_dd"] == 0.18
    assert np.isclose(sum(r["weights"].values()), 1)
    await user.should_see("规则试算结果")
    await user.should_see("可信度检查")
    await user.should_see("权重与贡献")

    # 手动调整权重后重新回测，再恢复参考配置
    user.find(marker="al_w:hold_510300").elements.pop().set_value(100)
    user.find(marker="al_w:hold_511010").elements.pop().set_value(0)
    user.find(marker="al_w:cash").elements.pop().set_value(0)
    user.find(marker="al_rerun").click()
    assert await _wait(lambda: AL["result"]["manual"])
    assert AL["result"]["weights"]["hold_510300"] == 1.0
    await user.should_see("手动调整后的权重")
    user.find(marker="al_reset").click()
    assert await _wait(lambda: not AL["result"]["manual"])


async def test_allocation_to_portfolio_paper_account(user: User, lib_dir, paper_dir, monkeypatch):
    """资产配置页按当前权重开设组合模拟账户 → 模拟盘页显示各成分、再平衡（行情用本地数据库代替下载）"""
    import simplequant.paper as P
    from simplequant import allocation as A
    from simplequant.paper import portfolio as PF, runner, calendar as C, list_accounts
    _save_prices("511010", n=600, name="国债ETF")
    _save_prices("510300", n=600, name="沪深300ETF")
    cfg = A.load_config()
    cfg["enabled"] = ["cash", "hold_511010", "hold_510300"]
    A.save_config(cfg)
    idx = library.load("x_510300").index
    cal = idx.append(pd.bdate_range(idx[-1] + pd.Timedelta(days=1), periods=60))

    def fake_refresh(acc, store=None, done=None, calendar=None, selection=True, **kw):
        (acc.dir / "prices").mkdir(parents=True, exist_ok=True)
        for s in acc.spec["sleeves"]:
            if s.get("symbol"):
                library.load(f"x_{s['symbol']}").to_parquet(acc.dir / "prices" / f"{s['symbol']}.parquet")
    monkeypatch.setattr(PF, "refresh_data", fake_refresh)
    monkeypatch.setattr(P, "load_calendar", lambda *a, **kw: cal)
    monkeypatch.setattr(runner, "load_calendar", lambda: cal)
    monkeypatch.setattr(C, "latest_expected_day", lambda c, now=None: idx[-1])

    await user.open("/allocation")
    user.find(marker="al_run").click()
    assert await _wait(lambda: state.STATE["al"].get("result"))
    await settle()
    user.find(marker="al_paper").elements.pop().set_value(True)
    await settle()
    user.find(marker="al_pf_mode").elements.pop().set_value("past")
    user.find(marker="al_pf_past").elements.pop().set_value(str(idx[300].date()))
    user.find(marker="al_pf_name").elements.pop().set_value("稳健组合")
    user.find(marker="al_pf_create").click()
    assert await _wait(lambda: any("已创建组合模拟账户" in m for m in user.notify.messages), n=600), \
        user.notify.messages
    acc = list_accounts()[0]
    st = acc.state()
    assert acc.kind == "portfolio" and acc.start == str(idx[300].date()) and st["as_of"] == str(idx[-1].date())
    assert not acc.rebalances().empty and {r["id"] for r in st["sleeves"]} <= {"cash", "hold_511010", "hold_510300"}
    weights = state.STATE["al"]["result"]["weights"]
    assert acc.spec["weights"] == pytest.approx({k: v / sum(weights.values()) for k, v in weights.items() if v > 0})

    await user.open("/paper")
    await user.should_see("资产配置组合")
    await user.should_see("再平衡方式：每季度")
    await user.should_see("待执行信号")
    await user.should_see(f"{st['execute_on']} 开盘待执行交易")
    await user.should_see(f"数据截至 {st['as_of']} 收盘")
    await user.should_not_see(marker="pf_sleeves")
    user.find(kind=ui.tabs).elements.pop().set_value("pos")
    await user.should_see(marker="pf_sleeves")
    await user.should_not_see(marker="pp_task_create")
    user.find(marker="pp_schedule").elements.pop().open()
    await user.should_see(marker="pp_task_create")
    # 新建账户选「资产配置组合」时引导到资产配置页
    await user.should_not_see(marker="pp_kind")
    user.find(marker="pp_new").elements.pop().open()
    await user.should_see(marker="pp_kind")
    user.find(marker="pp_kind").elements.pop().set_value("portfolio")
    await user.should_see(marker="pp_go_allocation")


async def test_allocation_add_candidate_and_missing_data(user: User, lib_dir):
    from simplequant import allocation as A
    _save_prices("510300", n=300)
    await user.open("/allocation")
    await user.should_see("下载缺少的行情")                      # 默认候选中有本地没有的 ETF
    user.find(marker="al_add").elements.pop().set_value(True)
    await settle()
    user.find(marker="al_add_kind").elements.pop().set_value("timing")
    await settle()
    user.find(marker="al_add_btn").click()
    await user.should_see("请选择标的与策略")
    user.find(marker="al_add_symbol").elements.pop().set_value("510300")
    user.find(marker="al_add_strategy").elements.pop().set_value("tpl:sma_cross")
    user.find(marker="al_add_btn").click()
    await settle()
    custom = A.load_config()["custom"]
    assert len(custom) == 1 and custom[0]["kind"] == "timing" and custom[0]["symbol"] == "510300"
    assert custom[0]["id"] in A.load_config()["enabled"]


async def test_backtest_picks_dataset_that_replaced_remembered_one(user: User, lib_dir):
    """工作台记住的数据被重新下载替换后，自动改选新数据（照加法复权提示重新下载后，不再用旧数据回测）"""
    old = library.save(make_prices(n=60), library.DatasetMeta(id="x_old", name="510300 沪深300ETF", symbol="510300",
                                                              source="akshare", freq="1d", adjust="hfq"))
    new = library.save(make_prices(n=80), library.DatasetMeta(id="x_new", name="510300 沪深300ETF", symbol="510300",
                                                              source="akshare", freq="1d", adjust="hfq"))
    state.STATE["bt_ids"] = [old.id]
    library.replace(old.id, new.id)
    await user.open("/timing")
    await user.should_see(marker="run")
    assert user.find(marker="bt_ids").elements.pop().value == [new.id]
    assert state.STATE["bt_ids"] == [new.id]


def _shown(user: User, marker: str) -> bool:
    try:
        return bool(user.find(marker=marker).elements)
    except AssertionError:
        return False


async def test_new_ui_factor_lab_no_data(user: User, monkeypatch):
    """因子实验室：股票池没有数据时三个标签都提示下载，按钮到数据中心的「选股数据」并选好股票池；
    侧栏「因子实验室」高亮，标签记住"""
    from gui.common import t
    bar_globals = routes()["/factors"].__globals__["universe_bar"].__globals__    # 页面实际用的那个模块
    monkeypatch.setitem(bar_globals, "universe_ready", lambda u: False)
    state.STATE["lab_tab"] = "cf"
    await user.open("/factors")
    await user.should_see(marker="lab_tabs")
    assert user.find(marker="lab_tabs").elements.pop().value == "cf"
    assert "on" in user.find(marker="nav:/factors").elements.pop().classes
    assert user.find(marker="page_eyebrow").elements.pop().text == "FACTOR LAB"     # 栏目名与标题相同
    await user.should_see(t("sp.no_data"))
    assert len(user.find(marker="lab_go_download").elements) == 3
    user.find(marker="lab_go_download").click()               # 三个标签各一个按钮，都去同一处

    def tab_value():
        try:
            return user.find(marker="data_tabs").elements.pop().value
        except AssertionError:          # 页面正在切换
            return None
    assert await _wait(lambda: tab_value() == "stocks")       # 跳转是后台任务：等新页面画出来
    assert state.STATE["data_uni"] == "hs300"
    assert user.find(marker="data_uni").elements.pop().value == "hs300"


async def test_new_ui_data_center(user: User, monkeypatch):
    """新版数据中心：行情 / 选股数据 / 可转债 / 利率四个标签，标签记住；选股数据可换股票池（不改选股页的股票池）；
    新版选股页没有数据标签，没有数据时给出去数据中心的按钮"""
    from gui import routes as R
    from gui.common import t
    from gui.pages.selection import sp_state
    import sys
    data_globals = routes()["/data"].__globals__
    monkeypatch.setitem(sys.modules["gui.sel_panel"].__dict__, "universe_ready", lambda u: False)   # 当作都没有数据
    bar_globals = routes()["/selection"].__globals__["universe_bar"].__globals__
    monkeypatch.setitem(bar_globals, "universe_ready", lambda u: False)
    await user.open("/data")
    panels = lambda: user.find(marker="data_tabs").elements.pop()
    assert panels().value == "market"
    await user.should_see(t("data.tab_download"))
    await user.should_see(marker="data_lib")                 # 行情：本地数据库、在线下载、导入 CSV 三个区块，不再套标签
    await user.should_see(marker="data_csv")
    await user.should_see(t("data.lib_count", n=len(data_globals["library"].list_datasets())))
    for tab in ("stocks", "cb", "rates"):
        await user.should_see(t(f"data.tab_{tab}"))
    panels().set_value("rates")
    await settle()
    await user.should_see(marker="rates_update")             # 利率标签（按需渲染）
    panels().set_value("stocks")
    await settle()
    await user.should_see(marker="sp_download")               # 选股数据标签
    assert user.find(marker="data_uni").elements.pop().value == "hs300"
    user.find(marker="data_uni").elements.pop().set_value("zz500")
    await settle()
    assert state.STATE["data_uni"] == "zz500" and sp_state()["universe"] == "hs300"
    panels().set_value("cb")
    await settle()
    await user.should_see(marker="cb_download")               # 可转债标签
    assert state.STATE["data_tab"] == "cb"
    await user.open("/data")
    assert panels().value == "cb"                            # 记住标签

    # routes.download：可转债股票池去「可转债」标签，其他去「选股数据」标签
    sp_state()["universe"] = "cb"
    assert R.download() == "/data" and state.STATE["data_tab"] == "cb"
    assert R.download("sz50") == "/data" and state.STATE["data_tab"] == "stocks" and state.STATE["data_uni"] == "sz50"
    sp_state()["universe"] = "hs300"

    # 新版选股页：没有数据标签；没有数据时「前往下载」去数据中心
    state.STATE["sp_tab"] = "data"
    await user.open("/selection")
    await user.should_see(marker="sp_tabs")
    assert user.find(marker="sp_tabs").elements.pop().value == "bt"
    await user.should_not_see(marker="sp_download")
    await user.should_see(marker="sp_go_download")


@needs_stocks
async def test_new_ui_factor_lab_mining_same_page(user: User, monkeypatch, tmp_path):
    """因子实验室的 AI 因子挖掘：留在同一个页面上，进度、日志与结束后的结果都在本页出现（不用重新打开）"""
    import datetime as dt
    import json
    from dataclasses import asdict
    import simplequant.llm as llm
    from gui.pages.selection import sp_state
    from simplequant.stocks import custom_factors, mining as MN

    class Fake:
        def chat(self, system, messages, schema=None):
            time.sleep(0.5)
            return json.dumps({"factors": [{"name": "短期波动", "idea": "低波动", "code": MINE_VOL, "desc": ""}],
                               "notes": "先试低波动"}, ensure_ascii=False)
    monkeypatch.setattr(llm, "load_config", lambda: llm.LLMConfig.from_preset("deepseek", api_key="x"))
    monkeypatch.setattr(llm, "get_provider", lambda cfg: Fake())
    monkeypatch.setattr(custom_factors, "FACTOR_DIR", tmp_path / "factors")
    SP = sp_state()
    SP["ranges"]["hs300"] = (dt.date(2022, 1, 4), dt.date(2100, 1, 1))
    SP["mine"] = {"cfg": {**asdict(MN.MineConfig()), "rounds": 1, "per_round": 1, "min_t": 0.0, "max_corr": 0.99},
                  "miner": None, "saved": {}, "running": False}
    state.STATE["lab_tab"] = "mine"
    await user.open("/factors")
    assert await _wait(lambda: _has(user, "mine_start"), n=2400)
    user.find(marker="mine_start").click()
    assert await _wait(lambda: SP["mine"].get("miner") is not None, n=1200)
    assert await _wait(lambda: _has(user, "mine_export"), n=40), "结果没有在本页出现"
    await user.should_see("入选因子")
    monkeypatch.undo()
    custom_factors.load_all()


@needs_stocks
async def test_new_ui_factor_lab(user: User):
    """因子实验室：与选股页共用股票池、区间和面板（不重复载入）、研究结果；保存自定义因子后因子研究的下拉框跟着变，
    删除后选股回测的因子列表去掉它"""
    import datetime as dt
    from gui.pages.selection import sp_state
    from simplequant.stocks import FACTORS, custom_factors
    SP = sp_state()
    SP["ranges"]["hs300"] = (dt.date(2022, 1, 4), dt.date(2100, 1, 1))
    state.STATE["lab_tab"] = "res"
    await user.open("/factors")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=2400), "面板没有载入"
    await settle()
    key = state.STATE["sp_panel_key"]
    assert key[0] == "hs300" and user.find(marker="sp_start").elements.pop().value == "2022-01-04"
    user.find(marker="sp_res_factor").elements.pop().set_value("ret20")
    user.find(marker="sp_analyze").click()
    assert await _wait(lambda: SP.get("report"), n=1200)
    await user.should_see("IC 均值")

    # 选股页用同一个面板（取缓存）；回到实验室，研究结果还在
    state.STATE.pop("sp_panel_key")
    await user.open("/selection")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=400), "选股页没有用缓存的面板"
    assert state.STATE["sp_panel_key"] == key
    await user.open("/factors")
    assert await _wait(lambda: _has(user, "sp_analyze"), n=400)
    await user.should_see("IC 均值")

    # 实验室保存自定义因子 → 因子研究的下拉框有它；放进选股回测的因子后在实验室删除 → 选股的因子列表去掉它
    state.STATE["lab_tab"] = "cf"
    state.STATE.pop("sp_panel_key")
    await user.open("/factors")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=400)
    await settle()
    user.find(marker="cf_name").type("实验室因子")
    user.find(marker="cf_save").click()
    (fkey, _), = custom_factors.list_factors().items()
    assert fkey in FACTORS
    await settle()
    assert fkey in user.find(marker="sp_res_factor").elements.pop().options
    SP["factors"] = [{"key": fkey, "weight": 1.0, "direction": 1}]
    user.find(marker=f"cf_del:{fkey}").click()
    await settle()
    user.find(marker="confirm-delete").click()
    assert await _wait(lambda: not custom_factors.list_factors())
    await settle()
    assert [f["key"] for f in SP["factors"]] == ["ep", "ret20"]          # 都没了，回到默认因子
    assert fkey not in user.find(marker="sp_res_factor").elements.pop().options


@needs_stocks
async def test_new_ui_selection_workbench(user: User):
    """选股页：只有「选股回测 / 验证」两个标签；顶部进度随回测更新，点「验证」到验证标签；
    可信度、调仓日检验、滚动优化三项及状态；从首页进度的「验证」进来时打开验证里的滚动优化"""
    from gui.common import t

    def tab():
        return user.find(marker="sp_tabs").elements.pop().value

    def cell(k):            # 进度的一格：是否打勾、状态
        el = user.find(marker=f"prog:{k}").elements.pop()
        return {"done": "ok" in el.classes, "current": "current" in el.classes, "v": el.default_slot.children[1].text}

    def status(k):          # 左列某一项的状态小字
        return user.find(marker=f"vf:{k}").elements.pop().default_slot.children[1].text
    SP = await _open_selection(user)
    assert tab() == "bt"
    await user.should_not_see(marker="sp_res_factor")
    assert not cell("backtest")["done"]
    assert cell("setup")["current"]

    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    await settle()
    assert cell("backtest")["done"] and cell("backtest")["v"].endswith("%")     # 回测一步完成，显示收益
    assert cell("backtest")["current"]
    user.find(marker="prog:verify").click()
    await settle()
    assert tab() == "verify"
    assert cell("verify")["current"]
    assert status("credibility").startswith("✓")
    assert status("phase") == t("vf.st_not_run") and status("walkforward") == t("vf.st_not_run")
    await user.should_see(marker="credibility")
    user.find(marker="vf:phase").click()
    await settle()
    await user.should_see(marker="phase_run")
    user.find(marker="vf:walkforward").click()
    await settle()
    await user.should_see(marker="spwf_run")
    assert state.STATE["sp_vf"] == "walkforward"

    user.find(marker="prog:setup").click()
    await settle()
    assert tab() == "bt" and cell("setup")["current"] and not cell("verify")["current"]

    # 改了设置：回测结果不再算数，可信度一项要求先回测
    SP["top_n"] = SP["top_n"] + 5
    state.STATE["sp_tab"], state.STATE["sp_vf"] = "verify", "walkforward"     # 首页进度「验证」一步就是这样打开的
    await user.open("/selection")
    assert await _wait(lambda: _has(user, "spwf_run"), n=2400)
    assert tab() == "verify" and state.STATE["sp_vf"] == "walkforward"
    user.find(marker="vf:credibility").click()
    await settle()
    assert status("credibility") == t("vf.st_need_run")
    await user.should_see(marker="spv_go_backtest")
    user.find(marker="spv_go_backtest").click()
    await settle()
    assert tab() == "bt"


@needs_stocks
async def test_new_ui_selection_run_diff(user: User):
    """新版选股页报告顶部「与上次相比」：第一次没有；改持有数再跑，写出选股设置的变化和指标"""
    from ui.shared import run_diff
    runs = lambda: state.STATE["runs"]["sel"]
    SP = await _open_selection(user)

    async def run_once():
        before = SP.get("result")
        assert await _wait(lambda: _has(user, "sp_run"), n=2400)        # 换页后面板可能还在载入
        user.find(marker="sp_run").click()
        assert await _wait(lambda: SP.get("result") is not None and SP["result"] is not before, n=1200)
        await settle()

    await run_once()
    await user.should_not_see(marker="run_diff")             # 只运行过一次
    user.find(marker="sp_top_n").elements.pop().set_value(SP["top_n"] + 5)
    await settle()
    await run_once()
    await user.should_see(marker="run_diff")
    lines = run_diff(runs()[1], runs()[0], "zh")
    assert any("持有前" in x and "→" in x for x in lines), lines
    for line in lines:
        await user.should_see(line)



@needs_stocks
async def test_new_ui_selection_lab_jumps(user: User):
    """选股设置里的因子「去实验室检验」：打开因子研究并选好它；实验室「用这个因子回测」：加进因子列表（方向按 IC 正负，
    已有的不重复加），回到选股页的选股回测"""
    SP = await _open_selection(user, "bt")
    assert [f["key"] for f in SP["factors"]] == ["ep", "ret20"]
    user.find(marker="sp_to_lab:ret20").click()
    assert await _wait(lambda: _has(user, "sp_analyze"), n=2400)
    assert user.find(marker="lab_tabs").elements.pop().value == "res"
    assert user.find(marker="sp_res_factor").elements.pop().value == "ret20"

    user.find(marker="sp_res_factor").elements.pop().set_value("vol60")
    user.find(marker="sp_analyze").click()
    assert await _wait(lambda: SP.get("report") and SP["report"][0] == "vol60", n=1200)
    want = 1 if SP["report"][2].summary.mean > 0 else -1
    user.find(marker="lab_use_factor").click()
    assert await _wait(lambda: _has(user, "sp_run"), n=2400)
    assert user.find(marker="sp_tabs").elements.pop().value == "bt"
    assert SP["factors"][-1] == {"key": "vol60", "weight": 1.0, "direction": want}
    assert "sp_notify" not in state.STATE                     # 提示已在选股页显示

    user.find(marker="sp_to_lab:ep").click()                  # 再加一次已有的因子：不重复
    assert await _wait(lambda: _has(user, "lab_use_factor"), n=2400)
    user.find(marker="lab_use_factor").click()
    assert await _wait(lambda: _has(user, "sp_run"), n=2400)
    assert [f["key"] for f in SP["factors"]] == ["ep", "ret20", "vol60"]


class _FakeStockStore:
    """缺数据提示条用的假 StockStore：记下调用；gate 设了时下载要等它放行（模拟下载进行中）"""

    def __init__(self, fail: bool = False):
        import threading
        self.calls, self.fail, self.gate = [], fail, threading.Event()
        self.gate.set()

    def load_universe(self, name):
        return pd.DataFrame({"code": ["600000.SH", "000001.SZ"], "date": ["2020-01-01"] * 2})

    def risk_requests(self, codes, year):
        return 90_000

    def update_industry(self):
        self.calls.append(("industry",))

    def _run(self, part, codes, year, progress):
        self.gate.wait(10)
        if self.fail:
            raise RuntimeError("网络中断")
        for i in range(1, len(codes) + 1):
            progress(i, len(codes))
        self.calls.append((part, list(codes), year))
        return {"600000.SH": "暂无数据"} if part == "div" else {}

    def update_fundamentals(self, codes, year, progress=None):
        return self._run("fin", codes, year, progress)

    def update_dividends(self, codes, year, progress=None):
        return self._run("div", codes, year, progress)

    def update_risk(self, codes, year, progress=None):
        return self._run("risk", codes, year, progress)


async def test_missing_data_bar(user: User):
    """缺数据提示条：点「下载」在原地下载（只下这一类）并显示进度，成功后调用 on_done；同一时间只允许一项下载，
    另一项按钮变灰；出错的股票、失败原因显示在提示条里；排雷数据给出要几天的估计"""
    from nicegui import ui
    from gui.common import t
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()
    ok, bad, done = _FakeStockStore(), _FakeStockStore(fail=True), []

    @ui.page("/_md_test")
    def _page():
        md.stock_bar("fin", "hs300", 2018, "factor", on_done=lambda: done.append("fin"), store=ok)
        md.stock_bar("div", "hs300", 2018, "cash", on_done=lambda: done.append("div"), store=ok)
        md.stock_bar("risk", "hs300", 2018, "screen", on_done=lambda: done.append("risk"), store=bad)
    await user.open("/_md_test")
    await user.should_see("沪深300尚无财务数据，所选因子需要。")
    await user.should_see("约需 2 天")                             # 排雷数据：9 万次请求 ÷ 每天 4.5 万
    ok.gate.clear()                                               # 财务数据下载「进行中」
    user.find(marker="md:fin_go").click()
    assert await _wait(lambda: md.busy() == "stock:hs300:fin")
    await asyncio.sleep(0.5)                                      # 页面定时器发现另一项在进行
    assert not user.find(marker="md:div_go").elements.pop().enabled
    assert not user.find(marker="md:fin_go").elements.pop().enabled
    await user.should_see(t("md.busy"))
    ok.gate.set()
    assert await _wait(lambda: done == ["fin"])
    assert ok.calls == [("industry",), ("fin", ["000001.SZ", "600000.SH"], 2018)]     # 只下财务（含行业）
    await asyncio.sleep(0.5)
    assert user.find(marker="md:div_go").elements.pop().enabled

    user.find(marker="md:div_go").click()                         # 有出错的股票：仍算完成，列出出错的
    assert await _wait(lambda: done == ["fin", "div"])
    await user.should_see("600000.SH: 暂无数据")
    user.find(marker="md:risk_go").click()                        # 整个失败：显示原因，不调用 on_done
    assert await _wait(lambda: not md.busy() and md._JOBS["stock:hs300:risk"]["result"] is not None)
    await asyncio.sleep(0.5)
    await user.should_see("下载失败：RuntimeError: 网络中断")
    assert done == ["fin", "div"]
    md._JOBS.clear()


@needs_stocks
async def test_new_ui_selection_missing_risk(user: User, monkeypatch):
    """新版选股回测：用了排雷条件但面板没有排雷数据时，显示就地下载的提示条；
    下载只补排雷数据，起始年为数据首年的前一年，完成后重新载入面板"""
    import sys
    from simplequant.stocks import StockStore, universe as U
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()
    fake = _FakeStockStore()
    SP = await _open_selection(user, "bt")
    key = state.STATE["sp_panel_key"]
    panel = next(v for k, v in sys.modules["gui.sel_panel"]._PANELS.items() if k[:3] == key)
    monkeypatch.setattr(panel, "has_risk", False)               # 当作没有排雷数据（测试结束恢复）
    monkeypatch.setattr(md, "_store", lambda: fake)
    SP["riskf"]["max_debt_ratio"] = 70.0
    state.STATE.pop("sp_panel_key")
    await user.open("/selection")
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=400)
    await settle()
    await user.should_see(marker="md:risk")
    await user.should_not_see(marker="md:fin")
    state.STATE.pop("sp_panel_key")
    user.find(marker="md:risk_go").click()
    assert await _wait(lambda: fake.calls, n=200)
    lo = U.load_benchmark("hs300", StockStore()).index[0]
    assert fake.calls == [("risk", ["000001.SZ", "600000.SH"], lo.year - 1)]     # 只补排雷，从数据首年的前一年起
    assert await _wait(lambda: state.STATE.get("sp_panel_key") is not None, n=400), "下载完没有重新载入面板"
    md._JOBS.clear()


async def test_new_ui_timing_downloads_sample(user: User, lib_dir, monkeypatch):
    """择时工作台：本地没有行情时就地下载 510300 示例日线，下载完回到工作台可以回测"""
    from simplequant import data as data_mod
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()
    calls = []

    def fake_fetch(src, sym, start, end, **kw):
        calls.append((src, sym, start, kw.get("freq"), kw.get("adjust"), kw.get("asset")))
        return _save_prices()
    monkeypatch.setattr(data_mod, "fetch_to_library", fake_fetch)
    await user.open("/timing")
    await user.should_see(marker="md:market")
    await user.should_see(marker="bt_save_name")                   # 没有数据也能先写策略、保存
    user.find(marker="md:market_go").click()
    assert await _wait(lambda: _has(user, "run"), n=400)           # 下载完重新打开工作台
    assert calls == [("akshare", "510300", "2015-01-01", "1d", "hfq", "etf")]
    await user.should_not_see(marker="md:market")
    md._JOBS.clear()


async def test_home_sample_backtest(user: User, lib_dir, monkeypatch):
    """首页没有数据：只有一个主按钮，点了原地下载 510300 示例日线，下完套双均线模板、自动回测并显示报告"""
    from simplequant import data as data_mod
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()
    calls = []

    def fake_fetch(src, sym, start, end, **kw):
        calls.append((src, sym))
        return _save_prices()
    monkeypatch.setattr(data_mod, "fetch_to_library", fake_fetch)
    await user.open("/")
    await user.should_see(marker="home_sample_other")
    user.find(marker="home_sample").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("result") is not None, n=600), "下载完没有自动回测"
    assert calls == [("akshare", "510300")]
    assert state.STATE["bt_ids"] == ["x_510300"]
    assert state.strategy()["tpl_key"] == "sma_cross"
    await user.should_see(marker="bt_sample_next")
    await user.should_see(marker="sample_change_asset")
    await user.should_see(marker="sample_ai_explain")
    # 点击「更换标的重新回测」展开设置区；手动重新运行一次后示例引导自然隐藏
    user.find(marker="sample_change_asset").click()
    await settle()
    assert user.find(marker="bt_setup").elements.pop().value is True
    user.find(marker="run").click()
    assert await _wait(lambda: state.STATE.get("bt", {}).get("is_sample") is False, n=600)
    await settle()
    await user.should_not_see(marker="bt_sample_next")
    md._JOBS.clear()


async def test_home_sample_download_failed(user: User, lib_dir, monkeypatch):
    """示例下载失败：留在首页显示原因，按钮可以再点"""
    from simplequant import data as data_mod
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()

    def fake_fetch(*a, **kw):
        raise ConnectionError("offline")
    monkeypatch.setattr(data_mod, "fetch_to_library", fake_fetch)
    await user.open("/")
    user.find(marker="home_sample").click()
    await user.should_see("offline", retries=100)
    await user.should_see(marker="home_sample")
    md._JOBS.clear()


async def test_new_ui_timing_updates_rates(user: User, lib_dir, monkeypatch):
    """择时工作台：规则用到利率但本地没有利率数据时，设置区下面就地更新利率，更新完提示消失"""
    from gui.common import t
    from simplequant.bonds import rates as rates_mod
    from simplequant.rules import make_ind
    from ui.shared import with_ids
    md = importlib.import_module("gui.missing_data")
    md._JOBS.clear()
    have, calls = {"ok": False}, []

    def fake_update(self, first_year=rates_mod.FIRST_YEAR, today=None, progress=None):
        calls.append(first_year)
        have["ok"] = True
    monkeypatch.setattr(rates_mod.RatesStore, "ready", lambda self: have["ok"])
    monkeypatch.setattr(rates_mod.RatesStore, "update", fake_update)
    _save_prices()
    S = state.strategy()
    S["mode"] = "rule"
    S["rule"] = with_ids({"buy": {"logic": "all", "conditions": [{"left": make_ind("cgb10y"), "op": "<", "right": {"value": 2.5}}]},
                 "sell": {"logic": "all", "conditions": [{"left": make_ind("cgb10y"), "op": ">", "right": {"value": 3}}]},
                 "position_pct": 90})
    await user.open("/timing")
    await user.should_see(marker="md:rates")
    await user.should_see(t("md.rates"))
    await user.should_not_see(t("rates.need"))                     # 不再叫人去「数据」页
    user.find(marker="md:rates_go").click()
    assert await _wait(lambda: not _has(user, "md:rates"), n=400)  # 更新完重新检查，提示消失
    assert calls == [rates_mod.FIRST_YEAR]
    md._JOBS.clear()


def _has(user: User, marker: str) -> bool:
    try:
        return bool(user.find(marker=marker).elements)
    except AssertionError:
        return False


async def _open_tools(user: User, tab: str):
    """打开工具页的某个标签（个股概览 ov / 持仓诊断 hd）；界面状态与选股页共用"""
    from gui.pages.selection import sp_state
    SP = sp_state()
    state.STATE["tools_tab"] = tab
    await user.open("/tools")
    await settle()
    return SP


@needs_stocks
async def test_tools_stock_overview_tab(user: User):
    """工具页「个股概览」：按 6 位代码查看本机已下载的股票（只读本地数据）"""
    from simplequant.stocks import StockStore
    code = sorted(f.stem for f in (StockStore().root / "daily").glob("*.parquet"))[0]
    SP = await _open_tools(user, "ov")
    user.find(marker="ov_query").type(code.split(".")[-1])
    user.find(marker="ov_show").click()
    assert await _wait(lambda: _shown(user, "ov_title"), n=600)
    assert SP["ov_code"] == code
    await user.should_see("估值")


async def test_tools_use_local_etf_without_stock_pool(user: User, lib_dir, tmp_path, monkeypatch):
    from simplequant.i18n import tr
    from simplequant.stocks import StockStore, diagnosis as D, universe as U

    bars = make_prices(n=250).assign(raw_close=2.5)
    library.save(bars, library.DatasetMeta("fund", "510300 沪深300ETF", "510300", "akshare", "1d", "hfq"))
    monkeypatch.setattr(StockStore, "load_basics", lambda self: None)
    monkeypatch.setattr(U, "ready", lambda *_: False)
    monkeypatch.setattr(D, "HOLDINGS_FILE", tmp_path / "holdings.json")

    SP = await _open_tools(user, "ov")
    user.find(marker="ov_query").type("沪深300ETF")
    user.find(marker="ov_show").click()
    assert await _wait(lambda: _shown(user, "ov_fund_chart"))
    assert SP["ov_code"] == "sh.510300"
    await user.should_see("2.500")

    SP = await _open_tools(user, "hd")
    user.find(marker="hd_paste").click()
    await settle()
    user.find(marker="hd_paste_text").type("510300 沪深300ETF 400")
    user.find(marker="hd_paste_replace").click()
    await settle()
    user.find(marker="hd_run").click()
    assert await _wait(lambda: _shown(user, "hd_table"))
    assert SP["hd"]["result"].holdings.iloc[0]["value"] == 1000
    assert SP["hd"]["result_pool"] is None
    table = user.find(marker="hd_table").elements.pop()
    row = table.rows[0]
    assert row[tr("hd.col_price", "zh")] == "2.500"
    user.find(marker="hd_table").trigger("rowClick", [{}, row, 0])
    assert await _wait(lambda: _shown(user, "ov_dialog"))
    with user.scope(marker="ov_dialog"):
        assert await _wait(lambda: _shown(user, "ov_fund_chart"))


@needs_stocks
async def test_selection_picks_dialog_and_overview(user: User):
    """选股结果「每期选股」点某一期 → 入选股票的因子值；再点某只股票 → 个股概览"""
    from simplequant.i18n import tr
    SP = await _open_selection(user)
    user.find(marker="sp_run").click()
    assert await _wait(lambda: SP.get("result"), n=1200)
    await settle()
    res = SP["result"][0]
    day = max(d for d, c in res.schedule.picks.items() if c)
    user.find(marker="sp_holdings").trigger("rowClick", [{}, {tr("col.time", "zh"): str(day.date())}, 0])
    assert await _wait(lambda: _shown(user, "pick_table"), n=1200)
    table = user.find(marker="pick_table").elements.pop()
    assert len(table.rows) == len(res.schedule.picks[day])
    first = table.rows[0][tr("sp.pick_stock", "zh")]
    assert first.endswith(f"({res.schedule.picks[day][0].split('.')[-1]})")
    table_el = user.find(marker="pick_table")
    table_el.trigger("rowClick", [{}, {tr("sp.pick_stock", "zh"): first}, 0])
    assert await _wait(lambda: _shown(user, "ov_title"), n=600)


@needs_stocks
async def test_tools_holdings_check(user: User, tmp_path, monkeypatch):
    """工具页「持仓诊断」：粘贴持仓 → 与沪深300 对照诊断（持仓文件写到临时目录）；面板放进与选股页共用的缓存"""
    import sys
    from simplequant.stocks import StockStore
    from simplequant.stocks import diagnosis as D
    monkeypatch.setattr(D, "HOLDINGS_FILE", tmp_path / "holdings.json")
    st = StockStore()
    uni = st.load_universe("hs300")
    codes = [c for c in sorted(uni["code"].unique()) if st.has(c)][:3]
    SP = await _open_tools(user, "hd")
    SP["hd"]["holdings"] = []
    user.find(marker="hd_paste").click()
    await settle()
    user.find(marker="hd_paste_text").type("\n".join(f"{c.split('.')[-1]} 某股票 {i * 100 + 100}"
                                                      for i, c in enumerate(codes)))
    user.find(marker="hd_paste_replace").click()
    await settle()
    assert [h["code"] for h in SP["hd"]["holdings"]] == codes
    assert D.load_holdings() == SP["hd"]["holdings"]
    user.find(marker="hd_run").click()
    assert await _wait(lambda: SP["hd"].get("result") is not None, n=2400)
    await settle()
    res = SP["hd"]["result"]
    assert len(res.holdings) + len(res.missing) + len(res.unpriced) == 3
    assert len(user.find(marker="hd_table").elements.pop().rows) == len(res.holdings)
    await user.should_see("有效持仓数")
    # 选股页与工具页用的是同一份面板缓存
    loader = routes()["/selection"].__globals__["panel_loader"]
    assert loader.__globals__["get_panel"] is routes()["/tools"].__globals__["get_panel"]
    from simplequant.stocks import universe as U
    end = U.load_benchmark("hs300", st).index[-1]
    want = ("hs300", D.panel_start(end), str(end.date()))
    assert any(k[:3] == want for k in sys.modules["gui.sel_panel"]._PANELS)


async def test_paper_run_all_after_leaving_page(user: User, paper_dir, monkeypatch):
    """「更新全部账户」进行中离开了模拟盘页面：更新在后台照常做完，做完时不再弹提示（页面已不在，之前会报错）"""
    import threading
    from nicegui import app
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account
    create_account("甲", {"kind": "template", "template": "buy_hold", "params": {}}, BrokerConfig(), "2026-01-05",
                   assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    gate, done, errors = threading.Event(), [], []

    def slow_run_all(accounts, **kw):
        gate.wait(10)
        done.append(len(accounts))
        return {a.id: "" for a in accounts}
    patch_page(monkeypatch, "/paper", "run_all", slow_run_all)
    monkeypatch.setattr(app, "_exception_handlers", [*app._exception_handlers, errors.append])

    await user.open("/paper")
    btn = user.find(marker="pp_run_all").elements.pop()
    user.find(marker="pp_run_all").click()
    await settle()
    await user.open("/")
    btn.client.delete()                                  # 窗口里换页后旧页面被删掉（测试工具不会自动删）
    gate.set()
    assert await _wait(lambda: done)
    await asyncio.sleep(0.2)
    assert done == [1] and not errors, errors


async def _leave_for_good(element):
    """窗口里换页几秒后：旧页面被删掉（测试工具不会自动删），页面对象随后被回收。
    回收之后再往旧页面的容器里建元素，NiceGUI 抛 RuntimeError（只删不回收时不报错，所以要两步都做）"""
    import gc
    import weakref
    client = element.client
    alive = weakref.ref(client)
    client.delete()
    del client, element
    await asyncio.sleep(0)
    gc.collect()
    return alive() is None


@pytest.mark.parametrize("tab, mark, method", [("stocks", "sp_download", "update_universe"),
                                               ("cb", "cb_download", "update_all")])
async def test_data_download_fails_after_leaving_page(user: User, monkeypatch, tab, mark, method):
    """数据中心「选股数据 / 可转债」下载途中离开了页面，之后下载失败：失败提示画不出来（页面已不在），
    不再报错（线上 3.2.0 的 RuntimeError @ gui.widgets.notice）"""
    import threading
    from nicegui import app
    from gui import sel_panel
    from simplequant import bonds
    entered, gate, errors = threading.Event(), threading.Event(), []

    class Store:
        def __getattr__(self, name):
            def call(*a, **kw):
                if name == method:
                    entered.set()
                    gate.wait(10)
                    raise ConnectionError("网络接收错误")
                raise AssertionError(name)
            return call
    monkeypatch.setattr(sel_panel, "universe_ready", lambda u: False)
    if tab == "stocks":
        monkeypatch.setattr(sel_panel, "store", Store)
    else:
        monkeypatch.setattr(bonds, "CBStore", Store)
    monkeypatch.setattr(app, "_exception_handlers", [*app._exception_handlers, errors.append])
    state.STATE["data_tab"] = tab
    await user.open("/data")
    btn = user.find(marker=mark).elements.pop()
    try:
        user.find(marker=mark).click()
        assert await _wait(entered.is_set), "下载未调用测试数据源"
        await user.open("/")
        await _leave_for_good(btn)
        del btn
    finally:
        gate.set()
    await asyncio.sleep(0.5)
    assert not errors, errors


async def test_data_kline_download_after_leaving_page(user: User, lib_dir, monkeypatch):
    """数据页下载 K 线途中离开页面：下载返回后 _status / results 不再报 RuntimeError（线上 3.5.1）"""
    import threading
    from nicegui import app
    gate, done, errors = threading.Event(), [], []

    def fake_fetch(src, sym, start, end, **kw):
        gate.wait(10)
        done.append(sym)
        if sym == "159915":
            raise ConnectionError("网络断开")
        return library.save(make_prices(n=20), library.DatasetMeta(id=f"x_{sym}", name=kw["name"], symbol=sym,
                                                                   source=src, freq="1d"))
    patch_page(monkeypatch, "/data", "fetch_to_library", fake_fetch)
    monkeypatch.setattr(app, "_exception_handlers", [*app._exception_handlers, errors.append])
    await user.open("/data")
    user.find("其他代码（6 位，以逗号分隔）").type("159915")
    btn = user.find("下载至本地数据库").elements.pop()
    user.find("下载至本地数据库").click()
    await settle()
    await user.open("/")
    await _leave_for_good(btn)
    del btn
    gate.set()
    assert await _wait(lambda: len(done) == 2)
    await asyncio.sleep(0.2)
    assert not errors, errors


async def test_allocation_download_after_leaving_page(user: User, lib_dir, monkeypatch):
    """资产配置页下载缺少行情途中离开页面：下载返回后不再报 RuntimeError（线上 3.6.0）"""
    import threading
    from nicegui import app
    from simplequant import allocation as A
    gate, done, errors = threading.Event(), [], []

    def fake_dl(sym, end, name=""):
        gate.wait(10)
        done.append(sym)
        if len(done) == 2:
            raise ConnectionError("网络断开")
    monkeypatch.setattr(A, "download", fake_dl)
    monkeypatch.setattr(app, "_exception_handlers", [*app._exception_handlers, errors.append])
    await user.open("/allocation")
    btn = user.find(marker="al_download").elements.pop()
    user.find(marker="al_download").click()
    await settle()
    await user.open("/")
    await _leave_for_good(btn)
    del btn
    gate.set()
    assert await _wait(lambda: len(done) >= 2)
    await asyncio.sleep(0.2)
    assert not errors, errors


async def test_paper_progress_survives_leaving_page(user: User, paper_dir, monkeypatch):
    """模拟盘更新的进度不跟着页面走：换到别的页面时侧栏「模拟盘」旁显示百分比，回到模拟盘页仍有进度条、
    「更新」按钮变灰；更新在哪个页面结束，就在哪个页面弹结果"""
    import threading
    from simplequant.engine import BrokerConfig
    from simplequant.paper import create_account
    for name in ("甲", "乙"):
        create_account(name, {"kind": "template", "template": "buy_hold", "params": {}}, BrokerConfig(), "2026-01-05",
                       assets=[{"source": "akshare", "symbol": "510300", "asset": "etf", "name": "510300"}])
    gate = threading.Event()

    def slow_run_all(accounts, progress=None, **kw):
        progress(0.5, 2, "甲", "stocks", 120, 332)
        gate.wait(10)
        return {a.id: "" for a in accounts}
    patch_page(monkeypatch, "/paper", "run_all", slow_run_all)

    await user.open("/paper")
    user.find(marker="pp_run_all").click()
    await user.should_see(marker="pp_progress_step")
    await user.should_see("下载日线 · 120 / 332")
    await user.should_see("25%")
    await user.open("/")
    await user.should_see(marker="nav_progress")
    await user.should_see("25%")
    await user.open("/paper")
    await user.should_see("第 1 / 2 个账户：甲")
    assert not user.find(marker="pp_run_all").elements.pop().enabled
    gate.set()
    assert await _wait(lambda: any("完成：成功 2 个" in m for m in user.notify.messages)), user.notify.messages
    await settle()
    assert user.find(marker="pp_run_all").elements.pop().enabled


@pytest.fixture
def loc_env(tmp_path, monkeypatch):
    """打包版的数据位置：默认目录、路标都放到临时目录"""
    from simplequant import data_location as loc, paths
    default = tmp_path / "local" / "SimpleQuant"
    (default / "data_cache").mkdir(parents=True)
    (default / "data_cache" / "a.json").write_text("{}")
    (default / "llm.json").write_text("{}")
    monkeypatch.setattr(loc, "user_data_dir", lambda: default)
    monkeypatch.setattr(loc, "enabled", lambda: True)
    monkeypatch.setattr(paths, "DATA_ROOT", default)
    monkeypatch.setattr(paths, "POINTER", default / "location.json")
    monkeypatch.setattr(paths, "LOCATION_MISSING", None)
    return default


async def test_settings_move_data(user: User, loc_env, tmp_path):
    """设置页「更改位置」：检查 → 移动 → 复制完、写好路标，提示重启；回到设置页显示「重启后生效」"""
    from simplequant import paths
    await user.open("/settings")
    await user.should_see(marker="set_loc")
    user.find(marker="loc_change").click()
    await user.should_see(marker="loc_dialog")
    user.find(marker="loc_path").type(str(tmp_path / "D"))
    user.find(marker="loc_check").click()
    target = tmp_path / "D" / "SimpleQuant"
    await user.should_see(str(target))
    user.find(marker="loc_go").click()
    assert await _wait(lambda: paths.read_pointer().get("data_root") == str(target))
    assert (target / "data_cache" / "a.json").exists() and (target / "llm.json").exists()
    assert (loc_env / "data_cache" / "a.json").exists()          # 重启前旧数据还在
    await user.should_see(marker="loc_restart")
    await user.open("/settings")
    await user.should_see(marker="loc_pending")


async def test_settings_move_data_errors(user: User, loc_env):
    await user.open("/settings")
    user.find(marker="loc_change").click()
    user.find(marker="loc_path").type(str(loc_env / "data_cache"))
    user.find(marker="loc_check").click()
    await user.should_see(t_("loc.err_nested"))
    await user.should_not_see(marker="loc_go")


async def test_settings_location_fixed_in_source(user: User):
    """源码运行：只显示位置，不能更改"""
    await user.open("/settings")
    await user.should_see(marker="set_loc")
    await user.should_not_see(marker="loc_change")
    await user.should_see(t_("loc.fixed"))


async def test_data_page_asks_data_location_once(user: User, loc_env, monkeypatch):
    """数据位置在打开数据页时问一次；首页不问（待办 63：第一次打开软件不先弹窗）"""
    from simplequant import data_location as loc
    monkeypatch.setattr(loc, "on_system_drive", lambda root: True)
    await user.open("/")
    await asyncio.sleep(0.5)
    await user.should_not_see(marker="loc_ask")
    await user.open("/data")
    await user.should_see(marker="loc_ask", retries=40)
    user.find(marker="loc_keep").click()
    from nicegui import app
    assert await _wait(lambda: app.storage.general.get("data_loc_asked"))
    await user.open("/data")
    await asyncio.sleep(0.5)
    await user.should_not_see(marker="loc_ask")


async def test_home_location_missing(user: User, loc_env, monkeypatch, tmp_path):
    from simplequant import paths
    monkeypatch.setattr(paths, "LOCATION_MISSING", tmp_path / "E" / "SimpleQuant")
    await user.open("/")
    await user.should_see(marker="home_loc_missing")


@pytest.mark.parametrize(("tab", "code"), [("stocks", "sh.600000"), ("cb", "sh.110001")])
async def test_data_local_zip_export_and_import(user: User, lib_dir, monkeypatch, tmp_path, tab, code):
    """选股与可转债本地数据包可从数据页导出，并导入另一份本地数据目录。"""
    from simplequant import bonds
    from simplequant.stocks import StockStore
    from gui import sel_panel

    store_type = StockStore if tab == "stocks" else bonds.CBStore
    src, dst = store_type(tmp_path / "source"), store_type(tmp_path / "destination")
    bars = pd.DataFrame({"close": [10.0]})
    relative_path = Path("daily") / f"{code}.parquet"
    (src.root / relative_path).parent.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(src.root / relative_path)
    current = src
    if tab == "stocks":
        monkeypatch.setattr(sel_panel, "store", lambda: current)
        monkeypatch.setattr(sel_panel, "universe_ready", lambda _: False)
    else:
        monkeypatch.setattr(bonds, "CBStore", lambda: current)
    got = {}
    monkeypatch.setattr(user.download, "content", lambda data, name, mime: got.update(data=data, name=name, mime=mime))

    await user.open(f"/data?tab={tab}")
    user.find(marker=f"pack_exp_{tab}").elements.pop().open()
    user.find(marker=f"pack_export_{tab}").click()
    assert await _wait(lambda: "data" in got)
    assert got["name"].startswith(f"simplequant_{tab}_") and got["name"].endswith(".zip")
    assert got["mime"] == "application/zip"

    current = dst
    await user.open(f"/data?tab={tab}")
    user.find(marker=f"pack_exp_{tab}").elements.pop().open()
    uploader = user.find(marker=f"pack_import_{tab}").elements.pop()
    await uploader.handle_uploads([uploader.SmallFileUpload(got["name"], got["mime"], got["data"])])
    await user.should_see("已导入 1 只标的的数据。")
    pd.testing.assert_frame_equal(pd.read_parquet(dst.root / relative_path), bars)


async def test_cloud_dialog_go_settings(user: User, lib_dir):
    await user.open("/")
    user.find(marker="nav_cloud").click()
    await user.should_see(marker="cloud_dialog")
    user.find(marker="cloud_go_settings").click()
    await user.should_see(marker="llm_preset")
    await user.should_not_see(marker="cloud_dialog")


async def test_spa_navigation_keeps_client_and_syncs_sidebar(user: User):
    """单页路由（待办 67）：切页不重建客户端与侧栏，原地更新当前栏目高亮"""
    await user.open("/")
    cid = user.client.id
    home_link = user.find(marker="nav:/").elements.pop()
    assert "on" in home_link._classes
    user.find(marker="nav:/data").click()
    await user.should_see("在线下载")
    assert user.client.id == cid
    assert "on" not in user.find(marker="nav:/").elements.pop()._classes
    assert "on" in user.find(marker="nav:/data").elements.pop()._classes


def test_theme_and_page_transition_css():
    """深浅主题 1200ms 护眼慢渐变 + 单页切页合成层入场动画（待办 67）"""
    from gui import theme
    assert "1200ms cubic-bezier" in theme.CSS
    assert "@keyframes sq-page-in" in theme.CSS
    assert ".sq-page-view" in theme.CSS
    assert ".sq-setup-btns" in theme.CSS


async def test_data_and_allocation_lazy_render_on_switch(user: User, lib_dir, monkeypatch):
    """数据页与资产配置页切页优化：未激活标签与折叠区不提前加载重控件/Parquet，展开或切换时再按需构建"""
    from simplequant import allocation as A
    library.save(make_prices(n=40), library.DatasetMeta(id="x_510300", name="510300 沪深300ETF", symbol="510300",
                                                        source="akshare", freq="1d", adjust="hfq"))
    loads = []
    real_load = library.load
    monkeypatch.setattr(library, "load", lambda did, *a, **kw: (loads.append(did), real_load(did, *a, **kw))[1])

    await user.open("/data")
    assert loads == []                                        # 预览折叠区收起时不读 Parquet、不绘 K 线图
    await user.should_not_see(marker="rates_update")          # 未打开的标签页尚未构建
    user.find(marker="data_lib_preview").elements.pop().set_value(True)
    assert await _wait(lambda: loads == ["x_510300"])         # 展开预览折叠区后才后台读取行情绘图

    # 资产配置页：添加候选折叠区默认不挂载内部表单控件，展开时按需挂载
    await user.open("/allocation")
    await user.should_see(marker="al_profile")
    await user.should_not_see(marker="al_add_kind")
    user.find(marker="al_add").elements.pop().set_value(True)
    await settle()
    await user.should_see(marker="al_add_kind")


async def test_data_empty_guide(user: User, monkeypatch, tmp_path):
    """空数据页显示免费接口的预计耗时与断点续传说明。"""
    from simplequant.stocks import StockStore
    from simplequant.bonds import CBStore
    from gui import sel_panel
    monkeypatch.setattr(sel_panel, "store", lambda: StockStore(tmp_path / "stocks"))
    monkeypatch.setattr(sel_panel, "universe_ready", lambda u: False)
    monkeypatch.setattr("simplequant.bonds.CBStore", lambda: CBStore(tmp_path / "cb"))
    state.STATE["data_uni"] = "hs300"

    await user.open("/data?tab=stocks")
    await user.should_see(marker="sp_empty_guide")
    await user.should_see("10–20 分钟")
    await user.should_see("断点续传")
    await user.should_not_see(marker="sp_empty_cloud_btn")

    await user.open("/data?tab=cb")
    await user.should_see(marker="cb_empty_guide")
    await user.should_see("6–10 分钟")
    await user.should_see("断点续传")
    await user.should_not_see(marker="cb_empty_cloud_btn")


async def test_home_market_temp_hidden_when_empty(user: User, lib_dir, monkeypatch, tmp_path):
    """首页市场温度栏：本地既无宽基估值又无利率数据时隐藏不占空间（待办 72）"""
    from simplequant.bonds import rates as rates_mod
    real_cls = rates_mod.RatesStore
    monkeypatch.setattr(rates_mod, "RatesStore", lambda: real_cls(path=tmp_path / "rates.parquet"))
    await user.open("/")
    await asyncio.sleep(0.2)
    await user.should_not_see(marker="home_temp")


async def test_home_market_temp_displays_and_refreshes(user: User, lib_dir, monkeypatch, tmp_path):
    """首页市场温度栏：有本机宽基估值与利率数据时展示百分位/国债/股债利差，并支持刷新（待办 72）"""
    from simplequant.bonds import rates as rates_mod
    import simplequant.data as data_mod
    real_cls = rates_mod.RatesStore
    rpath = tmp_path / "rates.parquet"
    idx = pd.bdate_range("2024-01-02", periods=260)
    # PE 从 10.0 递增到 20.0，最后一天为 12.5（对应 1/PE = 8.0%，ERP = 8.0 - 2.0 = +6.00%）
    pe_vals = np.linspace(10.0, 20.0, 260)
    pe_vals[-1] = 12.5
    df = make_prices(n=260)
    df.index = idx
    df["pe"] = pe_vals
    library.save(df, library.DatasetMeta(
        id="x_510300", name="510300 沪深300ETF", symbol="510300",
        source="akshare", freq="1d", adjust="hfq", extra={"valuation": "000300"},
    ))
    rates_df = pd.DataFrame({
        "cgb_1y": [1.5] * len(idx),
        "cgb_3y": [1.7] * len(idx),
        "cgb_10y": [2.0] * len(idx),
        "mtn_3y": [2.1] * len(idx),
    }, index=idx)
    rates_df.to_parquet(rpath)

    refreshed = {"val": 0, "rates": 0}

    class FakeRates(real_cls):
        def __init__(self):
            super().__init__(path=rpath)

        def update(self, *a, **kw):
            refreshed["rates"] += 1
            return self.load_raw()

    monkeypatch.setattr(rates_mod, "RatesStore", FakeRates)
    monkeypatch.setattr(data_mod, "can_update", lambda m: True)
    monkeypatch.setattr(data_mod, "update_dataset", lambda m: refreshed.__setitem__("val", refreshed["val"] + 1))

    await user.open("/")
    await user.should_see(marker="home_temp", retries=40)
    await user.should_see(marker="home_temp_pe_pct")
    await user.should_see(marker="home_temp_cgb10y")
    await user.should_see(marker="home_temp_erp")
    await user.should_see("2.00%")
    await user.should_see("+6.00%")

    user.find(marker="home_temp_refresh").click()
    assert await _wait(lambda: refreshed["val"] == 1 and refreshed["rates"] == 1, n=200)


async def test_cloud_dialog_ai_quota_and_save(user: User, lib_dir, monkeypatch, tmp_path):
    """侧栏弹窗可查询和启用 AI 额度码，兼容仍包含旧字段的服务端响应。"""
    from simplequant import llm
    from simplequant.llm.config import load_config, save_config

    path = tmp_path / "llm.json"
    monkeypatch.setattr(llm, "load_config", lambda: load_config(path))
    monkeypatch.setattr(llm, "save_config", lambda cfg: save_config(cfg, path))
    quota = {"mode": "voucher", "ai_total": 50, "ai_left": 31, "pack_total": 3, "pack_left": 2}
    monkeypatch.setattr(llm, "query_quota", lambda *_: quota)

    await user.open("/")
    user.find(marker="nav_cloud").click()
    await user.should_see(marker="cloud_dialog")
    await user.should_not_see(marker="cloud_go_pack_stocks")
    await user.should_not_see(marker="cloud_go_pack_cb")
    user.find(marker="cloud_voucher_input").type("sq-test-code")
    user.find(marker="cloud_check_quota").click()
    await user.should_see("剩余 AI 次数 31 / 50 次")
    await user.should_not_see("剩余云端数据包下载")
    assert load_config(path) is None

    user.find(marker="cloud_apply").click()
    await user.should_see("已保存托管配置并切换至云端托管接口。")
    cfg = load_config(path)
    assert cfg.preset == "hosted" and cfg.api_key == "sq-test-code"

    await user.open("/")
    await user.should_see("AI 托管剩余 31 次")
    await user.should_not_see("数据包 2 次")


def test_navigate_without_slot_context_is_noop():
    """无 NiceGUI slot 上下文时调用 navigate() 应安全忽略，不抛 RuntimeError"""
    from gui.layout import navigate
    navigate("/data", refresh_same=True)


async def test_research_page_and_home_entry(user: User, lib_dir, monkeypatch):
    """首页 AI 全链路研究卡片与 /research 页面可正常渲染并完成自定义因子确认→回测→评审全流程"""
    from simplequant import llm
    from simplequant.llm.config import LLMConfig
    from simplequant.llm.workflow import DataReadiness, ResearchRunResult, default_broker

    monkeypatch.setattr(llm, "fetch_research_topics", lambda *a, **kw: [])

    await user.open("/")
    await user.should_see(marker="home_research_card")
    await user.should_see(marker="home_research_go")

    await user.open("/research")
    await user.should_see(marker="research_input_card")
    await user.should_see(marker="res_step_1")
    await user.should_see(marker="res_step_4")

    sel_spec = {"kind": "selection", "universe": "hs300", "factors": [{"key": "u_12345678", "weight": 1.0, "direction": -1}],
                "top_n": 10, "rebalance": "monthly"}
    run_res = ResearchRunResult(
        kind="selection", name="20日乖离率选股", spec=sel_spec, spec_text="沪深300 月度前10",
        metrics={"total_return": 0.18, "cagr": 0.09, "benchmark_return": 0.04, "max_drawdown": -0.10,
                 "sharpe": 1.4, "trades": 20},
        checks=[], result=None, universe="hs300", start="2023-01-01", end="2025-12-31",
        broker=default_broker("selection"), warmup_start="2022-01-01",
    )

    monkeypatch.setattr(llm, "load_config", lambda: LLMConfig.from_preset("hosted", api_key="sq-test"))
    monkeypatch.setattr(llm, "collect_inventory", lambda *a, **kw: {"datasets": [], "universes": [], "custom_factors": []})
    monkeypatch.setattr(
        llm,
        "plan_research",
        lambda *a, **kw: llm.ResearchPlan(
            kind="selection",
            summary="自定义因子测试",
            universe="hs300",
            need_new_factor=True,
            factor_request="20日乖离率",
            strategy_prompt="沪深300选前10只",
        ),
    )
    monkeypatch.setattr(
        llm,
        "build_factor",
        lambda *a, **kw: llm.NLResult(
            spec={"kind": "factor", "code": 'def factor(p):\n    return p["close"] / p["close"].rolling(20, min_periods=15).mean() - 1\n', "direction": -1, "desc": "乖离率"},
            name="20日乖离率",
            understood="衡量20日均线偏离",
        ),
    )
    monkeypatch.setattr(llm, "confirm_and_save_factor", lambda *a, **kw: "u_12345678")
    monkeypatch.setattr(llm, "compile_strategy", lambda *a, **kw: llm.NLResult(spec=sel_spec, name="20日乖离率选股", understood="月度选前10只"))
    monkeypatch.setattr(llm, "check_data_readiness", lambda *a, **kw: DataReadiness(ready=True, status="ready", universe="hs300", start="2023-01-01", end="2025-12-31"))
    monkeypatch.setattr(llm, "run_research_backtest", lambda *a, **kw: run_res)
    monkeypatch.setattr(llm, "review_research", lambda *a, **kw: "- 评审完成。")

    user.find(marker="res_ex_3").click()
    user.find(marker="res_start_btn").click()
    await user.should_see(marker="res_factor_confirm")
    await user.should_see(marker="res_factor_code")

    user.find(marker="res_factor_confirm").click()
    await user.should_see(marker="res_review_md")
    await user.should_see(marker="res_save_strategy")
    await user.should_see(marker="res_deep_btn")
    await user.should_see("评审完成")


async def test_research_persists_across_navigation(user: User, lib_dir):
    """研究页结果写入 state 后，切去其他页面再返回，结果与保存/导出按钮仍完整保留"""
    from gui import state
    from simplequant import llm
    from simplequant.llm.nl import NLResult
    from simplequant.llm.workflow import ResearchPlan, ResearchRunResult, default_broker

    plan = ResearchPlan(kind="timing", summary="双均线测试", symbols=["510300"])
    nl_res = NLResult(spec={"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20}},
                      name="双均线", understood="均线交叉")
    run_res = ResearchRunResult(
        kind="timing", name="双均线", spec=nl_res.spec, spec_text="5日均线上穿20日均线",
        metrics={"total_return": 0.15, "cagr": 0.08, "benchmark_return": 0.05, "max_drawdown": -0.06,
                 "sharpe": 1.2, "trades": 12},
        checks=[], result=None, start="2023-01-01", end="2025-12-31", broker=default_broker("timing"),
    )
    state.STATE["research_session"] = {
        "running": False, "stop": False, "prompt": "测试双均线", "inventory": None,
        "plan": plan, "factor_res": None, "saved_factor": None, "nl_res": nl_res,
        "readiness": None, "run_res": run_res, "review": "- 评审结论示例。",
    }

    await user.open("/research")
    await user.should_see(marker="res_save_strategy")
    await user.should_see(marker="res_export_md")
    await user.should_see("评审结论示例")

    await user.open("/")
    await user.open("/research")
    await user.should_see(marker="res_save_strategy")
    await user.should_see(marker="res_export_md")
    await user.should_see("评审结论示例")


async def test_research_deep_iteration_ui(user: User, lib_dir, monkeypatch):
    """步骤 4 展示托管专属深度迭代入口，自有 Key 提示托管专属，有 DeepIterateResult 时展示对比表与采纳按钮"""
    from gui import state
    from simplequant import llm
    from simplequant.llm.config import LLMConfig
    from simplequant.llm.nl import NLResult
    from simplequant.llm.workflow import (
        DataReadiness,
        DeepIterateResult,
        ResearchPlan,
        ResearchRunResult,
        default_broker,
    )

    monkeypatch.setattr(llm, "fetch_research_topics", lambda *a, **kw: [])
    monkeypatch.setattr(llm, "load_config", lambda: LLMConfig.from_preset("deepseek", api_key="sk-own"))

    plan = ResearchPlan(kind="timing", summary="双均线测试", symbols=["510300"])
    nl_res = NLResult(spec={"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20}},
                      name="双均线", understood="均线交叉")
    v1_run = ResearchRunResult(
        kind="timing", name="双均线", spec=nl_res.spec, spec_text="5日均线上穿20日均线",
        metrics={"total_return": 0.12, "cagr": 0.06, "benchmark_return": 0.05, "max_drawdown": -0.15,
                 "sharpe": 0.9, "trades": 12},
        checks=[], result=None, start="2023-01-01", end="2025-12-31", broker=default_broker("timing"),
    )
    v2_run = ResearchRunResult(
        kind="timing", name="双均线V2", spec=nl_res.spec, spec_text="5日均线上穿20日均线 + 8%止损",
        metrics={"total_return": 0.16, "cagr": 0.08, "benchmark_return": 0.05, "max_drawdown": -0.09,
                 "sharpe": 1.3, "trades": 14},
        checks=[], result=None, start="2023-01-01", end="2025-12-31", broker=default_broker("timing"),
    )
    state.STATE["research_session"] = {
        "running": False, "stop": False, "prompt": "测试", "inventory": None,
        "plan": plan, "factor_res": None, "saved_factor": None, "nl_res": nl_res,
        "readiness": DataReadiness(ready=True, status="ready"), "run_res": v1_run,
        "review": "- 初始评审。", "deep": None, "deep_pref": "",
    }

    await user.open("/research")
    await user.should_see(marker="res_deep_btn")
    user.find(marker="res_deep_btn").click()
    await user.should_see(marker="res_deep_hosted_only")

    state.STATE["research_session"]["deep"] = DeepIterateResult(
        diagnosis="回撤偏大", expected_effect="增加止损降回撤", caution="注意震荡磨损",
        v2_nl_res=nl_res, v2_run_res=v2_run, verdict="adopt_v2",
        headline="V2 风险收益比改善", compare_md="- 回撤从 15% 降至 9%。",
    )
    await user.open("/research")
    await user.should_see(marker="res_deep_table")
    await user.should_see(marker="res_adopt_v2")
    await user.should_see("V2 风险收益比改善")

