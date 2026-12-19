"""最大回撤持续时间、分年度绩效与滚动 12 个月收益测试"""

import numpy as np
import pandas as pd

from simplequant.engine.results import compute_metrics, rolling_12m_returns, yearly_stats
from ui.charts import rolling_12m_chart


def _make_equity_df(values: list[float], start: str = "2020-01-02", bench: list[float] | None = None,
                    invested: list[float] | None = None) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(values))
    data = {"value": np.asarray(values, dtype=float)}
    if bench is not None:
        data["benchmark"] = np.asarray(bench, dtype=float)
    else:
        data["benchmark"] = np.linspace(values[0], values[-1], len(values))
    if invested is not None:
        data["invested"] = np.asarray(invested, dtype=float)
    return pd.DataFrame(data, index=idx)


def test_max_dd_duration_recovered_unrecovered_and_monotonic():
    # 1. 单调上涨：0 天，已修复
    eq_up = _make_equity_df([100, 102, 105, 108, 110])
    m_up = compute_metrics(eq_up["value"], eq_up["benchmark"], pd.DataFrame(columns=["pnl_net"]), 100.0)
    assert m_up["max_dd_duration"] == 0 and m_up["max_dd_unrecovered"] is False

    # 2. 先回撤后修复（2020-01-03 为高点 110，2020-01-13 才创出新高 112 → 10 个自然日，已修复）
    idx = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-10", "2020-01-13"])
    s = pd.Series([100.0, 110.0, 95.0, 105.0, 112.0], index=idx)
    m_rec = compute_metrics(s, s, pd.DataFrame(columns=["pnl_net"]), 100.0)
    assert m_rec["max_dd_duration"] == 10 and m_rec["max_dd_unrecovered"] is False

    # 3. 截至期末未修复（2020-01-03 为高点 110，之后一直低于 110 到 2020-01-20 → 17 个自然日，未修复）
    idx2 = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-10", "2020-01-20"])
    s2 = pd.Series([100.0, 110.0, 90.0, 105.0], index=idx2)
    m_unrec = compute_metrics(s2, s2, pd.DataFrame(columns=["pnl_net"]), 100.0)
    assert m_unrec["max_dd_duration"] == 17 and m_unrec["max_dd_unrecovered"] is True


def test_max_dd_duration_with_dca_flows():
    # 定投追加资金不应把净值回撤抹平
    idx = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-13"])
    eq = pd.Series([100.0, 110.0, 140.0, 145.0], index=idx)  # 01-06 追加 50，实际净值跌了
    flows = pd.Series([50.0], index=pd.to_datetime(["2020-01-06"]))
    m = compute_metrics(eq, eq, pd.DataFrame(columns=["pnl_net"]), 100.0, flows=flows)
    assert m["max_dd_duration"] == 10 and m["max_dd_unrecovered"] is True


def test_yearly_stats_multi_year_and_short_partial_year():
    # 构造 2020 全年 + 2021 仅 5 个交易日
    idx_2020 = pd.bdate_range("2020-01-02", "2020-12-31")
    idx_2021 = pd.bdate_range("2021-01-04", periods=5)
    idx = idx_2020.append(idx_2021)
    rng = np.random.default_rng(7)
    rets = rng.normal(0.0005, 0.01, size=len(idx))
    vals = 100.0 * np.cumprod(1 + rets)
    bvals = 100.0 * np.cumprod(1 + rng.normal(0.0002, 0.008, size=len(idx)))
    df = pd.DataFrame({"value": vals, "benchmark": bvals}, index=idx)

    yr = yearly_stats(df, risk_free=0.02)
    assert list(yr["year"]) == [2020, 2021]
    assert np.isclose(yr.loc[0, "return"], vals[len(idx_2020) - 1] / vals[0] - 1)
    assert np.isclose(yr.loc[1, "return"], vals[-1] / vals[len(idx_2020) - 1] - 1)
    assert np.isclose(yr.loc[0, "excess_return"], yr.loc[0, "return"] - yr.loc[0, "benchmark_return"])
    assert pd.notna(yr.loc[0, "sharpe"])
    assert pd.isna(yr.loc[1, "sharpe"])  # 交易日 < 20，夏普留空
    assert yr.loc[1, "trading_days"] == 5


def test_yearly_stats_dca_uses_unit_value():
    idx = pd.to_datetime(["2020-01-02", "2020-01-03", "2021-01-04", "2021-01-05"])
    # 资产 2021-01-04 追加 100，但单位净值始终不变（每天 0 收益）
    df = pd.DataFrame({
        "value": [100.0, 100.0, 200.0, 200.0],
        "benchmark": [100.0, 100.0, 200.0, 200.0],
        "invested": [100.0, 100.0, 200.0, 200.0],
    }, index=idx)
    yr = yearly_stats(df)
    assert np.allclose(yr["return"], 0.0)


def test_rolling_12m_returns_and_chart():
    # 不满 12 个月返回空
    short = _make_equity_df(list(np.linspace(100, 120, 100)), start="2020-01-02")
    r_short = rolling_12m_returns(short)
    assert r_short["series"].empty and pd.isna(r_short["positive_ratio"])

    # 2 年数据：每月复利 +1%
    idx = pd.bdate_range("2020-01-02", "2021-12-31")
    vals = 100.0 * (1.0005 ** np.arange(len(idx)))
    df = pd.DataFrame({"value": vals, "benchmark": vals * 0.9 + 10.0}, index=idx)
    r = rolling_12m_returns(df)
    assert not r["series"].empty
    assert r["positive_ratio"] == 1.0
    assert r["min"] > 0 and r["max"] >= r["median"] >= r["min"]

    fig = rolling_12m_chart(r, "zh")
    assert len(fig.data) == 2
