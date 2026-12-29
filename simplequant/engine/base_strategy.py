"""
策略基类
在 Backtrader 订单通知的基础上增加：
- 按目标仓位下单，并按 100 股整手取整
- T+1：当天买入的持仓当天不能卖出；t0_names 里的标的（债券 ETF、可转债等，见 market.py）不受限制
- 订单、成交、平仓交易和日志都记录下来，供结果页展示
- 现金分红模式（行情带 div_* 列，见 data/cash_dividend.py）：除息日开盘前缩减持仓、现金到账，卖出时扣红利税
- 定投（contributions，见 runner.contribution_flows）：到账日开盘前追加现金，当天收盘起可用；
  new_cash 是当天到账的金额，策略据此决定买多少（如 order_value）
- 闲置现金计息（cash_yield，年化小数）：每天开盘前按上一收盘的现金、隔了几个自然日复利计息（相当于放在货币基金里），
  从 trade_start 起算；利息算收益、不算投入

记录用语言无关的键；日志存成 (时间, 文本键, 参数)，由界面按当前语言翻译（见 simplequant/i18n.py）。
下单理由 reason 同样是 (文本键, 参数) 元组。
"""

import backtrader as bt

ORDER_COLUMNS = ["time", "symbol", "side", "size", "price", "value", "commission"]
TRADE_COLUMNS = ["symbol", "open_time", "close_time", "bars", "pnl", "pnl_net"]


class BaseStrategy(bt.Strategy):
    params = (
        ("t_plus_1", True),
        ("t0_names", ()),        # 实行 T+0 的标的名称
        ("lot_size", 100),
        ("cash_buffer", 0.01),   # 买入时预留 1% 资金，覆盖滑点、手续费和开盘跳空
        ("trade_start", None),   # 这天之前只计算指标、不下单（模拟盘/回测的预热期）
        ("dividends", None),     # 现金分红模式：{标的名: {日期: (持仓保留比例, 每股现金, 每股应税所得)}}
        ("contributions", None), # 定投：{日期: 追加金额}
        ("cash_yield", 0.0),     # 闲置现金年化收益率（小数，0.02 = 2%；0 = 不计息）
    )

    def __init__(self):
        self.order_records = []    # 每笔成交
        self.trade_records = []    # 每笔完整交易（开仓→平仓）
        self.logs = []             # (时间, 文本键, 参数)
        self._buy_date = {}        # data -> 最近一次买入成交日期
        self._pending = {}         # data -> 未完成订单
        self._lot_warned = set()
        self.lot_too_big = set()   # 出现过"资金不足一手"的标的名
        self._div = self.p.dividends or {}
        self._div_done = set()     # (标的, 日期)：分钟线一天有多根 K 线，只在第一根处理
        self._hold_since = {}      # data -> 本轮持仓的建仓日期（红利税的持股期限）
        self._div_taxable = {}     # data -> 持有期间累计的应税分红所得
        self.div_cash = self.div_tax = 0.0
        self._flows = dict(self.p.contributions or {})
        self.contributed = 0.0     # 累计追加的资金
        self.new_cash = 0.0        # 当天到账的追加资金（没有为 0）
        self._cash_day = None      # 闲置现金利息算到哪一天
        self._entry = {}           # data -> [建仓成交那根的 len(d), 最高收盘价算到的 len(d), 建仓以来最高收盘价]
        self.cash_interest = 0.0   # 闲置现金累计利息

    # ---------- 工具 ----------
    def log(self, key: str, data=None, **kw):
        d = data or self.datas[0]
        self.logs.append((d.datetime.datetime(0), key, kw))

    def can_sell(self, data) -> bool:
        if not self.p.t_plus_1 or data._name in self.p.t0_names:
            return True
        return self._buy_date.get(data) != data.datetime.date(0)

    def has_pending(self, data) -> bool:
        return data in self._pending

    def hold_days(self, data) -> float:
        """本轮持仓已持有几根 K 线（建仓成交那根算第 1 根，加仓不重新计）；空仓时为 NaN"""
        e = self._entry.get(data)
        if e is None or self.getposition(data).size <= 0:
            return float("nan")
        return float(len(data) - e[0] + 1)

    def _high_since_entry(self, data) -> float:
        """维护并返回本轮建仓以来（含成交那根）的最高收盘价；空仓时为 NaN"""
        e = self._entry.get(data)
        if e is None or self.getposition(data).size <= 0:
            return float("nan")
        n = len(data)
        for k in range(e[1] + 1, n + 1):          # 只补上次之后的新 K 线
            e[2] = max(e[2], data.close[k - n])
        e[1] = n
        return e[2]

    def drawdown_from_high(self, data) -> float:
        """当前收盘价比本轮建仓以来（含成交那根）的最高收盘价低了多少（%，≥ 0）；空仓时为 NaN"""
        hi = self._high_since_entry(data)
        return (1 - data.close[0] / hi) * 100 if hi == hi and hi > 0 else float("nan")

    def drawdown_from_high_atr(self, data, atr_val: float) -> float:
        """（建仓以来最高收盘价 − 当前收盘价）÷ ATR，≥ 0；空仓或 ATR 无效时为 NaN"""
        hi = self._high_since_entry(data)
        return (hi - data.close[0]) / atr_val if hi == hi and hi > 0 and atr_val == atr_val and atr_val > 0 else float("nan")

    @staticmethod
    def real_factor(data) -> float:
        """
        一股真实股票 = 多少「行情股」的倒数，即 复权价 / 不复权价（行情带 raw_close 列时）。
        整手按真实股价凑：茅台这类后复权价远高于实际的，按复权价凑会多出很多钱一手、最低佣金也对不上。
        没有不复权价（旧数据、CSV、分钟线）时为 1，按行情价凑整手
        """
        raw = getattr(data.lines, "raw_close", None)
        if raw is None:
            return 1.0
        r, c = raw[0], data.close[0]
        return c / r if r == r and r > 0 and c > 0 else 1.0

    def order_target_pct(self, data, pct: float, reason: tuple = ("", {})):
        """把 data 的持仓调整到账户总资产的 pct（0~1），数量按真实股数整手取整（见 real_factor）"""
        if self.has_pending(data):
            return None
        if self.p.trade_start is not None and data.datetime.date(0) < self.p.trade_start:
            return None
        price = data.close[0]
        if price <= 0:
            return None
        f = self.real_factor(data)
        real = price / f                               # 真实股价
        lot = self.p.lot_size
        target = int(self.broker.getvalue() * pct / real / lot) * lot      # 真实股数
        current = self.getposition(data).size
        held = round(current * f, 6)                   # 持有的真实股数（分红再投资后可能不是整手）

        if pct > 0 and current == 0 and target < lot:
            # 分到的资金连一手都不够（常见于高价股）：不下单，只提示一次
            if data not in self._lot_warned:
                self._lot_warned.add(data)
                self.lot_too_big.add(data._name)
                self.log("log.lot_too_big", data, name=data._name, cost=real * lot)
            return None

        # 买卖都按整手：持仓与目标相差不到一手时不动（避免为零头付最低佣金）；清仓时全部卖出
        if target - held >= lot:
            affordable = int(self.broker.getcash() / (real * (1 + self.p.cash_buffer)) / lot) * lot
            delta = min(int((target - held) / lot) * lot, affordable)
            if delta >= lot:
                self.log("log.buy", data, name=data._name, size=delta, reason=reason)
                return self._track(data, self.buy(data=data, size=delta / f), lot_unit=lot / f)
        elif current > 0 and (target <= 0 or held - target >= lot):
            if not self.can_sell(data):
                self.log("log.t1", data, name=data._name)
                return None
            self.log("log.sell", data, name=data._name, reason=reason)
            if target <= 0:
                return self._track(data, self.close(data=data))
            return self._track(data, self.sell(data=data, size=int((held - target) / lot) * lot / f))
        return None

    def order_add_pct(self, data, pct: float, reason: tuple = ("", {})):
        """在现有持仓上再买入账户总资产 pct（0~1）的金额，数量按真实股数整手取整、不超过可用资金（分批建仓的加仓）"""
        if self.has_pending(data):
            return None
        if self.p.trade_start is not None and data.datetime.date(0) < self.p.trade_start:
            return None
        price = data.close[0]
        if price <= 0:
            return None
        f = self.real_factor(data)
        real = price / f
        lot = self.p.lot_size
        size = int(self.broker.getvalue() * pct / real / lot) * lot
        affordable = int(self.broker.getcash() / (real * (1 + self.p.cash_buffer)) / lot) * lot
        size = min(size, affordable)
        if size < lot:
            return None
        self.log("log.buy", data, name=data._name, size=size, reason=reason)
        return self._track(data, self.buy(data=data, size=size / f), lot_unit=lot / f)

    def order_value(self, data, amount: float, reason: tuple = ("", {})):
        """买入约 amount 元，数量按真实股数整手向下取整、不超过可用资金（定投每期买入用）"""
        if self.has_pending(data):
            return None
        if self.p.trade_start is not None and data.datetime.date(0) < self.p.trade_start:
            return None
        price = data.close[0]
        if price <= 0 or amount <= 0:
            return None
        f = self.real_factor(data)
        real = price / f
        lot = self.p.lot_size
        amount = min(amount, self.broker.getcash())
        size = int(amount / (real * (1 + self.p.cash_buffer)) / lot) * lot
        if size < lot:
            if data not in self._lot_warned:
                self._lot_warned.add(data)
                self.lot_too_big.add(data._name)
                self.log("log.lot_too_big", data, name=data._name, cost=real * lot)
            return None
        self.log("log.buy", data, name=data._name, size=size, reason=reason)
        return self._track(data, self.buy(data=data, size=size / f), lot_unit=lot / f)

    def _track(self, data, order, lot_unit=None):
        if order is not None:
            if lot_unit is not None:
                order.addinfo(lot_unit=lot_unit)
            self._pending[data] = order
        return order

    # ---------- 定投、现金分红、闲置现金计息（开盘前） ----------
    def prenext_open(self):
        self._accrue_cash()
        self._contribute()
        self._pay_dividends()

    def next_open(self):
        self._accrue_cash()
        self._contribute()
        self._pay_dividends()

    def idle_cash(self) -> float:
        """计息的现金；子类可扣掉另有收益率的部分（如估值定投的储备）"""
        return self.broker.getcash()

    def _accrue_cash(self):
        """
        开盘前给上一收盘时的现金计上次以来（自然日）的利息。和定投一样用 add_cash，这根 K 线撮合完才计入，
        不影响今天开盘的撮合；分钟线只在每天第一根计
        """
        if not self.p.cash_yield:
            return
        day = max((d.datetime.date(0) for d in self.datas if len(d)), default=None)
        if day is None or (self.p.trade_start is not None and day < self.p.trade_start):
            return                 # 预热期不计息：资产曲线从 trade_start 起算，起点要等于初始资金
        last = self._cash_day
        if last is not None and day <= last:
            return
        self._cash_day = day
        if last is None:
            return
        amount = max(self.idle_cash(), 0.0) * ((1 + self.p.cash_yield) ** ((day - last).days / 365) - 1)
        if amount > 0:
            self.broker.add_cash(amount)
            self.cash_interest += amount

    def _contribute(self):
        """到账日开盘前追加现金（Backtrader 在这根 K 线撮合完才计入，收盘时策略可用）；分钟线只在当天第一根"""
        self.new_cash = 0.0
        if not self._flows:
            return
        # 开盘前策略自己的时钟还没前进（runonce），取已有 K 线的标的里最新的日期
        day = max((d.datetime.date(0) for d in self.datas if len(d)), default=None)
        due = [k for k in self._flows if day is not None and k <= day]
        amount = sum(self._flows.pop(k) for k in due)
        if amount:
            self.broker.add_cash(amount)
            self.contributed += amount
            self.new_cash = amount
            self.log("log.contribution", cash=f"{amount:,.2f}")

    def _pay_dividends(self):
        """
        除息日开盘前（还没撮合今天的委托）：持仓按 keep 缩减，缩掉的部分作为税前现金到账。
        平均成本相应调低，这样平仓盈亏包含持有期间收到的分红
        """
        for d in self.datas:
            events = self._div.get(d._name)
            if not events:
                continue
            day = d.datetime.date(0)
            if day not in events or (d, day) in self._div_done:
                continue
            self._div_done.add((d, day))
            keep, cash, taxable = events[day]
            pos = self.broker.getposition(d)
            size = pos.size
            if size <= 0:
                continue
            amount = size * cash
            new_size = size * keep
            self.broker.add_cash(amount)
            self.div_cash += amount
            if taxable:
                self._div_taxable[d] = self._div_taxable.get(d, 0.0) + size * taxable
            pos.size = new_size
            pos.price = (pos.price * size - amount) / new_size
            for trade in self._trades[d][0]:          # 未平仓的交易同步调整，否则卖光后它不会被当作已平仓
                if trade.isopen:
                    trade.price = (trade.price * trade.size - amount) / new_size
                    trade.size = new_size
            if amount > 0:
                self.log("log.dividend", d, name=d._name, cash=f"{amount:,.2f}")

    def _dividend_tax(self, order):
        """卖出成交后按卖出比例、持股期限补扣红利税（规则见 stocks/dividends.py 的 tax_rate）"""
        d = order.data
        left = self.getposition(d).size
        taxable = self._div_taxable.get(d, 0.0)
        since = self._hold_since.get(d)
        if left <= 0:
            self._hold_since.pop(d, None)
            self._div_taxable.pop(d, None)
        if not taxable or since is None:
            return
        sold = abs(order.executed.size)
        part = taxable * sold / (sold + max(left, 0.0))
        if left > 0:
            self._div_taxable[d] = taxable - part
        from ..stocks.dividends import tax_rate
        tax = part * tax_rate(since, d.datetime.date(0))
        if tax > 0:
            self.broker.add_cash(-tax)
            self.div_tax += tax
            self.log("log.dividend_tax", d, name=d._name, tax=f"{tax:,.2f}",
                     days=(d.datetime.date(0) - since).days)

    # ---------- 回调 ----------
    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return
        self._pending.pop(order.data, None)
        dt = order.data.datetime.datetime(0)
        if order.status == order.Completed:
            if order.isbuy():
                self._buy_date[order.data] = order.data.datetime.date(0)
                self._hold_since.setdefault(order.data, order.data.datetime.date(0))
                if order.data not in self._entry:
                    n = len(order.data)
                    self._entry[order.data] = [n, n - 1, float("-inf")]
            else:
                if self.getposition(order.data).size <= 0:
                    self._entry.pop(order.data, None)
                if self._div:
                    self._dividend_tax(order)
            size = abs(order.executed.size)
            self.order_records.append(dict(zip(ORDER_COLUMNS, (
                dt, order.data._name, "buy" if order.isbuy() else "sell", size,
                order.executed.price, size * order.executed.price, order.executed.comm))))
        elif not order.info.get("blocked"):        # 涨停 / 停牌作废的买单另有日志（见 limits.py）
            self.logs.append((dt, "log.order_failed", {"name": order.data._name,
                                                        "status": ("status." + order.getstatusname(), {})}))

    def notify_trade(self, trade):
        if not trade.isclosed:
            return
        self.trade_records.append(dict(zip(TRADE_COLUMNS, (
            trade.data._name, bt.num2date(trade.dtopen), bt.num2date(trade.dtclose),
            trade.barlen, trade.pnl, trade.pnlcomm))))
