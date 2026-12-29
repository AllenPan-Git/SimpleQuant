"""
多因子选股策略

策略描述（可存成 JSON，也是以后自然语言的接口）：
{
  "kind": "selection",
  "universe": "hs300",
  "factors": [{"key": "ep", "weight": 1, "direction": 1}, {"key": "ret20", "weight": 1, "direction": -1}],
  "top_n": 10,
  "rebalance": "monthly",          # monthly / weekly / 整数（每 N 个交易日）
  "skip_months": [1, 4],           # 这些月份空仓（可省略）：上个月最后一个交易日收盘清空名单、次日开盘全卖，
                                   # 空仓月最后一个交易日照常选股、次日开盘买回；不论调仓频率，月份交界处都加一次调仓
  "market": {                      # 大盘条件（可省略）：股票池指数的收盘价逐日判断，条件写法同择时规则（只能用收盘价算的指标）
    "sell": {"logic": "any", "conditions": [...]},   # 空仓条件：收盘满足 → 次日开盘全卖，之后不调仓
    "buy": {"logic": "all", "conditions": [...]}},   # 恢复条件：空仓时收盘满足 → 当天选股、次日开盘买回；
                                                     #   不设恢复条件时，空仓条件不再满足就恢复
  "filters": {"exclude_st": true, "min_list_days": 250},
  "position_pct": 95,
  "weighting": "manual",           # manual / ic / icir（按过去一段时间的 IC 自动定权重和方向）/ ml（机器学习，见 ml.py）
  "ic_lookback": 252,              # IC 加权回看的交易日数
  "ml": {"model": "rf", "window": 756, "trees": 100, "depth": 5},   # 机器学习的模型与参数（weighting 为 ml 时）
  "neutralize": {"industry": false, "size": false},  # 行业 / 市值中性化
  "dividend": "reinvest"           # reinvest：后复权（分红全额再投资、不扣税）/ cash：现金分红并扣红利税
}

流程：
1. build_schedule：每个调仓日 T 收盘，在可选股票中按合成因子打分，取前 top_n（只用 T 日及以前的数据）
2. run_selection：Backtrader 组合回测，T+1 开盘执行（cheat-on-open，开盘价已知）
   - 先卖出不在新名单里的持仓，再用释放的资金等额买入新名单里没持有的股票；继续入选的持仓不动（减少换手）
   - 停牌或开盘跌停 → 卖不出，之后每天开盘重试；停牌或开盘涨停 → 买不进，本期放弃
   - 数量按不复权价取整手（股票 100 股、可转债 10 张）；手续费、印花税沿用 A 股成本模型
   - 可转债强赎公告后、退市前，股票退市前最后一个交易日（面板的 exit）：不论是否调仓日，持有的都在开盘卖出
   - 股票退市时仍未卖出的（面板的 delist）：退市日开盘按 0 或最后价格结算，规则见 panel.py
   - 分红：默认后复权（分红全额再投资、不扣税）；"dividend": "cash" 时现金到账并在卖出时扣红利税，
     规则见 dividends.py
   - 定投（资金设置里的每期追加资金）：到账日开盘前加入现金，留到下一个调仓日再买；调仓日先卖落选、买新入选，
     再把剩下的现金按目标权重补到继续入选的持仓上（只补不减）。不设追加资金时结果不变
"""

from dataclasses import dataclass, field

import backtrader as bt
import numpy as np
import pandas as pd

from ..engine.commission import AShareBroker, AShareCommission
from ..engine.results import EquityRecorder, BacktestResult, compute_metrics, flows_on_bars, hold_with_flows, unit_value
from ..engine.runner import BrokerConfig, contribution_on_days
from ..engine.base_strategy import ORDER_COLUMNS, TRADE_COLUMNS
from ..export.selection_core import (MARKET_INDS, DEFAULT_RECOVERY, sel_market_cash, sel_market_on,
                                      uses_drawdown_stop, sel_recovery_block, sel_recovery_hit)
from ..i18n import L, pick
from . import factors as F
from .dividends import split_factor, tax_rate

REBALANCE = {"monthly": L("每月", "Monthly"), "weekly": L("每周", "Weekly")}
ALLOCATION = {"equal": L("等权分配", "Equal weight"), "rank": L("排名优先", "Rank priority")}
RANK_BACKUP_EXTRA = 20
DIVIDEND = {"reinvest": L("分红再投资（后复权）", "Reinvest dividends (back-adjusted)"),
            "cash": L("现金分红并扣红利税", "Cash dividends, taxed")}
DEFAULT_FILTERS = {"exclude_st": True, "min_list_days": 250}


def rebalance_dates(calendar: pd.DatetimeIndex, rule, phase: int = 0) -> pd.DatetimeIndex:
    """phase：调仓日整体错开几个交易日（调仓日检验 engine/phase.py 用）——每月 / 每周提前，每 N 天推后"""
    if rule not in ("monthly", "weekly"):
        return calendar[int(phase)::int(rule)]
    s = pd.Series(calendar, index=calendar)
    ends = pd.DatetimeIndex(s.groupby(calendar.to_period("M" if rule == "monthly" else "W")).last().values)
    if not phase:
        return ends
    pos = calendar.get_indexer(ends) - int(phase)
    return calendar[pos[pos >= 0]]


def skip_months(spec: dict) -> list[int]:
    return sorted({int(m) for m in spec.get("skip_months") or ()} & set(range(1, 13)))


def month_edges(calendar: pd.DatetimeIndex, months) -> tuple[pd.DatetimeIndex, set]:
    """
    空仓月份：返回 (要另加的调仓日, 名单为空的调仓日)
    要加的是空仓月前后两个月份交界处的最后一个交易日；下一个交易日落在空仓月的调仓日名单为空。
    日历的最后一天不知道下一个交易日，按普通调仓日处理
    """
    if not months or len(calendar) < 2:
        return pd.DatetimeIndex([]), set()
    cur, nxt = calendar[:-1], calendar[1:]
    into = np.isin(nxt.month, list(months))
    edge = (cur.month != nxt.month) & (into | np.isin(cur.month, list(months)))
    return cur[edge], set(cur[into])


def market_cash(panel, spec: dict, start=None) -> pd.Series | None:
    """大盘条件：每天收盘后是否空仓（面板日历上的 bool；回测开始前为 False）。没设大盘条件时返回 None"""
    if not sel_market_on(spec):
        return None
    close = getattr(panel, "index_close", None)
    if close is None:
        raise ValueError(pick(L("大盘条件需要股票池指数的行情，请重新打开选股页（面板缓存是旧版本）",
                                "Market conditions need the index prices; reopen the selection page")))
    cal = panel.calendar
    first = cal.searchsorted(pd.Timestamp(start)) if start is not None else 0
    return pd.Series(sel_market_cash(spec, close.reindex(cal).to_numpy(dtype=float), first), index=cal)




def drawdown_stop_threshold(spec: dict) -> float:
    ds = (spec or {}).get("drawdown_stop")
    if isinstance(ds, (int, float)):
        return float(ds) / 100.0
    if isinstance(ds, dict):
        return float(ds.get("max_drawdown", 0)) / 100.0
    return 0.0


def drawdown_recovery_hit(panel, spec: dict) -> dict[pd.Timestamp, bool]:
    close = getattr(panel, "index_close", None)
    if close is None:
        raise ValueError(pick(L("回撤停手需要股票池指数的行情，请重新打开选股页（面板缓存是旧版本）",
                                "Drawdown stop-loss needs the index prices; reopen the selection page")))
    hit = sel_recovery_hit(spec, close.to_numpy())
    return dict(zip(panel.calendar, hit.astype(bool)))

def market_errors(spec: dict, lang: str = "zh") -> list[str]:
    """大盘条件的格式问题（只能用收盘价算的指标、不能用持仓收益）；没有问题返回空列表"""
    market = spec.get("market")
    if not market:
        return []
    from ..rules import validate
    if not isinstance(market, dict) or not all(isinstance(market.get(s) or {}, dict) for s in ("sell", "buy")):
        return ["market: format"]
    sell, buy = market.get("sell") or {}, market.get("buy") or {}
    if sell.get("conditions"):
        errors = validate({"buy": sell, "sell": buy}, lang)
    elif uses_drawdown_stop(spec) and buy.get("conditions"):
        errors = validate({"buy": buy, "sell": {"conditions": []}}, lang)
    else:
        errors = ["market: no sell conditions"]
    for block in (sell, buy):
        for c in block.get("conditions") or []:
            for s in (c.get("left") or {}, c.get("right") or {}):
                if "value" not in s and s.get("ind") not in MARKET_INDS:
                    errors.append(f"market: {s.get('ind')}")
    return errors


def rebalance_horizon(rule) -> int:
    """IC 加权时用的持有期：与调仓间隔一致"""
    return {"monthly": 20, "weekly": 5}.get(rule, None) or int(rule)


WARMUP_DAYS = 400          # 面板在回测开始前多取的自然日数：预热因子（最长回看 120 个交易日）与 IC 加权的回看期
IC_LOOKBACK_COVERED = 252  # WARMUP_DAYS 容得下的 IC 回看期（交易日），更长的另外加


def panel_warmup_days(spec: dict) -> int:
    """
    面板要在回测开始前多取多少个自然日（约 240 个交易日 / 年）：
    机器学习还要容下训练窗口和目标的 h+1 天延迟；IC / ICIR 加权的回看期超过 252 时补上超出的部分
    （≤ 252 时仍为 400，原有结果不变）
    """
    weighting = spec.get("weighting")
    if weighting in ("ic", "icir"):
        extra = int(spec.get("ic_lookback", 252)) - IC_LOOKBACK_COVERED
        return WARMUP_DAYS + max(0, int(extra * 365 / 240))
    if weighting != "ml":
        return WARMUP_DAYS
    from .ml import config
    h = rebalance_horizon(spec.get("rebalance", "monthly"))
    return WARMUP_DAYS + int((config(spec)["window"] + h + 1) * 365 / 240)


def ic_history_short(calendar: pd.DatetimeIndex, spec: dict, dates) -> tuple[int, int]:
    """
    IC / ICIR 加权：面板开头的数据不够时，有几个调仓日的回看历史比设定短，
    以及其中最短的一个用到几个已知 IC（IC[d] 要到 d+1+h 日才知道）。不受影响时返回 (0, 0)
    已知 IC 达到回看期的 90% 就不算短（panel_warmup_days 按自然日折算，本来就差几天）
    """
    if spec.get("weighting") not in ("ic", "icir") or not len(calendar):
        return 0, 0
    lookback = int(spec.get("ic_lookback", 252))
    h = rebalance_horizon(spec.get("rebalance", "monthly"))
    known = calendar.searchsorted(pd.DatetimeIndex(dates)) - h - 1
    known = known[known < 0.9 * lookback]
    if not len(known):
        return 0, 0
    return len(known), max(0, int(known.min()))


WEIGHTING = {"manual": L("手动权重", "Manual weights"), "ic": L("按 IC 加权", "IC-weighted"),
             "icir": L("按 ICIR 加权", "ICIR-weighted"), "ml": L("机器学习", "Machine learning")}


@dataclass
class Schedule:
    picks: dict                     # 调仓日 -> [代码]（按得分从高到低）
    scores: dict                    # 调仓日 -> {代码: 得分}
    skipped: list = field(default_factory=list)   # 可选股票不足而跳过的调仓日
    ml: dict | None = None          # 机器学习合成：训练信息与样本外 IC（ml.ml_scores / ml.summary）
    candidates: dict = field(default_factory=dict)  # 调仓日 -> [(代码, 得分)]（含缓冲区或排名优先替补）


def effective_filters(panel, spec: dict) -> dict:
    """选股条件补上默认值（股票、可转债的默认值不同）"""
    if getattr(panel, "kind", "stock") == "cb":
        from ..bonds.panel import cb_filters
        return cb_filters(spec.get("filters"))
    return {**DEFAULT_FILTERS, **(spec.get("filters") or {})}


def keep_top_n(spec: dict) -> int:
    """调仓保留名次 M（缓冲区：前 N 名买入，跌出前 M 名才卖出；未设置或 M <= N 时等于 top_n）"""
    top_n = int(spec.get("top_n") or 10)
    keep = spec.get("keep_n")
    return max(top_n, int(keep)) if keep not in (None, "", 0) else top_n


def uses_buffer(spec: dict) -> bool:
    """是否启用了调仓缓冲区（keep_n > top_n）"""
    return keep_top_n(spec) > int(spec.get("top_n") or 10)


def allocation_mode(spec: dict) -> str:
    """资金分配方式：'equal'（等权，默认）或 'rank'（排名优先）"""
    return "rank" if spec.get("allocation") == "rank" else "equal"


def max_single_pct_of(spec: dict) -> float | None:
    """单只仓位上限（%）；未设置或为 0 时返回 None（自动计算）"""
    v = spec.get("max_single_pct")
    return float(v) if v not in (None, "", 0) else None


def effective_max_single_pct(position_pct: float, top_n: int, max_single_pct=None) -> float:
    """单只仓位上限（%）：显式设置则夹紧到 [0, position_pct]；否则 top_n<=1 取 position_pct，其余取 min(position_pct/2, 2×等权)"""
    pos = float(position_pct)
    if max_single_pct not in (None, "", 0):
        return min(pos, max(0.0, float(max_single_pct)))
    n = int(top_n)
    if n <= 1:
        return pos
    equal_pct = pos / n
    return min(pos / 2.0, equal_pct * 2.0)


def _plan_rank_buys(
    total_value: float,
    avail_cash: float,
    position_pct: float,
    top_n: int,
    max_single_pct,
    lot_size: int,
    cash_buffer: float,
    kept_items: list[dict],
    candidates: list[dict],
    top_up: bool = False,
) -> tuple[list[tuple[str, float, float]], list[tuple[str, dict]]]:
    """
    排名优先两轮分配（回测下单与模拟盘待执行信号共用）：
    1. 按排名依次各买 1 手，受总仓位、可用现金和单只上限约束，买不起或超上限则顺延替补；
    2. 剩余资金每次补离等权目标（总资产 × 仓位 ÷ top_n）最远且能买 1 手的新买标的（定投时含可买保留股）。
    kept_items: [{"name": str, "value": float, "price": float, "can_buy": bool}]
    candidates: [{"name": str, "price": float, "can_buy": bool}]（按得分从高到低，已排除保留股）
    返回 ([(name, raw_shares, price)], [(log_key, kwargs)])
    """
    n = max(1, int(top_n))
    invest_budget = max(0.0, float(total_value)) * (float(position_pct) / 100.0)
    equal_target = invest_budget / n
    single_cap = max(0.0, float(total_value)) * (effective_max_single_pct(position_pct, n, max_single_pct) / 100.0)
    rem_cash = max(0.0, float(avail_cash))
    rem_budget = max(0.0, invest_budget - sum(float(x["value"]) for x in kept_items))
    slots_needed = max(0, n - len(kept_items))

    events: list[tuple[str, dict]] = []
    picked: list[dict] = []

    # 第一轮：按排名优先各买 1 手
    for rank_idx, cand in enumerate(candidates):
        if len(picked) >= slots_needed:
            break
        name = cand["name"]
        price = float(cand["price"])
        if not cand.get("can_buy", True):
            if rank_idx < n:
                events.append(("sel.buy_blocked", {"name": name}))
            continue
        lot_cost = price * lot_size
        if lot_cost <= 0:
            continue
        if lot_cost > single_cap:
            if rank_idx < n:
                events.append(("sel.rank_skip_cap", {"name": name, "cost": lot_cost, "cap": single_cap}))
            continue
        if lot_cost * (1.0 + cash_buffer) > rem_cash or lot_cost > rem_budget:
            if rank_idx < n:
                events.append(("sel.rank_skip_cash", {"name": name, "cost": lot_cost}))
            continue
        rem_cash -= lot_cost * (1.0 + cash_buffer)
        rem_budget -= lot_cost
        picked.append({"name": name, "price": price, "lots": 1, "value": lot_cost, "can_buy": True})

    # 第二轮：余额向等权目标补齐，每次挑缺口最大者补 1 手
    pool = list(picked)
    if top_up:
        for k in kept_items:
            if k.get("can_buy", True):
                pool.append({"name": k["name"], "price": float(k["price"]), "lots": 0,
                             "value": float(k["value"]), "can_buy": True})

    while pool:
        best_item = None
        best_gap = 0.0
        for item in pool:
            gap = equal_target - item["value"]
            if gap <= 0:
                continue
            lot_cost = item["price"] * lot_size
            if lot_cost <= 0:
                continue
            if item["value"] + lot_cost > equal_target:
                continue
            if item["value"] + lot_cost > single_cap:
                continue
            if lot_cost * (1.0 + cash_buffer) > rem_cash or lot_cost > rem_budget:
                continue
            if gap > best_gap:
                best_gap = gap
                best_item = item
        if best_item is None:
            break
        lot_cost = best_item["price"] * lot_size
        best_item["lots"] += 1
        best_item["value"] += lot_cost
        rem_cash -= lot_cost * (1.0 + cash_buffer)
        rem_budget -= lot_cost

    orders = [(item["name"], float(item["lots"] * lot_size), item["price"]) for item in pool if item["lots"] > 0]
    return orders, events


FIN_EXEMPT_RISK = ("max_debt_ratio", "min_current_ratio")
FIN_INDUSTRY_NAMES = frozenset({
    "银行", "非银金融", "证券", "保险", "金融", "金融业", "多元金融",
    "货币金融服务", "资本市场服务", "保险业", "其他金融业",
})


def industry_short(s: str) -> str:
    """证监会行业简称（去掉开头的门类字母与两位代码，如 J66货币金融服务 -> 货币金融服务）"""
    s = str(s or "").strip()
    return s[3:] if s[:1].isalpha() and s[1:3].isdigit() else (s or "—")


def is_financial_industry(ind: pd.Series) -> pd.Series:
    """是否为证监会 J 门类金融业（银行、券商、保险、多元金融等）"""
    s = ind.fillna("").astype(str).str.strip()
    short = s.map(lambda x: x[3:] if x[:1].isalpha() and x[1:3].isdigit() else x)
    return s.str.match(r"^J\d") | short.isin(FIN_INDUSTRY_NAMES)


def industry_filter_of(filters: dict | None) -> tuple[str, list[str]] | None:
    """解析行业筛选设置：返回 (mode: 'exclude' | 'include', 行业列表)；未启用返回 None"""
    ind = (filters or {}).get("industry")
    if not isinstance(ind, dict):
        return None
    mode = "include" if ind.get("mode") == "include" else "exclude"
    items = []
    for x in ind.get("items") or ():
        v = str(x).strip()
        if v and v not in items:
            items.append(v)
    return (mode, items) if items else None


def active_factor_filters(filters: dict | None) -> list[dict]:
    """解析实际生效的因子区间筛选列表（至少设置了 min 或 max 之一）"""
    out = []
    for it in (filters or {}).get("factor_filters") or ():
        if not isinstance(it, dict) or not it.get("key"):
            continue
        lo_raw, hi_raw = it.get("min"), it.get("max")
        lo = float(lo_raw) if lo_raw not in (None, "") else None
        hi = float(hi_raw) if hi_raw not in (None, "") else None
        if lo is None and hi is None:
            continue
        mode = "value" if it.get("mode") == "value" else "pct"
        scope = "industry" if mode == "pct" and it.get("scope") == "industry" else "pool"
        out.append({"key": str(it["key"]), "mode": mode, "scope": scope, "min": lo, "max": hi})
    return out


def all_factor_keys(spec: dict) -> list[str]:
    """选股打分与因子过滤共同用到的全部因子键（保序去重）"""
    keys = []
    for f in spec.get("factors") or ():
        if isinstance(f, dict) and f.get("key") and f["key"] not in keys:
            keys.append(f["key"])
    for ff in active_factor_filters(spec.get("filters")):
        if ff["key"] not in keys:
            keys.append(ff["key"])
    return keys


def uses_stock_filters(spec: dict) -> list[str]:
    """设了值的股票价格/市值筛选条件（可转债池忽略）"""
    if spec.get("universe") == "cb":
        return []
    from .panel import STOCK_FILTERS
    flt = spec.get("filters") or {}
    return [k for k in STOCK_FILTERS if flt.get(k) not in (None, "")]


def uses_mcap_filters(spec: dict) -> list[str]:
    """设了值的股票市值筛选条件（需要财务数据中的总股本计算 mcap）"""
    if spec.get("universe") == "cb":
        return []
    from .panel import STOCK_FILTERS
    flt = spec.get("filters") or {}
    return [k for k, m in STOCK_FILTERS.items() if m.get("requires_fin") and flt.get(k) not in (None, "")]


def uses_risk_filters(spec: dict) -> list[str]:
    """设了值的排雷条件"""
    if spec.get("universe") == "cb":
        return []
    from .panel import RISK_FILTERS
    flt = spec.get("filters") or {}
    return [k for k in RISK_FILTERS if flt.get(k) not in (None, "")]


def uses_risk_exempt_fin(spec: dict) -> bool:
    """是否启用了金融行业豁免负债率与流动比率限制"""
    if spec.get("universe") == "cb":
        return False
    flt = spec.get("filters") or {}
    return bool(flt.get("risk_exempt_fin")) and any(flt.get(k) not in (None, "") for k in FIN_EXEMPT_RISK)


def uses_factor_filters(spec: dict) -> list[dict]:
    """设了值的因子区间筛选条件"""
    return active_factor_filters(spec.get("filters"))


def uses_industry_filter(spec: dict) -> bool:
    """选股过滤是否依赖行业分类（行业排除/限定、金融业排雷豁免、同行业内因子百分位）"""
    if spec.get("universe") == "cb":
        return False
    flt = spec.get("filters") or {}
    return (bool(industry_filter_of(flt))
            or uses_risk_exempt_fin(spec)
            or any(ff["mode"] == "pct" and ff["scope"] == "industry" for ff in active_factor_filters(flt)))


def uses_ext_filters(spec: dict) -> bool:
    """是否使用了 3.7 扩展过滤能力（行业筛选、金融业排雷豁免、因子区间过滤）"""
    flt = spec.get("filters") or {}
    return ((spec.get("universe") != "cb" and (bool(industry_filter_of(flt)) or uses_risk_exempt_fin(spec)))
            or bool(active_factor_filters(flt)))


def needs_fin(spec: dict) -> bool:
    """选股策略是否需要财务数据：用到财务因子（含因子过滤）、市值中性化或市值筛选条件"""
    if spec.get("universe") == "cb":
        return False
    return (any(F.FACTORS.get(k, {}).get("requires_fin") for k in all_factor_keys(spec))
            or bool((spec.get("neutralize") or {}).get("size"))
            or bool(uses_mcap_filters(spec)))


def needs_risk(spec: dict) -> bool:
    """选股策略要不要排雷数据：用到排雷因子（含自定义因子与因子过滤）或设了排雷条件"""
    if spec.get("universe") == "cb":
        return False
    return (bool(uses_risk_filters(spec))
            or any(F.FACTORS.get(k, {}).get("requires_risk") for k in all_factor_keys(spec)))


def needs_div_factors(spec: dict) -> bool:
    """打分或因子过滤中是否用到了分红类因子"""
    if spec.get("universe") == "cb":
        return False
    return any(F.FACTORS.get(k, {}).get("requires_div") for k in all_factor_keys(spec))


def needs_div(spec: dict) -> bool:
    """选股策略是否需要分红数据：按现金分红计算或用到分红类因子"""
    return spec.get("universe") != "cb" and (spec.get("dividend") == "cash" or needs_div_factors(spec))


def needs_industry(spec: dict) -> bool:
    """选股策略是否需要行业分类数据：行业中性化或行业相关筛选"""
    return spec.get("universe") != "cb" and (
        bool((spec.get("neutralize") or {}).get("industry")) or uses_industry_filter(spec))


def _freeze(obj):
    if isinstance(obj, dict):
        return tuple(sorted((k, _freeze(v)) for k, v in obj.items()))
    if isinstance(obj, (list, tuple)):
        return tuple(_freeze(x) for x in obj)
    if isinstance(obj, set):
        return tuple(sorted(_freeze(x) for x in obj))
    return obj


def apply_stock_filters(panel, mask: pd.DataFrame, filters: dict) -> pd.DataFrame:
    """在基础可选范围 mask 上应用股票的股价上限与市值排名/百分位过滤（仅按当天基础可选范围内的股票排名）"""
    if getattr(panel, "kind", "stock") != "stock":
        return mask
    from .panel import STOCK_FILTERS
    has_mcap_flt = any(filters.get(k) not in (None, "") for k, m in STOCK_FILTERS.items() if m.get("requires_fin"))
    if has_mcap_flt:
        if not getattr(panel, "has_fin", False) or "mcap" not in panel.fields:
            raise ValueError(pick(L("用到了市值筛选条件，需要先在「数据」标签页下载财务数据",
                                    "Market-cap filters need the financial data; download it on the Data tab first")))
        mcap = panel["mcap"].where(mask)
        r_min, r_max = filters.get("mcap_rank_min"), filters.get("mcap_rank_max")
        if r_min not in (None, "") or r_max not in (None, ""):
            rk = mcap.rank(axis=1, ascending=False, method="min")
            if r_min not in (None, ""):
                mask = mask & (rk >= float(r_min)).fillna(False)
            if r_max not in (None, ""):
                mask = mask & (rk <= float(r_max)).fillna(False)
        min_pct = filters.get("min_mcap_pct")
        if min_pct not in (None, "") and float(min_pct) > 0:
            pct_rk = mcap.rank(axis=1, ascending=True, pct=True) * 100.0
            mask = mask & (pct_rk > float(min_pct)).fillna(False)
    max_p = filters.get("max_price")
    if max_p not in (None, ""):
        mask = mask & (panel["raw_close"] <= float(max_p)).fillna(False)
    return mask


def apply_industry_filter(panel, mask: pd.DataFrame, filters: dict) -> pd.DataFrame:
    """在股票池上应用行业排除 / 仅限指定行业筛选"""
    if getattr(panel, "kind", "stock") != "stock":
        return mask
    ind_flt = industry_filter_of(filters)
    if ind_flt is None:
        return mask
    if panel.industry.dropna().empty:
        raise ValueError(pick(L("用到了行业筛选条件，需要先在「数据」标签页更新行业分类",
                                "Industry filters require industry classification data; update it on the Data tab first")))
    mode, items = ind_flt
    ind = panel.industry.reindex(panel.codes)
    keep = ind.isin(items) if mode == "include" else ~ind.isin(items)
    return mask & keep.to_numpy(dtype=bool)[None, :]


def _cross_pct(df: pd.DataFrame) -> pd.DataFrame:
    """按日计算对称经验百分位 (rank - 0.5) / N × 100，使得 [10, 90] 精确剔除首尾各 10%"""
    rk = df.rank(axis=1, ascending=True, method="average")
    cnt = df.notna().sum(axis=1).replace(0, np.nan)
    return rk.sub(0.5).div(cnt, axis=0) * 100.0


def _cross_pct_by_industry(df: pd.DataFrame, industry: pd.Series) -> pd.DataFrame:
    """按日在同行业内计算对称经验百分位"""
    ind = industry.reindex(df.columns).fillna("未分类").astype(str)
    ind = ind.where(ind.str.strip() != "", "未分类")
    out = pd.DataFrame(np.nan, index=df.index, columns=df.columns)
    for _, cols in ind.groupby(ind).groups.items():
        out[cols] = _cross_pct(df[cols])
    return out


def apply_factor_filters(panel, mask: pd.DataFrame, filters: dict) -> pd.DataFrame:
    """按顺序应用因子数值区间或截面百分位区间过滤（支持内置因子与自定义因子）"""
    ffs = active_factor_filters(filters)
    if not ffs:
        return mask
    is_stock = getattr(panel, "kind", "stock") == "stock"
    for ff in ffs:
        key = ff["key"]
        meta = F.FACTORS.get(key) or {}
        if is_stock:
            if meta.get("requires_fin") and not getattr(panel, "has_fin", False):
                raise ValueError(pick(L("因子筛选条件用到了财务数据，需要先在「数据」标签页下载财务数据",
                                        "Factor filters require financial data; download it on the Data tab first")))
            if meta.get("requires_risk") and not getattr(panel, "has_risk", False):
                raise ValueError(pick(L("因子筛选条件用到了排雷数据，需要先在「数据」标签页下载排雷数据",
                                        "Factor filters require risk data; download it on the Data tab first")))
            if meta.get("requires_div") and not getattr(panel, "div_codes", None):
                raise ValueError(pick(L("因子筛选条件用到了分红数据，需要先在「数据」标签页下载分红数据",
                                        "Factor filters require dividend data; download it on the Data tab first")))
        raw = F.compute(panel, key).where(mask)
        if ff["mode"] == "value":
            vals = raw
        elif ff["scope"] == "industry" and is_stock:
            if panel.industry.dropna().empty:
                raise ValueError(pick(L("用到了同行业内百分位筛选，需要先在「数据」标签页更新行业分类",
                                        "Within-industry percentile filters require industry classification data; "
                                        "update it on the Data tab first")))
            vals = _cross_pct_by_industry(raw, panel.industry)
        else:
            vals = _cross_pct(raw)
        cond = vals.notna()
        if ff["min"] is not None:
            cond = cond & (vals >= ff["min"])
        if ff["max"] is not None:
            cond = cond & (vals <= ff["max"])
        mask = mask & cond
    return mask


def eligible_mask(panel, filters: dict) -> pd.DataFrame:
    """可选范围：成分股、正常交易、非 ST、上市天数，加上品种自己的条件、行业、排雷与因子区间条件"""
    mask = panel.eligible(bool(filters.get("exclude_st")), int(filters.get("min_list_days") or 0))
    mask = apply_stock_filters(panel, mask, filters)
    mask = apply_industry_filter(panel, mask, filters)
    from .panel import RISK_FILTERS
    extra = getattr(panel, "extra_filters", None) or {}
    is_stock = getattr(panel, "kind", "stock") == "stock"
    lacking = [k for k in RISK_FILTERS if filters.get(k) not in (None, "") and k not in extra]
    if lacking and is_stock:   # 不能当作「不限」悄悄跳过
        raise ValueError(pick(L("用到了排雷条件，需要先在「数据」标签页下载排雷数据",
                                "Risk screens need the risk data; download it on the Data tab first")))
    exempt_fin = (is_stock and bool(filters.get("risk_exempt_fin"))
                  and any(filters.get(k) not in (None, "") for k in FIN_EXEMPT_RISK))
    fin_cols = None
    if exempt_fin:
        if panel.industry.dropna().empty:
            raise ValueError(pick(L("启用了金融行业排雷豁免，需要先在「数据」标签页更新行业分类",
                                    "Financial-sector exemption requires industry classification data; "
                                    "update it on the Data tab first")))
        fin_cols = is_financial_industry(panel.industry.reindex(panel.codes)).to_numpy(dtype=bool)[None, :]
    for k, fn in extra.items():
        v = filters.get(k)
        if v is not None and v != "":
            cond = fn(panel, float(v)).fillna(False).astype(bool)
            if fin_cols is not None and k in FIN_EXEMPT_RISK:
                cond = cond | fin_cols
            mask = mask & cond
    mask = apply_factor_filters(panel, mask, filters)
    return mask


def build_schedule(panel, spec: dict, start=None, next_days=None, cache: dict | None = None) -> Schedule:
    """
    start：从这天起才调仓（之前的数据只用来预热因子，如 60 日波动率）
    next_days：数据之后的未来交易日（模拟盘用）。没有它时，数据的最后一天总会被当成"月末/周末"；
               有了它才能正确判断"今天是不是本月最后一个交易日"
    cache：同一面板上反复选股时共用（参数优化），因子只算一次
    """
    filters = effective_filters(panel, spec)
    fkey = ("filters", _freeze(filters))
    sub = cache.setdefault(fkey, {}) if cache is not None else {}
    if "mask" not in sub:
        sub["mask"] = eligible_mask(panel, filters)
    mask = sub["mask"]
    horizon = rebalance_horizon(spec.get("rebalance", "monthly"))
    top_n = int(spec["top_n"])
    picks, scores, skipped = {}, {}, []
    cal = panel.calendar
    if next_days is not None and len(next_days):
        cal = cal.union(pd.DatetimeIndex(next_days)[pd.DatetimeIndex(next_days) > cal[-1]])
    dates = rebalance_dates(cal, spec.get("rebalance", "monthly"), spec.get("phase", 0))
    edges, to_cash = month_edges(cal, skip_months(spec))
    dates = dates.union(edges)
    dates = dates[dates <= panel.calendar[-1]]
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    cash = market_cash(panel, spec, start)
    if cash is not None:            # 加上空仓 / 恢复的日子；空仓期间的其他调仓日去掉
        flips = cash.index[cash.to_numpy() != np.r_[False, cash.to_numpy()[:-1]]]
        dates = dates.union(flips)
        dates = dates[~cash.reindex(dates).to_numpy(dtype=bool) | dates.isin(flips)]
    ml_info = None
    if spec.get("weighting") == "ml":
        from . import ml
        score, info = ml.ml_scores(panel, spec, mask, dates, horizon, cache=sub)
        ic = ml.oos_ic(panel, spec, mask, score, horizon, info["fallback"], cache=sub)
        ml_info = {**info, "ic": ic, "summary": ml.summary(info, ic)}
    else:
        score = F.composite(panel, spec["factors"], mask, weighting=spec.get("weighting", "manual"),
                            neutral=spec.get("neutralize"), horizon=horizon,
                            lookback=int(spec.get("ic_lookback", 252)), cache=sub)
    keep_n = keep_top_n(spec)
    is_rank = allocation_mode(spec) == "rank"
    cand_n = max(keep_n, top_n + RANK_BACKUP_EXTRA) if is_rank else keep_n
    prev_picks = set()
    candidates = {}
    for d in dates:
        if d in to_cash or (cash is not None and cash[d]):
            picks[d] = []
            prev_picks = set()
            continue
        row = score.loc[d].dropna()
        if len(row) < top_n:
            skipped.append(d)
            continue
        ordered = row.sort_values(ascending=False)
        if cand_n > top_n:
            candidates[d] = list(ordered.head(cand_n).items())
        if keep_n > top_n:
            pool = list(ordered.head(keep_n).index)
            if prev_picks:
                kept = [c for c in pool if c in prev_picks][:top_n]
                new = [c for c in pool if c not in prev_picks][:top_n - len(kept)]
                rank_pos = {c: i for i, c in enumerate(pool)}
                chosen = sorted(kept + new, key=lambda c: rank_pos[c])
                best = row.loc[chosen]
            else:
                best = ordered.head(top_n)
        else:
            best = ordered.head(top_n)
        picks[d] = list(best.index)
        scores[d] = best.to_dict()
        prev_picks = set(picks[d])
    return Schedule(picks=picks, scores=scores, skipped=skipped, ml=ml_info, candidates=candidates)


def pick_details(panel, spec: dict, date, codes: list[str], cache: dict | None = None) -> dict:
    """
    某个调仓日入选股票的各因子（选股结果里「为什么入选」）：{代码: {因子: (原始值, 标准分)}}。
    标准分与选股时一致（当天可选范围内去极值、标准化、按设置中性化），方向未调整；
    cache：同一次回测结果里多次查看时共用，每个因子只算一次
    """
    cache = {} if cache is None else cache
    if "mask" not in cache:
        cache["mask"] = eligible_mask(panel, effective_filters(panel, spec))
    d = pd.Timestamp(date)
    out = {c: {} for c in codes}
    for f in spec["factors"]:
        key = f["key"]
        if key not in cache:
            cache[key] = (F.compute(panel, key), F.factor_zscores(panel, key, cache["mask"], spec.get("neutralize")))
        raw, z = (x.loc[d].reindex(codes) for x in cache[key])
        for c in codes:
            out[c][key] = (float(raw[c]), float(z[c]))
    return out


# ---------------- Backtrader ----------------
class SelectionFeed(bt.feeds.PandasData):
    # ratio = 不复权价 / 后复权价；exit = 当天开盘必须卖出；delist = 退市结算（0 无，1 按 0 计价，2 按最后价格折现）
    lines = ("can_buy", "can_sell", "ratio", "exit", "delist")
    params = (("can_buy", "can_buy"), ("can_sell", "can_sell"), ("ratio", "ratio"), ("exit", "exit"),
              ("delist", "delist"),
              ("openinterest", -1), ("datetime", None), ("dtnums", None))

    def preload(self):
        """
        整列一次性写入行缓冲（结果与逐行 _load 相同）。
        PandasData 逐格 iloc 读取，几百只股票 × 几年时占回测总时间的八成以上
        """
        df = self.p.dataname
        n = len(df)
        dtnums = self.p.dtnums if self.p.dtnums is not None else \
            [bt.date2num(t.to_pydatetime()) for t in df.index]
        for alias in self.getlinealiases():
            line = getattr(self.lines, alias)
            if alias == "datetime":
                line.array.extend(dtnums)
                continue
            col = self._colmapping[alias]
            line.array.extend(df.iloc[:, col].to_numpy(dtype=float) if col is not None else [float("nan")] * n)
        self._idx = n - 1
        self.home()

    # 每根 K 线 Backtrader 都要给所有行（含 can_buy 等）设置 tick_xxx，几百只股票时很慢；
    # 券商撮合只用到开高低收，只维护这几个
    def _tick_nullify(self):
        self.tick_open = self.tick_high = self.tick_low = self.tick_close = self.tick_volume = None
        self.tick_last = None

    def _tick_fill(self, force=False):
        if force or self.tick_close is None:
            lines = self.lines
            self.tick_open, self.tick_high, self.tick_low = lines.open[0], lines.high[0], lines.low[0]
            self.tick_close, self.tick_volume = lines.close[0], lines.volume[0]
            self.tick_last = self.tick_close


class SelectionStrategy(bt.Strategy):
    params = (("schedule", None), ("position_pct", 95), ("lot_size", 100), ("cash_buffer", 0.01),
              ("allocation", "equal"), ("max_single_pct", None), ("keep_n", 0),
              ("dividends", None),        # 现金分红模式：{日期: [(代码, 每股现金, 每股送股, 每股转增)]}
              ("exit_next", ()),          # 下一个开盘必须卖出的代码（模拟盘的明日信号）
              ("contributions", None),    # 定投：{日期: 追加金额}
              ("top_up", False),          # 定投模式开关（含刚开户尚未跨月已有设定追加金额的情况）
              ("top_n", 10),
              ("max_drawdown", 0.0),      # 回撤停手阈值（小数，如 0.15 = 15%，0 为不启用）
              ("recovery_hit", None),     # 大盘恢复命中日历字典 {pd.Timestamp: bool}
              ("cash_yield", 0.0),        # 闲置现金年化收益率（小数；0 = 不计息）
              ("start", None))            # 回测起点（pd.Timestamp）：之前是预热期，不计息

    def __init__(self):
        self.by_name = {d._name: d for d in self.datas}
        self.target = None             # 下一个开盘要执行的名单
        self.target_cands = None       # 排名优先模式：候选买入代码（按得分从高到低，已排除保留股）
        self.retry_sell = set()        # 卖不出、待重试的持仓
        # 买入时的真实股数。持有期间分红会改变后复权因子，若按当前因子折算，分红会变成"多出来的股票"；
        # 实际账户里股数不变、分红是现金，所以持仓和卖出都用买入时的股数（市值/成交额仍包含分红）
        self.raw_shares = {}
        self.order_records, self.trade_records, self.logs = [], [], []
        self.picks = self.p.schedule.picks
        self.candidates = getattr(self.p.schedule, "candidates", None) or {}
        self.div_events = {dte: [(self.by_name[c], *v) for c, *v in evs if c in self.by_name]
                           for dte, evs in (self.p.dividends or {}).items()}
        self.buy_date = {}             # 持仓的买入日期（算红利税的持股期限）
        self.div_taxable = {}          # 持有期间累计的应税分红所得（卖出时按持股期限扣税）
        self.div_cash = self.div_tax = 0.0
        self.div_applied = set()       # (代码, 日期)：实际碰上了的除权除息
        self.flows = dict(self.p.contributions or {})
        self.top_up = bool(self.flows) or bool(self.p.top_up)  # 定投：调仓日把现金补到继续入选的持仓上
        self.contributed = 0.0
        self.new_cash = 0.0            # 本次开盘前刚到账的追加资金（还没算进 getvalue()）
        self.max_drawdown = float(self.p.max_drawdown or 0.0)
        self.recovery_hit = self.p.recovery_hit or {}
        self.peak_val = 0.0
        self.dd_stopped = False
        self.cash_day = None           # 闲置现金利息算到哪一天
        self.cash_interest = 0.0

    def log(self, key, **kw):
        self.logs.append((self.datas[0].datetime.datetime(0), key, kw))

    def next(self):
        d = pd.Timestamp(self.datas[0].datetime.date(0))
        val = self.broker.getvalue()

        if self.max_drawdown > 0:
            if self.peak_val <= 0:
                self.peak_val = val
            elif val > self.peak_val and not self.dd_stopped:
                self.peak_val = val

            dd = (self.peak_val - val) / self.peak_val if self.peak_val > 0 else 0.0

            if not self.dd_stopped:
                if dd >= self.max_drawdown:
                    self.dd_stopped = True
                    self.target = []
                    self.target_cands = None
                    self.log("sel.dd_stop", dd=f"{dd * 100:.1f}%", peak=f"{self.peak_val:,.2f}", val=f"{val:,.2f}")
                    return
            else:
                if self.recovery_hit.get(d, False):
                    self.dd_stopped = False
                    self.peak_val = val
                    self.log("sel.dd_resume", date=str(d.date()), val=f"{val:,.2f}")

        if not self.dd_stopped and d in self.picks:
            if self.p.allocation == "rank" and self.picks[d]:
                top_n = int(self.p.top_n)
                cands = self.candidates.get(d) or [(c, 0.0) for c in self.picks[d]]
                keep_limit = max(top_n, int(self.p.keep_n or 0))
                held_codes = {x._name for x in self._held() - self.retry_sell}
                keep_pool = [c for c, _ in cands[:keep_limit]]
                kept = [c for c in keep_pool if c in held_codes][:top_n]
                kept_set = set(kept)
                self.target = kept
                self.target_cands = [c for c, _ in cands if c not in kept_set]
                return
            self.target_cands = None
            if self.max_drawdown > 0 and d in self.candidates and self.picks[d]:
                top_n = int(self.p.top_n)
                cands = self.candidates[d]
                pool = [c for c, _ in cands]
                held_codes = {x._name for x in self._held() - self.retry_sell}
                kept = [c for c in pool if c in held_codes][:top_n]
                new = [c for c in pool if c not in held_codes][:top_n - len(kept)]
                rank_pos = {c: i for i, c in enumerate(pool)}
                chosen = sorted(kept + new, key=lambda c: rank_pos[c])
                score_map = dict(cands)
                self.picks[d] = chosen
                self.p.schedule.scores[d] = {c: float(score_map[c]) for c in chosen}
            self.target = self.picks[d]

    def _held(self):
        return {d for d in self.datas if self.getposition(d).size > 0}

    def _dividends(self):
        """除权除息日开盘前：按前一天收盘的持股派发现金、增加送转的股数（行情已是只按送转复权的价格）"""
        today = pd.Timestamp(self.datas[0].datetime.date(0))
        for d, cash, bonus, reserve in self.div_events.get(today, ()):
            if self.getposition(d).size <= 0 or d not in self.raw_shares:
                continue
            shares = self.raw_shares[d]
            self.div_applied.add((d._name, today))
            amount = shares * cash
            if amount > 0:
                self.broker.add_cash(amount)
                self.div_cash += amount
            self.div_taxable[d] = self.div_taxable.get(d, 0.0) + shares * (cash + bonus * 1.0)   # 送股按面值计税
            added = round(shares * (bonus + reserve))
            self.raw_shares[d] = shares + added
            self.log("sel.dividend", name=d._name, shares=shares, cash=f"{amount:,.2f}", added=added)

    def _settle_delisted(self):
        """退市日仍未卖出的持仓：不经过券商撮合，直接清掉持仓、按 0 或最后价格计入现金（不收手续费）"""
        from .panel import DELIST_ZERO
        for d in sorted(self._held(), key=lambda x: x._name):
            if d.delist[0] <= 0:
                continue
            pos = self.getposition(d)
            size, cost = pos.size, pos.price * pos.size
            zero = d.delist[0] == DELIST_ZERO
            value = 0.0 if zero else size * d.close[0]
            shares = self.raw_shares.pop(d, round(size / d.ratio[0]))
            raw_price = 0.0 if zero else d.close[0] * d.ratio[0]
            pos.set(0, 0.0)
            self.broker.add_cash(value)
            self.retry_sell.discard(d)
            self._dividend_tax(d)
            now = d.datetime.datetime(0)
            trade = next((t for t in reversed(self._trades[d][0]) if t.isopen), None)
            opened = bt.num2date(trade.dtopen) if trade else now
            bars = len(d) - trade.baropen if trade else 0
            comm = trade.commission if trade else 0.0
            self.order_records.append(dict(zip(ORDER_COLUMNS, (now, d._name, "sell", shares, raw_price, value, 0.0))))
            self.trade_records.append(dict(zip(TRADE_COLUMNS, (d._name, opened, now, bars, value - cost,
                                                               value - cost - comm))))
            if zero:
                self.log("sel.delist_zero", name=d._name)
            else:
                self.log("sel.delist_cash", name=d._name, price=f"{raw_price:.2f}")

    def _contribute(self):
        """
        到账日开盘前追加现金，当天开盘调仓就能用。不用 broker.add_cash：它要等这根 K 线撮合完才计入，
        当天的买入会因现金不足被拒；getvalue() 也是上一根收盘的缓存值，所以另记 new_cash 加进总资产
        """
        today = pd.Timestamp(self.datas[0].datetime.date(0))
        due = [k for k in self.flows if k <= today]
        amount = sum(self.flows.pop(k) for k in due)
        self.new_cash += amount
        if amount:
            self.broker.cash += amount
            self.contributed += amount
            self.log("log.contribution", cash=f"{amount:,.2f}")

    def _accrue_cash(self):
        """
        开盘前给上一收盘时的现金计上次以来（自然日）的利息，和定投一样直接加进 broker.cash（当天开盘就能用），
        也记进 new_cash（getvalue() 还是上一收盘的缓存值）。预热期不计息
        """
        today = self.datas[0].datetime.date(0)
        if self.p.start is not None and pd.Timestamp(today) < self.p.start:
            return
        last, self.cash_day = self.cash_day, today
        if last is None:
            return
        amount = max(self.broker.getcash(), 0.0) * ((1 + self.p.cash_yield) ** ((today - last).days / 365) - 1)
        if amount > 0:
            self.broker.cash += amount
            self.new_cash += amount
            self.cash_interest += amount

    def next_open(self):
        self.new_cash = 0.0            # 最后一笔到账后 flows 为空、不再调用 _contribute，这里先清零
        if self.p.cash_yield:
            self._accrue_cash()
        if self.flows:
            self._contribute()
        if self.div_events:
            self._dividends()
        self._settle_delisted()
        closing = set()
        # 0. 必须卖出的（可转债强赎公告后、退市前）：卖不出的之后每天重试
        for d in sorted(self._held() - self.retry_sell, key=lambda x: x._name):
            if d.exit[0] > 0:
                if d.can_sell[0] > 0:
                    self.close(data=d)
                    closing.add(d)
                    self.log("sel.exit_sell", name=d._name)
                else:
                    self.retry_sell.add(d)
                    self.log("sel.sell_blocked", name=d._name)
        # 1. 重试之前卖不出的（按代码排序，保证每次重放的下单顺序一致）
        for d in sorted(self.retry_sell - closing, key=lambda x: x._name):
            if d.can_sell[0] > 0:
                self.close(data=d)
                self.retry_sell.discard(d)
                closing.add(d)
        if self.target is None:
            return
        cands_codes = self.target_cands
        self.target_cands = None
        target = [self.by_name[c] for c in self.target]
        self.target = None
        # 刚提交卖出的持仓在成交前仍显示为持有：排除掉，否则会被当作落选再卖一次（变成空头）
        held = self._held() - closing

        # 2. 卖出落选的持仓
        freed = 0.0
        for d in sorted(held - set(target), key=lambda x: x._name):
            if d in self.retry_sell:
                continue
            if d.can_sell[0] > 0:
                freed += self.getposition(d).size * d.open[0]
                self.close(data=d)
            else:
                self.retry_sell.add(d)
                self.log("sel.sell_blocked", name=d._name)

        if self.p.allocation == "rank":
            if not target and not cands_codes:
                return
            kept_items = [
                {"name": d._name, "value": self.getposition(d).size * d.open[0],
                 "price": d.open[0] * d.ratio[0], "can_buy": d.can_buy[0] > 0}
                for d in target if d in held and d not in closing
            ]
            cand_items = [
                {"name": d._name, "price": d.open[0] * d.ratio[0], "can_buy": d.can_buy[0] > 0}
                for c in (cands_codes or ())
                if (d := self.by_name.get(c)) is not None and d not in held and d not in closing
            ]
            total_val = self.broker.getvalue() + (self.new_cash if self.top_up else 0.0)
            avail_cash = self.broker.getcash() + freed
            orders, events = _plan_rank_buys(
                total_val, avail_cash, self.p.position_pct, self.p.top_n, self.p.max_single_pct,
                self.p.lot_size, self.p.cash_buffer, kept_items, cand_items, top_up=self.top_up,
            )
            for key, kwargs in events:
                self.log(key, **kwargs)
            for name, raw_shares, _ in orders:
                d = self.by_name[name]
                order = self.buy(data=d, size=raw_shares * d.ratio[0])
                if order is not None:
                    order.addinfo(lot_unit=self.p.lot_size * d.ratio[0])
            return

        if self.top_up:
            if target:                 # 空仓月份、大盘空仓：追加的钱留作现金，恢复持仓时一起买
                self._buy_to_target(target, held, freed)
            return
        # 3. 等额买入新入选的股票
        new = [d for d in target if d not in held]
        if not new:
            return
        per_name = self.broker.getvalue() * self.p.position_pct / 100 / len(target)
        cash = self.broker.getcash() + freed
        for d in new:
            if d.can_buy[0] <= 0:
                self.log("sel.buy_blocked", name=d._name)
                continue
            raw_price = d.open[0] * d.ratio[0]
            alloc = min(per_name, cash / (1 + self.p.cash_buffer))
            lots = int(alloc / (raw_price * (1 + self.p.cash_buffer)) / self.p.lot_size)
            if lots < 1:
                self.log("log.lot_too_big", name=d._name, cost=raw_price * self.p.lot_size)
                continue
            raw_shares = lots * self.p.lot_size
            order = self.buy(data=d, size=raw_shares * d.ratio[0])   # Backtrader 里用后复权价，数量相应换算
            if order is not None:
                order.addinfo(lot_unit=self.p.lot_size * d.ratio[0])
            cash -= raw_shares * raw_price * (1 + self.p.cash_buffer)

    def _buy_to_target(self, target, held, freed):
        """
        定投时的第 3 步：每只的目标市值 = 总资产 × 仓位 / 名单只数，新入选的和低于目标的持仓都买到目标；
        现金不够时各只按差额同比例缩小（与名单顺序无关）。超过目标的持仓不卖
        """
        per_name = (self.broker.getvalue() + self.new_cash) * self.p.position_pct / 100 / len(target)
        gaps = {}
        for d in target:
            if d in self.retry_sell:
                continue
            if d not in held and d.can_buy[0] <= 0:
                self.log("sel.buy_blocked", name=d._name)
                continue
            gap = per_name - (self.getposition(d).size * d.open[0] if d in held else 0.0)
            if gap > 0 and (d not in held or d.can_buy[0] > 0):
                gaps[d] = gap
        total = sum(gaps.values())
        if not total:
            return
        scale = min(1.0, (self.broker.getcash() + freed) / (1 + self.p.cash_buffer) / total)
        for d, gap in gaps.items():
            raw_price = d.open[0] * d.ratio[0]
            lots = int(gap * scale / (raw_price * (1 + self.p.cash_buffer)) / self.p.lot_size)
            if lots < 1:
                if d not in held:
                    self.log("log.lot_too_big", name=d._name, cost=raw_price * self.p.lot_size)
                continue
            order = self.buy(data=d, size=lots * self.p.lot_size * d.ratio[0])
            if order is not None:
                order.addinfo(lot_unit=self.p.lot_size * d.ratio[0])

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return
        d = order.data
        if order.status == order.Completed:
            ratio = d.ratio[0]
            raw_price = order.executed.price * ratio
            if order.isbuy():
                shares = round(abs(order.executed.size) / ratio)
                self.raw_shares[d] = self.raw_shares.get(d, 0) + shares
                self.buy_date.setdefault(d, pd.Timestamp(d.datetime.date(0)))
            else:
                shares = self.raw_shares.pop(d, round(abs(order.executed.size) / ratio))
                self._dividend_tax(d)
            self.order_records.append(dict(zip(ORDER_COLUMNS, (
                d.datetime.datetime(0), d._name, "buy" if order.isbuy() else "sell", shares,
                raw_price, abs(order.executed.size) * order.executed.price, order.executed.comm))))
        else:
            self.logs.append((d.datetime.datetime(0), "log.order_failed",
                              {"name": d._name, "status": ("status." + order.getstatusname(), {})}))

    def _dividend_tax(self, d):
        """卖出时按持股期限补扣红利税"""
        bought = self.buy_date.pop(d, None)
        taxable = self.div_taxable.pop(d, 0.0)
        if not taxable or bought is None:
            return
        tax = taxable * tax_rate(bought, d.datetime.date(0))
        if tax > 0:
            self.broker.add_cash(-tax)
            self.div_tax += tax
            self.log("sel.dividend_tax", name=d._name, tax=f"{tax:,.2f}",
                     days=(pd.Timestamp(d.datetime.date(0)) - bought).days)

    def notify_trade(self, trade):
        if trade.isclosed:
            self.trade_records.append(dict(zip(TRADE_COLUMNS, (
                trade.data._name, bt.num2date(trade.dtopen), bt.num2date(trade.dtclose), trade.barlen,
                trade.pnl, trade.pnlcomm))))


@dataclass
class SelectionResult(BacktestResult):
    schedule: Schedule | None = None
    names: dict = field(default_factory=dict)
    div_missing: list = field(default_factory=list)   # 现金分红模式下缺分红数据、仍按后复权计算的股票
    div_patched: pd.DataFrame | None = None           # 回测里用到的、分红表漏记而按复权因子补上的除权除息


def _feed_frame(panel, code: str, cash_dividend: bool = False) -> pd.DataFrame:
    """
    默认用后复权价；现金分红模式改用只按送转复权的价格（不复权价 × 累计送转因子），
    除息日价格照常下跳，现金由策略另行计入
    """
    prices = ("open", "high", "low", "close")
    if cash_dividend:
        scale = split_factor(panel["div_bonus"][code], panel["div_reserve"][code]) / panel["adj_factor"][code]
        df = pd.DataFrame({f: panel[f][code] * scale for f in prices})
    else:
        df = pd.DataFrame({f: panel[f][code] for f in prices})
    df["volume"] = panel["volume"][code]
    df["ratio"] = panel["raw_close"][code] / df["close"]
    df["can_buy"] = panel.can_buy[code].astype(float)
    df["can_sell"] = panel.can_sell[code].astype(float)
    exit_ = getattr(panel, "exit", None)
    df["exit"] = exit_[code].astype(float) if exit_ is not None else 0.0
    df["delist"] = 0.0
    settle = (getattr(panel, "delist", None) or {}).get(code)
    if settle:
        df.loc[df.index >= settle[0], "delist"] = float(settle[1])
    # 上市前没有价格：用第一个有效值占位（此时 can_buy=0，不会被交易）
    df = df.bfill().ffill()
    df["volume"] = df["volume"].fillna(0)
    return df


def run_selection(panel, spec: dict, broker: BrokerConfig | None = None, schedule: Schedule | None = None,
                  start=None, next_days=None, allow_empty: bool = False) -> SelectionResult:
    """start：回测起点；面板里更早的数据只用来预热因子，权益曲线与指标从 start 起算"""
    broker = broker or BrokerConfig(commission=0.00025, stamp_duty=0.0005)
    schedule = schedule or build_schedule(panel, spec, start, next_days)
    if not any(schedule.picks.values()):
        if allow_empty:            # 模拟盘刚开户、还没到第一个调仓日（或只碰上空仓月份）：资产不变，没有信号
            return _flat_result(panel, broker, start, schedule)
        raise ValueError("no rebalance date had enough eligible stocks / 没有任何调仓日有足够的可选股票")
    top_n = int(spec["top_n"])
    alloc_mode = allocation_mode(spec)
    cand_codes = {c for items in (getattr(schedule, "candidates", None) or {}).values()
                  for c, _ in (items if alloc_mode == "rank" else items[:top_n])}
    codes = sorted({c for p in schedule.picks.values() for c in p} | cand_codes)
    cash_div = spec.get("dividend") == "cash"
    div_codes = {c for c in codes if c in panel.div_codes} if cash_div else set()
    flows = contribution_on_days(panel.calendar, broker, start)
    next_cash = 0.0
    if broker.contribution > 0 and next_days is not None and len(next_days):
        nxt = pd.DatetimeIndex(next_days)[0]
        all_flows = contribution_on_days(panel.calendar.union(pd.DatetimeIndex([nxt])), broker, start)
        next_cash = float(all_flows.get(nxt, 0.0))

    cerebro = bt.Cerebro(stdstats=False, cheat_on_open=True)
    cerebro.setbroker(AShareBroker(coo=cerebro.broker.p.coo))   # 先卖后买：资金在成交时检查，不足时按整手缩量
    cerebro.broker.setcash(broker.cash)
    cerebro.broker.addcommissioninfo(AShareCommission(
        commission=broker.commission, min_commission=broker.min_commission, stamp_duty=broker.stamp_duty))
    if broker.slippage > 0:
        cerebro.broker.set_slippage_perc(perc=broker.slippage)
    dtnums = [bt.date2num(t.to_pydatetime()) for t in panel.calendar]
    for c in codes:
        cerebro.adddata(SelectionFeed(dataname=_feed_frame(panel, c, c in div_codes), name=c, dtnums=dtnums))
    max_dd = drawdown_stop_threshold(spec)
    rec_hit = drawdown_recovery_hit(panel, spec) if max_dd > 0 else None
    cerebro.addstrategy(SelectionStrategy, schedule=schedule, position_pct=spec.get("position_pct", 95),
                        allocation=alloc_mode, max_single_pct=max_single_pct_of(spec), keep_n=keep_top_n(spec),
                        lot_size=getattr(panel, "lot_size", 100), exit_next=_exit_next(panel, next_days),
                        dividends=_dividend_events(panel, div_codes) if cash_div else None,
                        contributions={pd.Timestamp(d): float(a) for d, a in flows.items()} or None,
                        top_up=bool(broker.contribution > 0), top_n=top_n,
                        max_drawdown=max_dd, recovery_hit=rec_hit, cash_yield=float(broker.cash_yield or 0.0),
                        start=pd.Timestamp(start) if start is not None else None)
    cerebro.addanalyzer(EquityRecorder, _name="equity")
    strat = cerebro.run()[0]

    equity = strat.analyzers.equity.get_analysis()
    if start is not None:          # 预热期内没有交易，资产恒为初始资金，直接截掉
        equity = equity.loc[pd.Timestamp(start):].copy()
    bench = panel.benchmark.reindex(equity.index).ffill()
    equity["benchmark"] = hold_with_flows(bench / bench.iloc[0], broker.cash, flows)
    if len(flows):        # 定投：累计投入；回撤按扣除追加资金后的单位净值算（同择时回测）
        equity["invested"] = broker.cash + flows_on_bars(equity.index, flows).cumsum()
        nav = unit_value(equity["value"], flows)
        equity["drawdown"] = nav / nav.cummax() - 1
    else:
        equity["drawdown"] = equity["value"] / equity["value"].cummax() - 1
    orders = pd.DataFrame(strat.order_records, columns=ORDER_COLUMNS)
    trades = pd.DataFrame(strat.trade_records, columns=TRADE_COLUMNS)
    metrics = compute_metrics(equity["value"], equity["benchmark"], trades, broker.cash, broker.risk_free, flows)
    metrics["turnover_annual"] = _annual_turnover(orders, equity)
    if broker.cash_yield:
        metrics["cash_interest"] = strat.cash_interest
    if cash_div:
        metrics["dividend_cash"], metrics["dividend_tax"] = strat.div_cash, strat.div_tax
    return SelectionResult(equity=equity, orders=orders, trades=trades, metrics=metrics, logs=strat.logs,
                           prices={}, schedule=schedule, names=panel.names,
                           pending=_selection_pending(strat, next_cash), positions=_selection_positions(strat),
                           div_missing=sorted(set(codes) - div_codes) if cash_div else [],
                           div_patched=_patched_in(panel.div_patched, strat.div_applied) if cash_div else None)


def _exit_next(panel, next_days) -> tuple:
    """下一个交易日开盘必须卖出的代码（强赎公告在最后一天发布等）"""
    dates = getattr(panel, "exit_dates", None) or {}
    if not dates:
        return ()
    nxt = pd.DatetimeIndex(next_days)[0] if next_days is not None and len(next_days) else \
        panel.calendar[-1] + pd.offsets.BDay(1)
    return tuple(sorted(c for c, d in dates.items() if d <= nxt))


def _patched_in(patched, applied: set) -> pd.DataFrame | None:
    """补上的除权除息里，回测中确实碰上了（当时持有）的"""
    if patched is None or patched.empty:
        return None
    hit = patched[[(c, d) in applied for c, d in zip(patched["code"], patched["ex_date"])]]
    return hit.sort_values(["ex_date", "code"]).reset_index(drop=True) if len(hit) else None


def _dividend_events(panel, codes) -> dict:
    """{日期: [(代码, 每股现金, 每股送股, 每股转增)]}"""
    out = {}
    for c in sorted(codes):
        cash, bonus, reserve = panel["div_cash"][c], panel["div_bonus"][c], panel["div_reserve"][c]
        hit = (cash > 0) | (bonus > 0) | (reserve > 0)
        for dte in cash.index[hit]:
            out.setdefault(dte, []).append((c, float(cash[dte]), float(bonus[dte]), float(reserve[dte])))
    return out


def _selection_positions(strat) -> list[dict]:
    """持仓：股数为买入时的真实股数，价格为不复权价；market_value 为含分红的实际市值"""
    out = []
    for d in strat.datas:
        pos = strat.getposition(d)
        if pos.size:
            ratio = d.ratio[0]
            shares = strat.raw_shares.get(d, round(pos.size / ratio))
            out.append({"symbol": d._name, "size": shares, "price": float(d.close[0] * ratio),
                        "cost": float(pos.price * pos.size / shares) if shares else 0.0,
                        "market_value": float(pos.size * d.close[0])})
    return out


def _selection_pending(strat, next_cash: float = 0.0) -> list[dict]:
    """
    最后一天收盘后要在下一个开盘执行的交易：卖出落选（及此前卖不出的）持仓，按分配模式买入（定投时含对留存持仓补仓）。
    买入股数按最新收盘价估算，实际以开盘价计算（与回测一致）。
    """
    held = {d for d in strat.datas if strat.getposition(d).size > 0}
    def shares(d):
        return float(strat.raw_shares.get(d, round(strat.getposition(d).size / d.ratio[0])))

    out = [{"symbol": d._name, "side": "sell", "size": shares(d),
            "ref_price": float(d.close[0] * d.ratio[0]), "reason": ("sel.reason_retry", {})}
           for d in sorted(strat.retry_sell, key=lambda x: x._name) if d in held]
    exiting = {d for d in held - strat.retry_sell if d._name in strat.p.exit_next}
    out += [{"symbol": d._name, "side": "sell", "size": shares(d),
             "ref_price": float(d.close[0] * d.ratio[0]), "reason": ("sel.reason_exit", {})}
            for d in sorted(exiting, key=lambda x: x._name)]
    if strat.target is None:
        return out
    target = [strat.by_name[c] for c in strat.target]
    reason_key = "sel.reason_dd_stop" if getattr(strat, "dd_stopped", False) and not target else "sel.reason_dropped"
    freed = 0.0
    for d in sorted(held - set(target) - strat.retry_sell - exiting, key=lambda x: x._name):
        freed += strat.getposition(d).size * d.close[0]
        out.append({"symbol": d._name, "side": "sell", "size": shares(d),
                    "ref_price": float(d.close[0] * d.ratio[0]), "reason": (reason_key, {})})
    if getattr(strat.p, "allocation", "equal") == "rank":
        cands_codes = getattr(strat, "target_cands", None)
        if not target and not cands_codes:
            return out
        kept_items = [
            {"name": d._name, "value": strat.getposition(d).size * d.close[0],
             "price": d.close[0] * d.ratio[0], "can_buy": True}
            for d in target if d in held and d not in strat.retry_sell and d not in exiting
        ]
        cand_items = [
            {"name": d._name, "price": d.close[0] * d.ratio[0], "can_buy": True}
            for c in (cands_codes or ())
            if (d := strat.by_name.get(c)) is not None and d not in held and c not in strat.p.exit_next
        ]
        is_top_up = getattr(strat, "top_up", False)
        cash_added = next_cash if is_top_up else 0.0
        total_val = strat.broker.getvalue() + cash_added
        avail_cash = strat.broker.getcash() + cash_added + freed
        orders, _ = _plan_rank_buys(
            total_val, avail_cash, strat.p.position_pct, strat.p.top_n, strat.p.max_single_pct,
            strat.p.lot_size, strat.p.cash_buffer, kept_items, cand_items, top_up=is_top_up,
        )
        for name, raw_shares, price in orders:
            out.append({"symbol": name, "side": "buy", "size": float(raw_shares),
                        "ref_price": float(price), "reason": ("sel.reason_picked", {})})
        return out
    if not target:                     # 空仓月份、大盘空仓：只卖不买
        return out
    if getattr(strat, "top_up", False):
        per_name = (strat.broker.getvalue() + next_cash) * strat.p.position_pct / 100 / len(target)
        gaps = {}
        for d in target:
            if d in strat.retry_sell or d._name in strat.p.exit_next:
                continue
            gap = per_name - (strat.getposition(d).size * d.close[0] if d in held else 0.0)
            if gap > 0:
                gaps[d] = gap
        total = sum(gaps.values())
        if not total:
            return out
        scale = min(1.0, (strat.broker.getcash() + next_cash + freed) / (1 + strat.p.cash_buffer) / total)
        for d, gap in gaps.items():
            raw_price = d.close[0] * d.ratio[0]
            lots = int(gap * scale / (raw_price * (1 + strat.p.cash_buffer)) / strat.p.lot_size)
            if lots < 1:
                continue
            out.append({"symbol": d._name, "side": "buy", "size": float(lots * strat.p.lot_size),
                        "ref_price": float(raw_price), "reason": ("sel.reason_picked", {})})
        return out
    per_name = strat.broker.getvalue() * strat.p.position_pct / 100 / len(target)
    cash = strat.broker.getcash() + freed
    for d in target:
        if d in held or d._name in strat.p.exit_next:
            continue
        raw_price = d.close[0] * d.ratio[0]
        alloc = min(per_name, cash / (1 + strat.p.cash_buffer))
        lots = int(alloc / (raw_price * (1 + strat.p.cash_buffer)) / strat.p.lot_size)
        if lots < 1:
            continue
        raw_shares = lots * strat.p.lot_size
        cash -= raw_shares * raw_price * (1 + strat.p.cash_buffer)
        out.append({"symbol": d._name, "side": "buy", "size": float(raw_shares),
                    "ref_price": float(raw_price), "reason": ("sel.reason_picked", {})})
    return out


def _flat_result(panel, broker, start, schedule) -> "SelectionResult":
    idx = panel.calendar if start is None else panel.calendar[panel.calendar >= pd.Timestamp(start)]
    cash = pd.Series(broker.cash, index=idx, dtype=float)
    if broker.cash_yield and len(idx):     # 闲置现金计息（同 SelectionStrategy._accrue_cash，按自然日复利）
        cash = cash * (1 + broker.cash_yield) ** ((idx - idx[0]).days / 365)
    equity = pd.DataFrame({"value": cash, "cash": cash}, index=idx)
    bench = panel.benchmark.reindex(idx).ffill()
    equity["benchmark"] = bench / bench.iloc[0] * broker.cash if len(bench) else broker.cash
    equity["drawdown"] = 0.0
    orders, trades = pd.DataFrame(columns=ORDER_COLUMNS), pd.DataFrame(columns=TRADE_COLUMNS)
    metrics = compute_metrics(equity["value"], equity["benchmark"], trades, broker.cash, broker.risk_free) \
        if len(idx) > 1 else {}
    return SelectionResult(equity=equity, orders=orders, trades=trades, metrics=metrics, schedule=schedule,
                           names=panel.names)


def _annual_turnover(orders: pd.DataFrame, equity: pd.DataFrame) -> float:
    """年化单边换手率：卖出金额合计 / 平均资产 / 年数"""
    if orders.empty:
        return 0.0
    sells = orders.loc[orders["side"] == "sell", "value"].sum()
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    return float(sells / equity["value"].mean() / years)
