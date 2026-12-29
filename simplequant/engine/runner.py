"""
回测执行器
输入：若干行情 DataFrame + 策略类与参数 + 交易成本设置
输出：BacktestResult
"""

from dataclasses import dataclass

import backtrader as bt
import pandas as pd

from ..data.base import EXTRA_COLUMNS, RAW_CLOSE
from ..bonds.rates import MACRO_COLUMNS
from ..data.cash_dividend import has_columns, events_of
from .base_strategy import ORDER_COLUMNS, TRADE_COLUMNS
from .commission import AShareBroker, AShareCommission
from .limits import LimitFiller
from .market import t0_names
from .results import EquityRecorder, BacktestResult, compute_metrics, build_benchmark, unit_value, flows_on_bars


@dataclass
class BrokerConfig:
    cash: float = 100_000.0
    commission: float = 0.0002
    min_commission: float = 5.0
    stamp_duty: float = 0.0
    slippage: float = 0.0005
    t_plus_1: bool = True          # 按品种执行 T+1（债券 ETF、可转债等 T+0 品种除外）；False = 全部按 T+0
    risk_free: float = 0.02
    dividend: str = "reinvest"     # reinvest 分红再投资（后复权）/ cash 现金分红（行情由 data/cash_dividend.prepare 换好）
    price_limit: bool = True       # 日线按涨跌停与停牌限制成交（见 limits.py）
    contribution: float = 0.0      # 定投：每期追加的资金（0 = 不追加）；初始资金算第一期，从第二期起追加
    contribution_freq: str = "monthly"   # monthly / weekly：每月 / 每周第一个交易日开盘前到账
    cash_yield: float = 0.0        # 闲置现金年化收益率（小数，0.02 = 2%），相当于空仓时放在货币基金里；0 = 不计息


FEED_COLUMNS = EXTRA_COLUMNS + MACRO_COLUMNS + [RAW_CLOSE]


class FactorPandasData(bt.feeds.PandasData):
    """在 OHLCV 之外带上可选的因子列（估值、换手、利率）与不复权收盘价；数据里没有的列为 NaN"""
    lines = tuple(FEED_COLUMNS)
    params = tuple((c, -1) for c in FEED_COLUMNS)


def _feed(df: pd.DataFrame, name: str) -> bt.feeds.PandasData:
    """根据 K 线间隔自动设定 timeframe"""
    step = df.index.to_series().diff().median() if len(df) > 1 else pd.Timedelta(days=1)
    if step >= pd.Timedelta(hours=20):
        tf, comp = bt.TimeFrame.Days, 1
    elif step >= pd.Timedelta(minutes=1):
        tf, comp = bt.TimeFrame.Minutes, max(int(step / pd.Timedelta(minutes=1)), 1)
    else:
        tf, comp = bt.TimeFrame.Seconds, max(int(step / pd.Timedelta(seconds=1)), 1)
    extras = {c: c for c in FEED_COLUMNS if c in df.columns}
    return FactorPandasData(dataname=df, name=name, timeframe=tf, compression=comp,
                            datetime=None, openinterest=-1, **extras)


def contribution_flows(prices: dict[str, pd.DataFrame], broker: BrokerConfig, trade_start=None) -> pd.Series:
    """
    定投追加资金的日期与金额：所有标的交易日的并集里，每月 / 每周的第一个交易日（交易起点所在的那一期除外，
    由初始资金投入）。没有设定时为空
    """
    if not broker.contribution or broker.contribution <= 0 or not prices:
        return pd.Series(dtype=float)
    days = pd.DatetimeIndex(sorted(set().union(*(df.index.normalize() for df in prices.values()))))
    return contribution_on_days(days, broker, trade_start)


def contribution_on_days(days: pd.DatetimeIndex, broker: BrokerConfig, trade_start=None) -> pd.Series:
    """同 contribution_flows，交易日直接给出（选股回测用面板的交易日历）"""
    if not broker.contribution or broker.contribution <= 0:
        return pd.Series(dtype=float)
    if trade_start is not None:
        days = days[days >= pd.Timestamp(trade_start)]
    if not len(days):
        return pd.Series(dtype=float)
    period = days.to_period("W" if broker.contribution_freq == "weekly" else "M")
    first = pd.Series(days, index=days).groupby(period).first()
    return pd.Series(float(broker.contribution), index=pd.DatetimeIndex(first.values[1:]))


def build_cerebro(prices: dict[str, pd.DataFrame], strategy_cls, strategy_params: dict | None = None,
                  broker: BrokerConfig | None = None, trade_start=None) -> bt.Cerebro:
    """回测与原生绘图共用：资金、A 股成本、滑点、数据、策略参数都在这里设置"""
    if not prices:
        raise ValueError("Select data for at least one asset / 请至少选择一个标的的数据")
    broker = broker or BrokerConfig()
    params = dict(strategy_params or {})
    params["t_plus_1"] = broker.t_plus_1
    t0 = t0_names(prices) if broker.t_plus_1 else ()
    if t0:
        params["t0_names"] = t0
    if trade_start is not None:
        params["trade_start"] = pd.Timestamp(trade_start).date()
    flows = contribution_flows(prices, broker, trade_start)
    if len(flows):
        params["contributions"] = {d.date(): float(a) for d, a in flows.items()}
    if broker.cash_yield:
        params["cash_yield"] = float(broker.cash_yield)

    dividends = {name: events_of(df) for name, df in prices.items() if has_columns(df)}
    if dividends:
        params["dividends"] = dividends
    if dividends or len(flows) or broker.cash_yield or getattr(strategy_cls, "needs_open", False):
        # 用开盘前的回调处理除权除息、定投到账、闲置现金计息（策略自己要用开盘前回调的设 needs_open，如估值定投的储备计息）；
        # broker_coo=False：委托的撮合方式与平时完全一样
        cerebro = bt.Cerebro(stdstats=False, cheat_on_open=True, broker_coo=False)
    else:
        cerebro = bt.Cerebro(stdstats=False)
    cerebro.setbroker(AShareBroker(coo=cerebro.broker.p.coo))
    cerebro.broker.setcash(broker.cash)
    cerebro.broker.addcommissioninfo(AShareCommission(
        commission=broker.commission, min_commission=broker.min_commission, stamp_duty=broker.stamp_duty))
    if broker.slippage > 0:
        cerebro.broker.set_slippage_perc(perc=broker.slippage)
    if broker.price_limit:
        filler = LimitFiller()
        filler.broker = cerebro.broker
        cerebro.broker.set_filler(filler)
    for name, df in prices.items():
        cerebro.adddata(_feed(df, name), name=name)
    cerebro.addstrategy(strategy_cls, **params)
    return cerebro


def run_backtest(prices: dict[str, pd.DataFrame], strategy_cls, strategy_params: dict | None = None,
                 broker: BrokerConfig | None = None, trade_start=None, with_panels: bool = False) -> BacktestResult:
    """
    trade_start：这天之前只计算指标、不下单；资产曲线和指标从这天起算（模拟盘用它从开户日开始交易）
    with_panels：同时取出策略用到的各指标数值（交互式策略图用；参数优化时不需要）
    """
    broker = broker or BrokerConfig()
    cerebro = build_cerebro(prices, strategy_cls, strategy_params, broker, trade_start)
    cerebro.addanalyzer(EquityRecorder, _name="equity")

    strat = cerebro.run()[0]
    blocked = _limit_events(cerebro.broker, strat)

    equity = strat.analyzers.equity.get_analysis()
    if trade_start is not None:
        equity = equity.loc[pd.Timestamp(trade_start):].copy()
    if equity.empty:
        raise ValueError("The backtest produced no data; check the date range / 回测没有产生任何数据，请检查数据区间")
    flows = contribution_flows(prices, broker, trade_start)
    equity["benchmark"] = build_benchmark({k: v.loc[equity.index[0]:] for k, v in prices.items()},
                                          equity.index, broker.cash, flows)
    if len(flows):        # 定投：累计投入；回撤按扣除追加资金后的单位净值算
        equity["invested"] = broker.cash + flows_on_bars(equity.index, flows).cumsum()
        nav = unit_value(equity["value"], flows)
        equity["drawdown"] = nav / nav.cummax() - 1
    else:
        equity["drawdown"] = equity["value"] / equity["value"].cummax() - 1

    orders = pd.DataFrame(strat.order_records, columns=ORDER_COLUMNS)
    trades = pd.DataFrame(strat.trade_records, columns=TRADE_COLUMNS)
    metrics = compute_metrics(equity["value"], equity["benchmark"], trades, broker.cash, broker.risk_free, flows)
    metrics["limit_blocked"] = blocked
    if broker.cash_yield:
        metrics["cash_interest"] = strat.cash_interest
    if strat.p.dividends:
        metrics["dividend_cash"], metrics["dividend_tax"] = strat.div_cash, strat.div_tax
    panels = {}
    if with_panels:
        from .panels import collect_panels
        panels = collect_panels(strat)
    warm = {}
    if trade_start is not None:
        warm, first = prices, equity.index[0]
        prices = {k: v.loc[first:] for k, v in prices.items()}
        for items in panels.values():
            for item in items:
                item["lines"] = {n: s.loc[first:] for n, s in item["lines"].items()}
    return BacktestResult(equity=equity, orders=orders, trades=trades, metrics=metrics,
                          logs=strat.logs, prices=prices, lot_too_big=sorted(strat.lot_too_big),
                          t0=list(getattr(strat.p, "t0_names", ())),
                          pending=_pending_orders(strat), positions=_positions(strat), panels=panels,
                          trade_start=equity.index[0] if trade_start is not None else None, warm_prices=warm)


def _limit_events(broker, strat) -> int:
    """涨跌停 / 停牌挡住的委托写进日志（按时间排好），返回次数"""
    filler = broker.p.filler
    events = getattr(filler, "events", None)
    if not events:
        return 0
    for when, name, why, is_buy in events:
        strat.logs.append((when, "log.blocked_buy" if is_buy else "log.blocked_sell",
                           {"name": name, "why": ("limit." + why, {})}))
    strat.logs.sort(key=lambda x: (x[0], not x[1].startswith("log.blocked")))     # 同一天：开盘撮合在收盘信号之前
    return len(events)


def _pending_orders(strat) -> list[dict]:
    """最后一根 K 线上已发出、尚未成交的委托 = 下一个开盘要执行的交易（模拟盘的"今日信号"）"""
    out = []
    for d, order in strat._pending.items():
        reason = next((kw.get("reason") for _, key, kw in reversed(strat.logs)
                       if key in ("log.buy", "log.sell") and kw.get("name") == d._name), None)
        f = strat.real_factor(d)                     # 换算成真实股数、真实价格（数量 × 价格不变）
        out.append({"symbol": d._name, "side": "buy" if order.isbuy() else "sell",
                    "size": round(float(abs(order.created.size)) * f, 4), "ref_price": float(d.close[0]) / f,
                    "reason": reason})
    return out


def _positions(strat) -> list[dict]:
    out = []
    for d in strat.datas:
        pos = strat.getposition(d)
        if pos.size:
            f = strat.real_factor(d)
            out.append({"symbol": d._name, "size": round(float(pos.size) * f, 4), "price": float(d.close[0]) / f,
                        "cost": float(pos.price) / f})
    return out
