"""
与界面框架无关的页面逻辑（这里不能 import nicegui，便于单独测试）
格式化、表格整理、导出、示例规则、CSV 导入等；需要当前语言的函数都显式传入 lg。
"""

import copy
import math
import re
import uuid

import pandas as pd

from simplequant.data import library
from simplequant.data.base import freq_label
from simplequant.data.ratio_adjust import is_additive
from simplequant.i18n import L, pick, render, tr
from simplequant.rules import make_ind
from ui import texts  # noqa: F401  注册界面文字

SOURCE_KEYS = ("akshare", "baostock", "tdx_local", "csv")

# 常用标的（宽基 ETF）
POPULAR = {
    "510300": L("沪深300ETF", "CSI 300 ETF"), "510500": L("中证500ETF", "CSI 500 ETF"),
    "159915": L("创业板ETF", "ChiNext ETF"), "588000": L("科创50ETF", "STAR 50 ETF"),
    "510050": L("上证50ETF", "SSE 50 ETF"), "512100": L("中证1000ETF", "CSI 1000 ETF"),
    "511010": L("国债ETF", "Treasury ETF"), "511260": L("十年国债ETF", "10Y Treasury ETF"),
    "511130": L("30年国债ETF", "30Y Treasury ETF"), "511090": L("30年国债ETF(鹏扬)", "30Y Treasury ETF (Pengyang)"),
    "511360": L("短融ETF", "Short-term financing bond ETF"), "511380": L("可转债ETF", "Convertible bond ETF"),
    "518880": L("黄金ETF", "Gold ETF"), "513100": L("纳指ETF", "Nasdaq 100 ETF"),
}
ADJUST = {"hfq": "adj.hfq", "qfq": "adj.qfq", "": "adj.none"}


# ---------------- 格式化 ----------------
def dataset_label(m: library.DatasetMeta, lg: str) -> str:
    # 非后复权、加法复权的在线数据标出复权方式，同一代码的两份数据才分得清（CSV 导入的复权方式未知，不标）
    adj = f" · {tr(ADJUST.get(m.adjust, 'adj.none'), lg)}" if m.adjust != "hfq" and m.source != "csv" else ""
    if is_additive(m):
        adj = f" · {adjust_text(m, lg)}"
    return f"{m.name} · {freq_label(m.freq, lg)}{adj} · {m.start}~{m.end} · {tr('src.' + m.source, lg)}"


def data_source_text(m: library.DatasetMeta, lg: str) -> str:
    """一份数据实际来自哪个接口、什么复权方式（如「东方财富 · 后复权」）；旧数据没有记录接口时写数据源"""
    prov = (m.extra or {}).get("provider", "")
    src = tr(f"prov.{prov}", lg) if prov else tr("src." + m.source, lg)
    if m.source == "csv":
        return src
    return f"{src} · {adjust_text(m, lg)}"


def adjust_text(m: library.DatasetMeta, lg: str) -> str:
    """复权方式，加法复权的注明（如「后复权（加法）」）"""
    adj = tr(ADJUST.get(m.adjust, 'adj.none'), lg)
    if is_additive(m):
        adj += f"（{tr('adj.additive', lg)}）" if lg == "zh" else f" ({tr('adj.additive', lg)})"
    return adj


def sina_fallback(m: library.DatasetMeta) -> bool:
    """ETF / 股票下载时东方财富连不上、改用了新浪财经"""
    extra = m.extra or {}
    return extra.get("asset") in ("etf", "stock") and extra.get("provider", "").startswith("sina")


def sources_line(sources: dict, lg: str) -> str:
    """回测报告里的「数据来源」：{标的名: data_source_text}。按来源分组，全部相同时只写一次，一组太多时只写个数"""
    if not sources:
        return ""
    groups: dict[str, list] = {}
    for n, s in sources.items():
        groups.setdefault(s, []).append(n)
    if len(groups) == 1:
        body = next(iter(groups))
    else:
        zh = lg == "zh"
        who = lambda ns: ("、" if zh else ", ").join(ns) if len(ns) <= 5 else (f"{len(ns)} 个" if zh else f"{len(ns)} assets")
        body = ("；" if zh else "; ").join(f"{s}{'：' if zh else ': '}{who(ns)}" for s, ns in groups.items())
    return tr("bt.sources", lg, s=body)


def asset_names(by_id: dict, ids: list, lg: str) -> dict:
    """
    所选数据在回测里用的名称 {数据 id: 名称}。回测引擎按名称区分标的，同一代码选了两份数据（如后复权和不复权）时
    依次加上复权方式、数据源、区间直到能区分。括号前留空格：涨跌停、T+0 按空格分出的 6 位代码判断品种
    """
    names = {i: by_id[i].name for i in ids}
    parts = (lambda m: "" if m.source == "csv" else tr(ADJUST.get(m.adjust, "adj.none"), lg),
             lambda m: tr("src." + m.source, lg),
             lambda m: f"{m.start}~{m.end}")
    for part in parts:
        groups = {}
        for i in ids:
            groups.setdefault(names[i], []).append(i)
        for same in groups.values():
            if len(same) > 1 and len({part(by_id[i]) for i in same}) > 1:
                for i in same:
                    if part(by_id[i]):
                        names[i] += f" ({part(by_id[i])})"
    seen = {}
    for i in ids:                       # 仍然同名（不应出现）时编号
        n = names[i]
        seen[n] = seen.get(n, 0) + 1
        if seen[n] > 1:
            names[i] = f"{n} #{seen[n]}"
    return names


def pct(v, digits=2) -> str:
    return "—" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v * 100:.{digits}f}%"


def num(v, digits=2) -> str:
    return "—" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:,.{digits}f}"


def lots(size: float, lot: int) -> int:
    """按每手股数取整后的成交数量"""
    return int(round(size / lot)) * lot if lot else int(round(size))


# ---------------- 模拟账户一览 ----------------
# 状态：failed 运行失败 / unreadable 账户文件读不出 / stale 多日未更新 / waiting 尚未运行 /
#       data_pending 当天数据未发布 / ok 正常 / paused 已暂停
_ATTENTION = {"failed", "unreadable", "stale"}


def _pending(acc, st: dict) -> int:
    """待执行交易笔数：暂停的账户不会执行上次留下的信号；组合账户不足一手的调整不下单，模拟盘页也不列出"""
    if acc.status != "active":
        return 0
    sig = st.get("signals") or []
    if acc.kind == "portfolio":
        sig = [s for s in sig if lots(s["size"], s.get("lot", 100))]
    return len(sig)


def pending_trades(accounts: list) -> int:
    """全部模拟账户的待执行交易合计，等于一览表各行相加，但只读 state.json（新版侧栏每页都要算）；读坏的账户不计"""
    n = 0
    for acc in accounts:
        try:
            st = acc.state()
            if st and "value" in st:
                n += _pending(acc, st)
        except Exception:  # noqa: BLE001 - 与一览表一致：读不出的账户待执行交易为 0
            continue
    return n


def account_row(acc, calendar: pd.DatetimeIndex | None, now=None) -> dict:
    """一个模拟账户在一览表里的一行；读不出时 status 为 unreadable，不抛异常"""
    from simplequant.paper import health
    row = {"id": acc.id, "name": acc.name, "kind": getattr(acc, "kind", ""), "value": None, "ret": None,
           "trades": 0, "execute_on": "", "status": "ok", "lag": 0, "error": ""}
    try:
        st = acc.state()
        if st and "value" in st:
            nav = acc.nav()
            # 定投账户按累计投入算收益（与首页、模拟盘页一致）
            base = float(nav["invested"].iloc[-1]) if "invested" in nav and len(nav) else acc.broker["cash"]
            row["value"] = float(st["value"])
            row["ret"] = row["value"] / base - 1 if base else None
            row["trades"] = _pending(acc, st)
            row["execute_on"] = st.get("execute_on", "")
        if acc.status != "active":
            row["status"] = "paused"
        elif err := acc.error():
            row["status"], row["error"] = "failed", err.get("message", "")
        elif not st or "value" not in st:
            row["status"] = "waiting"
        elif calendar is not None and (n := health.lag_days(acc, calendar, now)) >= health.STALE_DAYS:
            row["status"], row["lag"] = "stale", n
        elif st.get("data_pending"):
            row["status"] = "data_pending"
    except Exception as e:  # noqa: BLE001 - 一个账户读坏了不影响整张表
        row.update(status="unreadable", error=f"{type(e).__name__}: {e}", value=None, ret=None, trades=0)
    return row


def _row_order(r: dict) -> int:
    if r["status"] in _ATTENTION:
        return 0
    if r["status"] == "paused":
        return 3
    return 1 if r["trades"] else 2


def account_rows(accounts: list, calendar: pd.DatetimeIndex | None, now=None) -> list[dict]:
    """排序：需要处理的（运行失败、读不出、数据过期）→ 有待执行交易 → 其他 → 暂停；同组保持原顺序"""
    return sorted((account_row(a, calendar, now) for a in accounts), key=_row_order)


# ---------------- 策略进度（新版界面：设置 → 回测 → 验证 → 模拟盘） ----------------
PROGRESS_STEPS = ("setup", "backtest", "verify", "paper")
# 验证的各项：前三项随回测自动完成，后两项要用户自己做；做过其中一项才算「验证」这一步完成
VERIFY_AUTO = ("credibility", "random", "phase")
VERIFY_MANUAL = ("optimize", "walkforward")
_SPEC_META = {"name", "broker"}       # 不影响规则的字段，比较两个策略是否相同时去掉


def spec_key(spec: dict) -> str:
    """策略的「指纹」：规则相同、只是名称或资金不同的两个策略得到同一个值。
    模板的参数按模板补齐默认值、转成参数本身的类型（{} 与写全默认值、20 与 20.0 都算相同）"""
    import json
    body = {k: v for k, v in (spec or {}).items() if k not in _SPEC_META}
    if body.get("kind") == "template":
        from simplequant.strategies import TEMPLATES
        tpl = TEMPLATES.get(body.get("template"))
        if tpl is not None:
            vals = dict(body.get("params") or {})
            try:
                vals.update({p.name: (int if p.is_int else float)(vals.get(p.name, p.default)) for p in tpl.params})
                body["params"] = vals
            except (TypeError, ValueError):
                pass
    return json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)


def timing_verify(spec: dict, bt: dict, opt: dict) -> dict[str, bool] | None:
    """
    择时策略做过哪些检验（VERIFY_AUTO / VERIFY_MANUAL）→ {检验: 是否已做}，只列适用的项。
    bt：回测的状态（STATE["bt"]），其中的回测与 spec 规则相同时才算上随回测完成的几项：可信度检查；随机买卖对照
    （平仓交易太少时不做，不列）；调仓日检验（只对定期调仓的策略做，正在进行时算未做）。
    opt：参数优化的状态（STATE["opt"]），网格优化 / 滚动优化的策略与 spec 规则相同才算；网格优化选出的最优参数组合
    （「以最优参数回测」带去的）也算做过参数优化。两边都没有时为 None
    """
    key = spec_key(spec)
    v = {}
    if bt.get("result") is not None and spec_key(bt.get("spec")) == key:
        keys = [c.get("key", "") for c in bt.get("checks", [])]
        v["credibility"] = True
        if any(k.startswith("cred.random") for k in keys):
            v["random"] = True
        if bt.get("phase_pending") or any(k.startswith("cred.phase") for k in keys):
            v["phase"] = any(k.startswith("cred.phase") for k in keys)
    res = opt.get("result")
    grid = bool(res) and key in (spec_key(res.get("spec")), spec_key(res.get("best_spec")))
    wf = bool(opt.get("wf")) and opt.get("wf_spec") is not None and spec_key(opt["wf_spec"]) == key
    if not v and not (grid or wf):
        return None
    v["optimize"], v["walkforward"] = grid, wf
    return v


def saved_name(spec: dict, saved: dict[str, dict]) -> str | None:
    """已保存的策略里与 spec 规则相同的那个的名字；同名优先（spec 里带 name 时）；没有为 None"""
    key = spec_key(spec)
    same = [n for n, s in saved.items() if spec_key(s) == key]
    if not same:
        return None
    return spec.get("name") if spec.get("name") in same else same[0]


def paper_count(spec: dict, accounts: list) -> int:
    """用这个策略开的模拟账户数（含已暂停的）；账户读不出 spec 的跳过"""
    key = spec_key(spec)
    n = 0
    for acc in accounts:
        try:
            n += spec_key(acc.spec) == key
        except Exception:  # noqa: BLE001
            continue
    return n


def progress_steps(lg: str, saved: str | None, dirty: bool, ret: float | None,
                   verify: dict[str, bool] | None, paper: int, current: str | None = None) -> list[dict]:
    """
    四步进度：每步 {"key", "done", "next", "k"（上方小字）, "v"（状态）, "title"（悬停全文）, "tone"（"up" / "down" / ""，收益着色）}。
    saved：已保存时的策略名；dirty：有改动未保存；ret：回测总收益（没有结果为 None）；
    verify：本策略适用的各项检验 → 是否已做（不知道时为 None）；paper：用这个策略开的模拟账户数。
    工作台传入当前步骤；首页没有当前步骤，推荐第一个没完成的步骤。
    """
    names = {k: tr(f"prog.{k}", lg) for k in PROGRESS_STEPS}
    vals = {
        "setup": (saved is not None and not dirty,
                  tr("prog.dirty", lg) if dirty else tr("prog.saved", lg) if saved is not None else tr("prog.unsaved", lg),
                  saved or ""),
        "backtest": (ret is not None, pct(ret) if ret is not None else tr("prog.not_run", lg), ""),
        "verify": (bool(verify) and any(verify.get(k) for k in VERIFY_MANUAL),
                   tr("prog.verify_n", lg, n=sum(map(bool, verify.values())), of=len(verify)) if verify else "—", ""),
        "paper": (paper > 0, tr("prog.paper_n", lg, n=paper) if paper else "—", ""),
    }
    nxt = next((k for k in PROGRESS_STEPS if not vals[k][0]), None) if current is None else None
    out = []
    for i, k in enumerate(PROGRESS_STEPS, 1):
        done, v, extra = vals[k]
        label = tr("prog.next", lg, n=f"{i:02d}") if k == nxt else f"{i:02d} {names[k]}"
        value = names[k] if k == nxt else v
        title = " · ".join(x for x in (f"{i:02d} {names[k]}", v, extra) if x and x != "—")
        tone = ("up" if ret >= 0 else "down") if k == "backtest" and ret is not None and k != nxt else ""
        out.append({"key": k, "done": done, "next": k == nxt, "current": k == current,
                    "k": label, "v": value, "title": title, "tone": tone})
    return out


# ---------------- 两次运行对比（报告顶部「与上次相比」）----------------
DIFF_METRICS = ("cagr", "max_drawdown")


def _strategy_name(spec: dict, lg: str) -> str:
    """换了策略种类 / 模板时显示的名字"""
    if spec.get("kind") == "template":
        from simplequant.strategies import TEMPLATES
        tpl = TEMPLATES.get(spec.get("template"))
        return pick(tpl.label, lg) if tpl else str(spec.get("template"))
    return tr(f"diff.kind_{spec.get('kind', 'rule')}", lg)


def _sections(text: str) -> dict[str, str]:
    """把 describe() 的说明按「【标题】内容」拆开；没有标题的行记在 "" 下"""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"【(.+?)】(.*)", line)
        key, body = (m.group(1), m.group(2)) if m else ("", line)
        out[key] = f"{out[key]}；{body}" if key in out else body
    return out


def _changed_parts(a: str, b: str) -> tuple[str, str]:
    """一段说明由「 · 」分成几项、两边项数相同时，只留变了的项（「沪深300 · 每月 · 持有前 10 只」→「持有前 10 只」）"""
    pa, pb = a.split(" · "), b.split(" · ")
    if len(pa) == len(pb) > 1:
        keep = [i for i, (x, y) in enumerate(zip(pa, pb)) if x != y]
        return " · ".join(pa[i] for i in keep), " · ".join(pb[i] for i in keep)
    return a, b


def _spec_changes(old: dict, new: dict, lg: str) -> list[str]:
    if spec_key(old) == spec_key(new):
        return []
    arrow = " → "
    if old.get("kind") != new.get("kind") or old.get("template") != new.get("template"):
        return [tr("diff.strategy", lg, a=_strategy_name(old, lg), b=_strategy_name(new, lg))]
    if new.get("kind") == "template":
        from simplequant.strategies import TEMPLATES
        tpl = TEMPLATES.get(new.get("template"))
        if tpl is not None:
            a = {**tpl.defaults(), **(old.get("params") or {})}
            b = {**tpl.defaults(), **(new.get("params") or {})}
            out = [f"{pick(p.label, lg)} {float(a[p.name]):g}{arrow}{float(b[p.name]):g}"
                   for p in tpl.params if float(a[p.name]) != float(b[p.name])]
            return out or [tr("diff.other", lg)]
    from simplequant.strategies import describe
    try:
        sa, sb = _sections(describe(old, lg)), _sections(describe(new, lg))
    except Exception:  # noqa: BLE001 - 说明写不出来（例如引用了已删除的因子）时只说改了
        return [tr("diff.other", lg)]
    out = []
    for k in list(sa) + [k for k in sb if k not in sa]:
        a, b = sa.get(k, tr("diff.none", lg)), sb.get(k, tr("diff.none", lg))
        if a != b:
            a, b = _changed_parts(a, b)
            head = (f"{k}：" if lg == "zh" else f"{k}: ") if k else ""
            out.append(head + a + arrow + b)
    return out or [tr("diff.other", lg)]   # 改的是说明里没写的设置


def _metric_changes(old: dict, new: dict, lg: str) -> list[str]:
    out = []
    for k in DIFF_METRICS:
        a, b = old.get(k), new.get(k)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (a, b)):
            continue
        d = round((b - a) * 100, 1)        # 比率之差用「个百分点」：10% → 12% 是多了 2 个百分点，不是 2%
        change = tr("diff.flat", lg) if d == 0 else tr("diff.pp", lg, d=f"{d:+.1f}")
        out.append(tr("diff.metric", lg, m=tr(f"m.{k}", lg), a=pct(a, 1), b=pct(b, 1), d=change))
    return out


def _setup_changes(old: dict, new: dict, lg: str) -> list[str]:
    """策略之外的设置（数据、区间、资金与费率……）：{键: 摘要文字}，键的名称取 bt.chip_{键}"""
    out = []
    for k in list(old) + [k for k in new if k not in old]:
        a, b = old.get(k) or "—", new.get(k) or "—"
        if a != b:
            out.append(f"{tr(f'bt.chip_{k}', lg)}{'：' if lg == 'zh' else ': '}{a} → {b}")
    return out


def run_diff(old: dict, new: dict, lg: str, metrics: bool = True) -> list[str]:
    """两次运行对比：old / new 为 {"spec": 策略, "metrics": 指标, "setup": {键: 摘要}（可省略）}。
    返回几行文字：先是策略改了什么（没改为「策略未改动」），再是其他设置改了什么，最后一行是年化与最大回撤的差
    （两次都有、且 metrics=True 时）。指标写出两次的值和差（最大回撤是负数，只写差的话「+1.5 个百分点」容易被看成回撤变大）"""
    lines = _spec_changes(old.get("spec") or {}, new.get("spec") or {}, lg) or [tr("diff.same", lg)]
    lines += _setup_changes(old.get("setup") or {}, new.get("setup") or {}, lg)
    sep = "，" if lg == "zh" else ", "
    if metrics and (m := _metric_changes(old.get("metrics") or {}, new.get("metrics") or {}, lg)):
        lines.append(sep.join(m))
    return lines


RUNS_KEEP = 5


def push_run(runs: list, entry: dict, keep: int = RUNS_KEEP) -> list:
    """记下一次运行（最新的在最前），只留最近 keep 次；原地修改并返回 runs"""
    runs.insert(0, entry)
    del runs[keep:]
    return runs


PCT_METRICS = {"total_return", "cagr", "volatility", "max_drawdown", "win_rate", "benchmark_return", "excess_return",
               "xirr", "benchmark_xirr", "twr"}
WHOLE_METRICS = {"final_value", "initial_cash", "trades", "invested", "profit", "contributions"}


def fmt_metric(key: str, v) -> str:
    return pct(v) if key in PCT_METRICS else num(v, 0 if key in WHOLE_METRICS else 2)


# 结果页的指标卡片：两行，各 5 个
TILE_ROWS = [["total_return", "cagr", "max_drawdown", "sharpe", "final_value"],
             ["benchmark_return", "volatility", "trades", "win_rate", "profit_factor"]]
TILE_HELP = {"benchmark_return": "help.benchmark", "trades": "help.trades", "profit_factor": "help.profit_factor"}
# 定投（有追加资金）：收益按累计投入算，另看 XIRR；交易笔数、胜率对定投意义不大
DCA_TILE_ROWS = [["total_return", "xirr", "max_drawdown", "invested", "final_value"],
                 ["benchmark_return", "benchmark_xirr", "twr", "sharpe", "profit"]]
DCA_TILE_HELP = {"total_return": "help.dca_return", "xirr": "help.xirr", "benchmark_return": "help.dca_benchmark",
                 "benchmark_xirr": "help.dca_benchmark", "twr": "help.twr", "max_drawdown": "help.dca_drawdown",
                 "invested": "help.invested"}


# ---------------- 表格 ----------------
def real_orders(orders: pd.DataFrame, prices: dict) -> pd.DataFrame:
    """
    成交记录换算成真实股数、真实成交价（行情带不复权收盘价 raw_close 时；成交额不变）。
    回测内部用复权价，K 线图上的买卖点也画在复权价上，所以只在成交明细表里换算
    """
    df = orders.copy()
    if df.empty:
        return df
    for name, p in prices.items():
        if "raw_close" not in p.columns:
            continue
        hit = df["symbol"] == name
        if not hit.any():
            continue
        p_idx = pd.DatetimeIndex(p.index)
        if p_idx.tz is not None:
            p_idx = p_idx.tz_localize(None)
        raw = pd.to_numeric(p["raw_close"], errors="coerce")
        close = pd.to_numeric(p["close"], errors="coerce")
        f = pd.Series((close / raw).where(raw > 0).to_numpy(dtype=float), index=p_idx)
        f = f[~f.index.duplicated(keep="last")]
        t_idx = pd.DatetimeIndex(df.loc[hit, "time"])
        if t_idx.tz is not None:
            t_idx = t_idx.tz_localize(None)
        fac = f.reindex(t_idx).fillna(1.0).to_numpy(dtype=float)
        df.loc[hit, "size"] = (df.loc[hit, "size"].to_numpy(dtype=float) * fac).round(2)
        df.loc[hit, "price"] = df.loc[hit, "price"].to_numpy(dtype=float) / fac
    return df


def orders_table(orders: pd.DataFrame, lg: str) -> pd.DataFrame:
    df = orders.copy()
    df["side"] = df["side"].map(lambda s: tr(f"side.{s}", lg))
    return df.rename(columns={c: tr(f"col.{c}", lg) for c in df.columns})


def trades_table(trades: pd.DataFrame, lg: str) -> pd.DataFrame:
    return trades.rename(columns={c: tr(f"col.{c}", lg) for c in trades.columns})


def logs_table(logs: list, lg: str) -> pd.DataFrame:
    return pd.DataFrame([(dt, render(key, kw, lg)) for dt, key, kw in logs],
                        columns=[tr("col.time", lg), tr("col.event", lg)])


# ---------------- 数据 ----------------
def parse_symbols(picks: list, extra: str) -> list[str]:
    """常用标的 + 手填代码（中英文逗号分隔），去重保序"""
    return list(dict.fromkeys(picks + [s.strip() for s in extra.replace("，", ",").split(",") if s.strip()]))


def slice_prices(frames: dict[str, pd.DataFrame], date_range) -> dict[str, pd.DataFrame]:
    """按日期区间截取（含结束日当天全部 K 线）"""
    start, end = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1]) + pd.Timedelta(days=1)
    return {name: df[(df.index >= start) & (df.index < end)] for name, df in frames.items()}


def import_csv(files: list, rule, name: str) -> library.DatasetMeta:
    """把一个或多个 CSV（路径或文件对象）合并、去重后存入本地数据库"""
    from simplequant.data.base import infer_freq
    from simplequant.data.csv_src import CSVSource
    parts = [CSVSource().fetch(f, resample=rule) for f in files]
    df = pd.concat(parts).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    freq_code = infer_freq(df)
    ds_id = library.make_id("csv", name, freq_code, "", df.index[0].strftime("%Y%m%d"), df.index[-1].strftime("%Y%m%d"))
    return library.save(df, library.DatasetMeta(id=ds_id, name=name, symbol=name, source="csv", freq=freq_code))


# ---------------- 导出 ----------------
def export_filename(label: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", label.split("：")[-1].split(": ")[-1]).strip("_")
    return f"{name or 'strategy'}.py"


def export_script(spec: dict, label: str, by_id: dict, ids: list, date_range, broker, lg: str) -> str:
    """回测页当前的数据、策略和费率 → 独立 Python 脚本"""
    from dataclasses import asdict
    from simplequant.export import single_asset_script
    data, names = [], asset_names(by_id, ids, lg)
    for i in ids:
        m = by_id[i]
        if m.source in ("akshare", "baostock"):
            data.append({"name": names[i], "source": m.source, "symbol": m.symbol, "asset": m.extra.get("asset", ""),
                         "adjust": m.adjust, "start": str(date_range[0]), "end": str(date_range[1])})
        else:   # 本地数据：脚本读取同名 CSV（在数据页「下载 CSV」）
            data.append({"name": names[i], "source": "csv", "path": f"{m.symbol}.csv"})
    return single_asset_script(spec, data, asdict(broker), title=label, lang=lg, filename=export_filename(label))


def platform_export(platform: str, spec: dict, label: str, by_id: dict, ids: list, date_range, broker,
                    lg: str) -> tuple[bytes | None, str | None]:
    """聚宽 / 掘金 / QMT 策略文件；不能导出时返回 (None, 原因)"""
    from dataclasses import asdict
    from simplequant.export import platform_script, encode_script
    if any(by_id[i].freq != "1d" for i in ids):
        return None, tr("exp.daily_only", lg)
    items = [{"name": by_id[i].name, "symbol": by_id[i].symbol, "asset": by_id[i].extra.get("asset", "")} for i in ids]
    try:
        code = platform_script(platform, spec, items, asdict(broker), str(date_range[0]), str(date_range[1]),
                               title=label, lang=lg)
    except ValueError as e:
        return None, str(e)
    return encode_script(code, platform), None


# ---------------- 参数优化 ----------------
def default_range(tb, n_steps: int = 8):
    """参数优化的默认范围：当前值的一半到两倍（整数）或 ±50%（小数），约 n_steps 步"""
    v = tb.value
    if tb.is_int:
        a, b = max(tb.min or 1, round(v * 0.5)), round(v * 2) if v > 0 else round(v * 0.5)
        a, b = min(a, b), max(a, b)
        if tb.max is not None:
            b = min(b, tb.max)
        return a, b, max(1, round((b - a) / n_steps))
    a, b = (v * 0.5, v * 1.5) if v >= 0 else (v * 1.5, v * 0.5)
    if a == b:
        a, b = a - 1, b + 1
    if tb.min is not None:
        a = max(a, tb.min)
    return round(a, 4), round(b, 4), round((b - a) / n_steps, 4) or 0.1


# ---------------- 条件积木 ----------------
def cond(left, op, right):
    """一条条件；_id 只给界面区分控件用，保存前由 clean() 去掉"""
    return {"_id": uuid.uuid4().hex[:8], "left": left, "op": op, "right": right}


def val(v):
    return {"value": v}


# 示例规则（名称见 ui/texts.py 的 preset.*）
PRESETS = {
    "ma": lambda: {
        "buy": {"logic": "all", "conditions": [cond(make_ind("sma", period=5), "cross_above", make_ind("sma", period=20))]},
        "sell": {"logic": "any", "conditions": [cond(make_ind("sma", period=5), "cross_below", make_ind("sma", period=20))]},
        "position_pct": 95},
    "macd": lambda: {
        "buy": {"logic": "all", "conditions": [cond(make_ind("macd"), "cross_above", {**make_ind("macd"), "line": "dea"})]},
        "sell": {"logic": "any", "conditions": [cond(make_ind("macd"), "cross_below", {**make_ind("macd"), "line": "dea"}),
                                                cond({"ind": "pnl_pct"}, "<", val(-8))]},
        "position_pct": 95},
    "breakout": lambda: {
        "buy": {"logic": "all", "conditions": [cond(make_ind("close"), ">", make_ind("highest", period=20))]},
        "sell": {"logic": "any", "conditions": [cond(make_ind("close"), "<", make_ind("lowest", period=10))]},
        "position_pct": 95},
    "rsi": lambda: {
        "buy": {"logic": "all", "conditions": [cond(make_ind("rsi", period=14), "cross_above", val(30))]},
        "sell": {"logic": "any", "conditions": [cond(make_ind("rsi", period=14), ">", val(70)),
                                                cond({"ind": "pnl_pct"}, "<", val(-5))]},
        "position_pct": 95},
    "boll": lambda: {
        "buy": {"logic": "all", "conditions": [cond(make_ind("close"), "<", {**make_ind("boll"), "line": "lower"})]},
        "sell": {"logic": "any", "conditions": [cond(make_ind("close"), ">", {**make_ind("boll"), "line": "mid"})]},
        "position_pct": 95},
}


def clean(rule: dict) -> dict:
    """去掉界面用的 _id 与默认值 mult=1，得到可保存/回测的规则"""
    r = copy.deepcopy(rule)
    for side in ("buy", "sell"):
        for c in r[side]["conditions"]:
            c.pop("_id", None)
            for k in ("left", "right"):
                s = c.get(k) or {}
                if "value" in s or "mult" not in s:
                    continue
                m = s["mult"]
                if m is None or (isinstance(m, (int, float)) and not isinstance(m, bool) and abs(float(m) - 1.0) < 1e-12):
                    s.pop("mult", None)
    return r


def with_ids(rule: dict) -> dict:
    r = copy.deepcopy(rule)
    for side in ("buy", "sell"):
        r.setdefault(side, {"logic": "any", "conditions": []})
        for c in r[side]["conditions"]:
            c["_id"] = uuid.uuid4().hex[:8]
    return r
