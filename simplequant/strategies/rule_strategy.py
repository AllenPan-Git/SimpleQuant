"""
规则策略：把规则 JSON（见 simplequant/rules/schema.py）编译成 Backtrader 指标并执行
"""

import json
import math
import operator

import backtrader as bt

from ..i18n import L, tr
from ..rules.schema import BARS_PER_YEAR, CROSS_OPS, INDICATORS, default_line, describe_condition, validate
from .factors import KDJ, OBV, EquityRiskPremium, Percentile
from .templates import _PerAsset

_CMP = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}


def _multi_line_base(d, ind: str, p: dict):
    """多输出线的指标本体（MACD / 布林带 / DMI / KDJ）；同一标的、同一组参数只需要建一次"""
    if ind == "macd":
        return bt.ind.MACD(d.close, period_me1=int(p["fast"]), period_me2=int(p["slow"]), period_signal=int(p["signal"]))
    if ind == "boll":
        return bt.ind.BollingerBands(d.close, period=int(p["period"]), devfactor=float(p["dev"]))
    if ind == "adx":
        return bt.ind.DirectionalMovement(d, period=int(p["period"]))
    if ind == "kdj":
        return KDJ(d, period=int(p["period"]), m1=int(p["m1"]), m2=int(p["m2"]))
    return None


def _build_line(d, spec: dict, bases: dict | None = None):
    """
    bases：{(标的, 指标, 参数): 指标本体} 缓存。规则里既用 MACD 的 DIF 又用 DEA 时共用同一个 MACD，
    图表上也只画一次。
    """
    ind, p = spec["ind"], spec.get("params") or {}
    line = spec.get("line", default_line(ind))
    if ind in ("close", "open", "high", "low", "volume"):
        return getattr(d, ind)
    if ind in ("macd", "boll", "adx", "kdj"):
        key = (id(d), ind, json.dumps(p, sort_keys=True))
        if bases is None or key not in bases:
            base = _multi_line_base(d, ind, p)
            if bases is not None:
                bases[key] = base
        base = bases[key] if bases is not None else base
        if ind == "macd":
            return {"dif": base.macd, "dea": base.signal, "hist": base.macd - base.signal}[line]
        if ind == "boll":
            return {"upper": base.top, "mid": base.mid, "lower": base.bot}[line]
        if ind == "adx":
            return {"adx": base.adx, "pdi": base.plusDI, "mdi": base.minusDI}[line]
        return {"k": base.k, "d": base.d, "j": base.j}[line]
    if ind == "sma":
        return bt.ind.SMA(d.close, period=int(p["period"]))
    if ind == "ema":
        return bt.ind.EMA(d.close, period=int(p["period"]))
    if ind == "rsi":
        return bt.ind.RSI(d.close, period=int(p["period"]), safediv=True)
    if ind == "atr":
        return bt.ind.ATR(d, period=int(p["period"]))
    if ind == "roc":
        return bt.ind.PercentChange(d.close, period=int(p["period"])) * 100
    if ind == "highest":  # 不含当前 K 线，便于写"突破前 N 日高点"
        return bt.ind.Highest(d.high, period=int(p["period"]))(-1)
    if ind == "lowest":
        return bt.ind.Lowest(d.low, period=int(p["period"]))(-1)
    if ind == "vol_ma":
        return bt.ind.SMA(d.volume, period=int(p["period"]))
    # ---- 以下为扩充的择时因子 ----
    if ind == "ma_slope":
        ma = bt.ind.SMA(d.close, period=int(p["period"]))
        return (ma / ma(-int(p["n"])) - 1) * 100
    if ind == "bias":
        return (d.close / bt.ind.SMA(d.close, period=int(p["period"])) - 1) * 100
    if ind == "cci":
        return bt.ind.CCI(d, period=int(p["period"]))
    if ind == "wr":
        return bt.ind.WilliamsR(d, period=int(p["period"]))
    if ind == "vol_ratio":  # 与前 N 根（不含当前）的均量比较
        return bt.DivByZero(d.volume, bt.ind.SMA(d.volume, period=int(p["period"]))(-1), zero=float("nan"))
    if ind == "obv":
        return OBV(d).obv
    if ind == "volatility":
        return bt.ind.StdDev(bt.ind.PctChange(d.close, period=1), period=int(p["period"])) * 100
    if ind in ("erp", "erp_pct"):                         # 股债利差，及它在过去 N 年里的百分位
        erp = EquityRiskPremium(d.pe, d.cgb10y).erp
        return erp if ind == "erp" else Percentile(erp, window=int(p["years"]) * BARS_PER_YEAR,
                                                   min_count=BARS_PER_YEAR).pct
    if ind in ("pe_pct", "pb_pct"):                       # 估值在过去 N 年里的百分位
        return Percentile(getattr(d, INDICATORS[ind]["requires"]), window=int(p["years"]) * BARS_PER_YEAR,
                          min_count=BARS_PER_YEAR).pct
    if INDICATORS.get(ind, {}).get("requires"):          # 数据里的列：估值、换手、利率
        return getattr(d, INDICATORS[ind]["requires"])
    raise ValueError(f"Unknown indicator / 未知指标 {ind}")


class RuleStrategy(_PerAsset):
    params = (("rule", None),)

    def __init__(self):
        super().__init__()
        rule = self.p.rule or {}
        errors = validate(rule, "en")
        if errors:
            raise ValueError("Invalid rule / 规则有误: " + "; ".join(errors))
        self.rule = rule
        self._line_cache, self._bases, self._crosses = {}, {}, {}
        self._sold_at = {}       # data -> 发出卖出委托时的 K 线序号（冷却期用）
        self._adds, self._ref = {}, {}   # 分批建仓：已加仓次数、上次买入时的收盘价
        self.checks = {d: {side: [self._compile(d, c) for c in (rule.get(side) or {}).get("conditions", [])]
                           for side in ("buy", "sell")} for d in self.datas}
        self._cond_labels = {
            side: [(describe_condition(c, "zh"), describe_condition(c, "en"))
                   for c in (rule.get(side) or {}).get("conditions", [])]
            for side in ("buy", "sell")
        }

    def _line(self, d, spec):
        key = (id(d), json.dumps({k: v for k, v in spec.items() if k != "mult"}, sort_keys=True))
        if key not in self._line_cache:
            self._line_cache[key] = _build_line(d, spec, self._bases)
        return self._line_cache[key]

    @staticmethod
    def _mult(spec) -> float:
        m = spec.get("mult")
        return float(m) if isinstance(m, (int, float)) and not isinstance(m, bool) else 1.0

    def _cross(self, d, left, right):
        """同一对线的交叉只计算一次（"上穿买入、下穿卖出"共用）；交叉信号本身不画在图上"""
        key = (id(d), json.dumps(left, sort_keys=True), json.dumps(right, sort_keys=True))
        if key not in self._crosses:
            lm = self._mult(left)
            a = self._line(d, left)
            if abs(lm - 1.0) > 1e-12:
                a = a * lm
            if "value" in right:
                other = float(right["value"])
            else:
                rm = self._mult(right)
                other = self._line(d, right)
                if abs(rm - 1.0) > 1e-12:
                    other = other * rm
            cross = bt.ind.CrossOver(a, other)
            cross.plotinfo.plot = False
            self._crosses[key] = cross
        return self._crosses[key]

    def _operand(self, d, spec):
        """返回一个取值的函数 f(k)：k 根 K 线之前的值（k = 0 为当前）；持仓收益率只有当前值"""
        if "value" in spec:
            v = float(spec["value"])
            return lambda k=0: v
        m = self._mult(spec)
        if spec["ind"] == "pnl_pct":
            def pnl(k=0):
                pos = self.getposition(d)
                val = (d.close[0] / pos.price - 1) * 100 if pos.size > 0 and pos.price > 0 else math.nan
                return val * m
            return pnl
        if spec["ind"] == "dd_from_high":
            return lambda k=0: self.drawdown_from_high(d) * m
        if spec["ind"] == "dd_from_high_atr":
            period = int((spec.get("params") or {}).get("period", 14))
            atr_line = self._line(d, {"ind": "atr", "params": {"period": period}})
            return lambda k=0: self.drawdown_from_high_atr(d, atr_line[0]) * m
        if spec["ind"] == "hold_days":
            return lambda k=0: self.hold_days(d) * m
        line = self._line(d, spec)
        if abs(m - 1.0) > 1e-12:
            return lambda k=0: line[-k] * m
        return lambda k=0: line[-k]

    def _compile(self, d, cond):
        op, left, right = cond["op"], cond["left"], cond["right"]
        if op in CROSS_OPS:
            cross = self._cross(d, left, right)
            sign = 1 if op == "cross_above" else -1
            return lambda: cross[0] * sign > 0
        a, b, cmp = self._operand(d, left), self._operand(d, right), _CMP[op]
        days = int(cond.get("days", 1))

        def at(k):
            x, y = a(k), b(k)
            return not (math.isnan(x) or math.isnan(y)) and cmp(x, y)

        def check():
            # 连续 days 根 K 线都满足（含当前）；之前的 K 线不够时不满足
            return all(len(d) > k and at(k) for k in range(days))
        return check

    def _matched_detail(self, d, side) -> dict | None:
        checks = self.checks[d][side]
        if not checks:
            return None
        labels = self._cond_labels[side]
        logic = (self.rule.get(side) or {}).get("logic", "all")
        if logic == "all":
            if not all(check() for check in checks):
                return None
            zh_joiner, en_joiner = tr("rule.and", "zh"), tr("rule.and", "en")
        else:
            matched = [i for i, check in enumerate(checks) if check()]
            if not matched:
                return None
            labels = [labels[i] for i in matched]
            zh_joiner, en_joiner = "；", "; "
        return L(zh_joiner.join(zh for zh, _ in labels), en_joiner.join(en for _, en in labels))

    def _hit(self, d, side) -> bool:
        return self._matched_detail(d, side) is not None

    # ---------- 交互式策略图用：规则里实际用到的线 ----------
    OVERLAY = {"sma", "ema", "boll", "highest", "lowest"}        # 与价格同一刻度，叠加在 K 线上
    LEVELS = {"rsi": [30, 70], "kdj": [20, 80], "wr": [-80, -20], "cci": [-100, 100]}

    def chart_groups(self) -> list[dict]:
        """
        按"指标 + 参数"分组（多输出线的指标如 MACD 的 DIF/DEA 放在同一栏）；
        与数值比较的条件，把数值作为参考线（如 RSI < 70 → 70）
        """
        groups = {}
        for side in ("buy", "sell"):
            for c in (self.rule.get(side) or {}).get("conditions", []):
                for pos, other in (("left", "right"), ("right", "left")):
                    s = c[pos]
                    if "value" in s or s["ind"] in ("close", "open", "high", "low", "volume")                             or INDICATORS.get(s["ind"], {}).get("position"):
                        continue
                    base = {k: v for k, v in s.items() if k not in ("line", "mult")}
                    raw_s = {k: v for k, v in s.items() if k != "mult"}
                    g = groups.setdefault(json.dumps(base, sort_keys=True), {
                        "spec": base, "overlay": s["ind"] in self.OVERLAY, "lines": {},
                        "hlines": set(self.LEVELS.get(s["ind"], []))})
                    g["lines"][s.get("line") or s["ind"]] = raw_s
                    if "value" in c[other]:
                        g["hlines"].add(float(c[other]["value"]))
        return list(groups.values())

    def next(self):
        # 与导出用的 export/signal_core.py 的 _run_rule 逐项一致（加仓、冷却都按发出委托的那根 K 线计）
        scale, cooldown = self.rule.get("scale"), int(self.rule.get("cooldown", 0))
        parts = scale["adds"] + 1 if scale else 1
        for d in self.datas:
            if self.getposition(d).size <= 0:
                if cooldown and len(d) - self._sold_at.get(d, -10 ** 9) <= cooldown:
                    continue
                detail = self._matched_detail(d, "buy")
                if detail is not None and self.order_target_pct(
                    d, self.slot_pct / parts, ("reason.rule_buy_detail", {"detail": detail})
                ) is not None:
                    self._adds[d], self._ref[d] = 0, d.close[0]
                continue

            detail = self._matched_detail(d, "sell")
            if detail is not None:
                if self.order_target_pct(d, 0, ("reason.rule_sell_detail", {"detail": detail})) is not None:
                    self._sold_at[d] = len(d)
                continue

            if not scale or d not in self._ref or self._adds[d] >= scale["adds"]:
                continue
            k = self._adds[d] + 1
            if scale["when"] == "signal":
                detail = self._matched_detail(d, "buy")
                if detail is None:
                    continue
                reason = ("reason.rule_add_detail", {"k": k, "detail": detail})
            elif self._add_due(d, scale):
                reason = ("reason.rule_add", {"k": k})
            else:
                continue
            if self.order_add_pct(d, self.slot_pct / parts, reason) is not None:
                self._adds[d], self._ref[d] = k, d.close[0]

    def _add_due(self, d, scale) -> bool:
        when, ref = scale["when"], self._ref[d]
        pct = float(scale["pct"]) / 100
        return d.close[0] >= ref * (1 + pct) if when == "gain" else d.close[0] <= ref * (1 - pct)
