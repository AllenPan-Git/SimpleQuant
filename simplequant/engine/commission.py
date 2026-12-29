"""
A 股交易成本模型
- 佣金：按成交额比例，单笔最低 min_commission 元
- 印花税：仅卖出收取（股票 0.05%，ETF/债券 0）
"""

import backtrader as bt

from ..i18n import L

# 界面里的预设
COST_PRESETS = {
    "etf": {"label": L("ETF / 基金", "ETF / fund"),
            "commission": 0.0002, "min_commission": 5.0, "stamp_duty": 0.0},
    "stock": {"label": L("A股股票", "A-share stock"),
              "commission": 0.00025, "min_commission": 5.0, "stamp_duty": 0.0005},
    "bond": {"label": L("债券 / 可转债", "Bond / convertible"),
             "commission": 0.00005, "min_commission": 0.0, "stamp_duty": 0.0},
    "zero": {"label": L("零成本（理想情况）", "Zero cost (ideal)"),
             "commission": 0.0, "min_commission": 0.0, "stamp_duty": 0.0},
}


class AShareCommission(bt.CommInfoBase):
    params = (
        ("commission", 0.0002),
        ("min_commission", 5.0),
        ("stamp_duty", 0.0),
        ("stocklike", True),
        ("commtype", bt.CommInfoBase.COMM_PERC),
        ("percabs", True),   # commission 直接写小数（0.0002 = 万二）
    )

    def _getcommission(self, size, price, pseudoexec):
        value = abs(size) * price
        comm = max(value * self.p.commission, self.p.min_commission) if value > 0 else 0.0
        if size < 0:  # 卖出
            comm += value * self.p.stamp_duty
        return comm


class AShareBroker(bt.brokers.BackBroker):
    """
    A 股撮合器：
    - 关闭提交时预检（checksubmit=False），避免 T 日收盘预检误杀多标的合计 100% 仓位或最低佣金边界的买单，
      统一在 T+1 开盘真实撮合时按实际开盘价与滑点校验资金。
    - 买单在开盘真实撮合时若因高开 / 滑点 / 佣金或同日多单冲突导致资金不足，按整手单位（order.info["lot_unit"]）
      自动向下取整到可买的最大整手数成交，避免整笔拒单（Order.Margin）造成踏空。
    """
    params = (("checksubmit", False),)

    def _cash_after_buy(self, order, size, price):
        comminfo = self.getcommissioninfo(order.data)
        data = order.data._compensate if order.data._compensate is not None else order.data
        cinfocomp = self.getcommissioninfo(data) if order.data._compensate is not None else comminfo
        if self.p.shortcash:
            openedvalue = comminfo.getvaluesize(size, price)
        else:
            openedvalue = comminfo.getoperationcost(size, price)
        opencash = openedvalue / comminfo.get_leverage() if openedvalue > 0 else openedvalue
        openedcomm = cinfocomp.getcommission(size, price)
        return self.cash - opencash - openedcomm

    def _execute(self, order, ago=None, price=None, cash=None, position=None, dtcoc=None):
        lot_unit = order.info.get("lot_unit")
        if (ago is not None and price is not None and price > 0
                and order.isbuy() and order.exectype == bt.Order.Market
                and order.executed.size == 0 and order.executed.remsize > 0
                and lot_unit and lot_unit > 0 and self.cash > 0):
            remsize = order.executed.remsize
            if self._cash_after_buy(order, remsize, price) < 0.0:
                max_lots = int(round(remsize / lot_unit))
                lot_cost = lot_unit * price
                lots = min(max_lots, int(self.cash / lot_cost)) if lot_cost > 0 else 0
                while lots > 0 and self._cash_after_buy(order, lots * lot_unit, price) < 0.0:
                    lots -= 1
                if 0 < lots < max_lots:
                    new_size = lots * lot_unit
                    order.size = new_size
                    order.created.size = new_size
                    order.executed.remsize = new_size
        return super()._execute(order, ago=ago, price=price, cash=cash, position=position, dtcoc=dtcoc)

