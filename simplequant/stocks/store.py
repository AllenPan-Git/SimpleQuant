"""
多因子选股的数据层（BaoStock）

目录：<项目>/data_cache/stocks/
    daily/<code>.parquet     个股日线：不复权 OHLC + 后复权 OHLC + 成交、换手、估值、停牌、ST、涨跌幅
    index/<code>.parquet     指数日线：价格指数（BaoStock，交易日历）+ 全收益指数（中证指数官网，基准）
    universe/<name>.parquet  指数历史成分股快照（按月查询），用于避免幸存者偏差
    basics.parquet           股票名称、上市/退市日期
    manifest.json            每只股票最近一次检查更新的日期
    starts.json              每只股票各类数据请求过的最早起始（起始日往前改时用来避免反复补前段）

价格：只下载不复权数据 + 后复权因子，后复权价 = 不复权价 × 当日适用的 backAdjustFactor
（已实测与 BaoStock 直接给出的后复权价一致）。收益用后复权价，"一手"的资金用不复权价。
"""

import json
import logging
import datetime as dt
from pathlib import Path

import pandas as pd

from ..i18n import L, pick
from ..paths import CACHE_DIR

log = logging.getLogger(__name__)

ROOT = CACHE_DIR / "stocks"

UNIVERSES = {
    # index 是价格指数（不含分红），只用作交易日历；基准用全收益指数 tr（分红再投资，与后复权的策略同口径）
    "hs300": {"label": L("沪深300", "CSI 300"), "index": "sh.000300", "tr": "H00300", "query": "query_hs300_stocks"},
    "zz500": {"label": L("中证500", "CSI 500"), "index": "sh.000905", "tr": "H00905", "query": "query_zz500_stocks"},
    "sz50": {"label": L("上证50", "SSE 50"), "index": "sh.000016", "tr": "H00016", "query": "query_sz50_stocks"},
    # 全 A：成员按 basics 的上市 / 退市日期生成（含已退市，避免幸存者偏差）；交易日历用上证指数，基准用中证全指全收益
    "all": {"label": L("全 A 股", "All A-shares"), "index": "sh.000001", "tr": "H00985"},
    # 可转债：数据在 simplequant/bonds（东方财富 / 新浪），基准为中证转债指数；统一入口见 universe.py
    "cb": {"label": L("可转债（全市场）", "Convertible bonds (all)"), "index": "000832", "kind": "cb"},
}

DAILY_FIELDS = "date,open,high,low,close,preclose,volume,amount,turn,tradestatus,pctChg,isST,peTTM,pbMRQ,psTTM"
_RENAME = {"turn": "turnover", "peTTM": "pe", "pbMRQ": "pb", "psTTM": "ps", "pctChg": "pct_chg",
           "tradestatus": "tradable", "isST": "is_st"}


# ---------------- 纯函数：原始数据 → 存储格式（便于测试） ----------------
def process_daily(k: pd.DataFrame, adj: pd.DataFrame) -> pd.DataFrame:
    """
    :param k:   BaoStock 不复权日线（DAILY_FIELDS）
    :param adj: BaoStock 复权因子表（dividOperateDate, backAdjustFactor）
    """
    df = k.rename(columns=_RENAME).copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    num = [c for c in df.columns if c != "code"]
    df[num] = df[num].apply(pd.to_numeric, errors="coerce")
    df = df.rename(columns={"open": "raw_open", "high": "raw_high", "low": "raw_low", "close": "raw_close",
                            "preclose": "raw_preclose"})

    factor = pd.Series(1.0, index=df.index)
    if adj is not None and len(adj):
        a = adj.copy()
        a["dividOperateDate"] = pd.to_datetime(a["dividOperateDate"])
        a["backAdjustFactor"] = pd.to_numeric(a["backAdjustFactor"], errors="coerce")
        steps = a.dropna().set_index("dividOperateDate")["backAdjustFactor"].sort_index()
        steps = steps[~steps.index.duplicated(keep="last")]
        factor = steps.reindex(df.index.union(steps.index)).ffill().reindex(df.index).fillna(1.0)
    df["adj_factor"] = factor
    for c in ("open", "high", "low", "close"):
        df[c] = df[f"raw_{c}"] * df["adj_factor"]
    df["tradable"] = df["tradable"].fillna(0).astype(int)
    df["is_st"] = df["is_st"].fillna(0).astype(int)
    # 停牌日 BaoStock 给出的开高低收等于前收；这里保持原样，成交量为 0
    return df.drop(columns=[c for c in ("code",) if c in df.columns])


# ---------------- 下载（BaoStock） ----------------
# BaoStock 的规则（www.baostock.com/blacklist，10-21 查）：每天 API 请求不能超过 5 万次，且不能并发连接；
# 超过后 IP 进黑名单，当年第 1 次封 6 小时，之后每次 = 当年累计次数 × 6 小时。
# 所以个股下载一律单线程，并按天记请求次数，到 DAILY_LIMIT 就停（已下载的保存，明天从断点继续）。
DAILY_LIMIT = 45_000          # 留出余量：同一 IP 上还有模拟盘、择时数据等其他请求
BLACKLISTED = "10001011"
USAGE_FILE = CACHE_DIR / "baostock_usage.json"


class BaoStockStopped(ConnectionError):
    """今天的请求次数用完，或 IP 已被列入黑名单：整批下载停下，不再逐只重试"""


class _Usage:
    """当天的请求计数（存文件：界面、模拟盘等不同进程共用一天的额度）"""

    def __init__(self, path: Path = USAGE_FILE, limit: int = DAILY_LIMIT):
        self.path, self.limit = Path(path), limit
        self.day, self.count, self.unsaved = "", 0, 0

    def _sync(self):
        day = dt.date.today().isoformat()
        if self.day != day:
            self.day, self.count, self.unsaved = day, 0, 0
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if saved.get("date") == day:
                    self.count = int(saved.get("count", 0))
            except (OSError, ValueError):
                pass

    def take(self):
        self._sync()
        if self.count >= self.limit:
            self.save()
            raise BaoStockStopped(pick(L(
                f"今天向 BaoStock 的请求已达 {self.count} 次（BaoStock 规定每天不超过 5 万次，超过后 IP 会被暂停访问 6 小时以上）。"
                "已下载的数据已保存，明天再下载会从断点继续",
                f"{self.count} BaoStock requests today (BaoStock allows 50,000 a day and suspends the IP for 6+ hours "
                "beyond that). Downloaded data is saved; download again tomorrow to continue")))
        self.count += 1
        self.unsaved += 1
        if self.unsaved >= 100:
            self.save()

    def save(self):
        if self.unsaved or not self.path.exists():
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({"date": self.day, "count": self.count}), encoding="utf-8")
            except OSError:
                pass
            self.unsaved = 0


USAGE = _Usage()


def _blacklisted(msg: str) -> BaoStockStopped:
    return BaoStockStopped(pick(L(
        f"BaoStock 暂停了本机 IP 的访问（{msg}）。原因通常是一天内请求超过 5 万次或多个连接同时访问；"
        "当年第一次暂停 6 小时后自动解除，再次暂停的时长按次数累加。可在 www.baostock.com/blacklist 查看解除时间",
        f"BaoStock has suspended this IP ({msg}), usually after more than 50,000 requests in a day or concurrent "
        "connections. The first suspension in a year lifts after 6 hours; later ones last longer. "
        "See www.baostock.com/blacklist for the release time")))


def _rows(rs) -> pd.DataFrame:
    out = []
    while rs.error_code == "0" and rs.next():
        out.append(rs.get_row_data())
    if rs.error_code != "0":
        if rs.error_code == BLACKLISTED:
            raise _blacklisted(rs.error_msg)
        raise ConnectionError(f"BaoStock: {rs.error_msg}")
    return pd.DataFrame(out, columns=rs.fields)


def _login():
    import baostock as bs
    lg = bs.login()
    if lg.error_code == BLACKLISTED:
        raise _blacklisted(lg.error_msg)
    if lg.error_code != "0":
        raise ConnectionError(f"BaoStock login failed / 登录失败: {lg.error_msg}")


def _login_quietly():
    """登录失败时不抛异常，留给查询时重试（黑名单除外）"""
    try:
        _login()
    except BaoStockStopped:
        raise
    except Exception:  # noqa: BLE001
        pass


def _query(fn, *args, retries: int = 4, **kw) -> pd.DataFrame:
    """查询失败时等待、重新登录后重试（服务器有时断开连接）；额度用完或进了黑名单时立即停止"""
    import time
    for attempt in range(retries):
        USAGE.take()
        try:
            return _rows(fn(*args, **kw))
        except BaoStockStopped:
            raise
        except Exception:  # noqa: BLE001 - BaoStock 断线时可能抛出各种套接字异常
            if attempt == retries - 1:
                raise
            time.sleep(1.5 * (attempt + 1))
            _login_quietly()


def _fetch_one(code: str, start: str, end: str) -> tuple[str, pd.DataFrame | None, str]:
    import baostock as bs
    try:
        k = _query(bs.query_history_k_data_plus, code, DAILY_FIELDS, start_date=start, end_date=end,
                   frequency="d", adjustflag="3")
        if k.empty:
            return code, None, ""
        adj = _query(bs.query_adjust_factor, code=code, start_date="1990-01-01", end_date=end)
        return code, process_daily(k, adj), ""
    except BaoStockStopped:
        raise
    except Exception as e:  # noqa: BLE001 - 单只失败不影响整体
        return code, None, f"{type(e).__name__}: {e}"


def _fetch_tr(code: str, start: str, end: str) -> pd.DataFrame:
    from ..data.akshare_src import csindex
    return csindex(code, start, end)


def listed_snapshots(basics: pd.DataFrame, dates) -> pd.DataFrame:
    """全 A 成员快照：每个日期当天已上市、还没退市的股票（退市日当天不再算）"""
    parts = []
    for d in pd.DatetimeIndex(dates):
        on = basics[(basics["ipo_date"] <= d) & (basics["out_date"].isna() | (basics["out_date"] > d))]
        parts.append(pd.DataFrame({"date": d, "code": on["code"].values, "name": on["name"].values}))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["date", "code", "name"])


HEAD_SLACK_DAILY = pd.Timedelta(days=15)      # 起始日落在长假里时，第一根 K 线最多晚这么多天
HEAD_SLACK_REPORT = pd.Timedelta(days=183)    # 新股的第一份财报一般在上市前后半年内
HEAD_SLACK_DIV = pd.Timedelta(days=366)       # 年度分红：起始年（或上市）之后一年内一般会有一次除权
DIV_RECHECK_DAYS = 30                         # 复权因子未变时，分红数据的最长兜底复查间隔（天）


def _missing_head(first, start, ipo, slack) -> bool:
    """本地最早的数据比起始日晚出 slack 以上，并且不是因为上市晚（上市日未知时当作缺）"""
    if pd.isna(first) or first <= start + slack:
        return False
    return ipo is None or first > ipo + slack


def tr_code(index_code: str) -> str | None:
    """价格指数代码 → 对应的全收益指数代码"""
    return next((u["tr"] for u in UNIVERSES.values() if u["index"] == index_code and "tr" in u), None)


class StockStore:
    def __init__(self, root: Path = ROOT, fetcher=_fetch_one, login=_login, worker_init=_login_quietly,
                 tr_fetcher=_fetch_tr):
        self.root = Path(root)
        self.fetcher, self.login, self.worker_init, self.tr_fetcher = fetcher, login, worker_init, tr_fetcher
        for sub in ("daily", "index", "universe"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    # ---------- 个股 ----------
    def _path(self, code: str) -> Path:
        return self.root / "daily" / f"{code}.parquet"

    def has(self, code: str) -> bool:
        return self._path(code).exists()

    def load(self, code: str) -> pd.DataFrame:
        return pd.read_parquet(self._path(code))

    def _manifest(self) -> dict:
        p = self.root / "manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def _save_manifest(self, m: dict):
        (self.root / "manifest.json").write_text(json.dumps(m, indent=0), encoding="utf-8")

    # ---------- 已请求过的最早起始（往前扩展起始日时判断要不要补前段） ----------
    def _starts(self) -> dict:
        """{类别: {代码: 起始}}，类别为 daily（日期字符串）/ fin / risk / div（年份）。
        只用来避免反复补同一段：本地数据比要求的起始晚、又查不到上市日期时，补过一次就记下来"""
        p = self.root / "starts.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def _record_starts(self, kind: str, starts: dict):
        allx = self._starts()
        have = allx.setdefault(kind, {})
        for code, s in starts.items():
            have[code] = min(s, have[code]) if code in have else s
        (self.root / "starts.json").write_text(json.dumps(allx, indent=0), encoding="utf-8")

    def _ipo_dates(self) -> dict:
        """代码 → 上市日期；没下载过 basics 时为空（只靠 starts.json 防重复）"""
        p = self.root / "basics.parquet"
        if not p.exists():
            return {}
        b = pd.read_parquet(p, columns=["code", "ipo_date"]).dropna()
        return dict(zip(b["code"], pd.to_datetime(b["ipo_date"])))

    def plan(self, codes: list[str], start: str, end: str) -> dict[str, tuple[str, str]]:
        """
        需要下载的 {代码: (起, 止)}：新股票下全量；已有的只补尾部；今天已检查过的跳过。
        起始日往前改了（本地最早一天明显晚于起始日，又不是因为上市晚）时整段重下，否则前段永远补不上
        """
        manifest, jobs, ipo = self._manifest(), {}, self._ipo_dates()
        tried = self._starts().get("daily", {})
        for code in codes:
            if not self.has(code):
                jobs[code] = (start, end)
                continue
            first = self.load(code).index[0]
            if _missing_head(first, pd.Timestamp(start), ipo.get(code), HEAD_SLACK_DAILY) \
                    and start < tried.get(code, "9999"):
                jobs[code] = (start, end)
                continue
            checked = manifest.get(code, "")
            if checked >= end:
                continue
            jobs[code] = (max(checked, first.strftime("%Y-%m-%d")), end)
        return jobs

    def _run_jobs(self, jobs: dict, fetch, on_ok, workers: int, progress=None, checkpoint=None) -> dict[str, str]:
        """
        通用的下载执行器；返回仍然失败的 {代码: 错误信息}
        - fetch(code, *args) -> (code, 数据, 错误信息)；成功时调用 on_ok(code, 数据)
        - 每完成 10 只调用一次 checkpoint() 保存进度，中途中断后可从断点继续
        - 一律单线程：BaoStock 不允许并发连接（会被列入黑名单）。workers 参数保留只为兼容旧调用，不再使用
        - 失败的最后再试一次；额度用完或进了黑名单（BaoStockStopped）时保存进度后整批停止
        """
        errors, finished, n = {}, set(), len(jobs)

        def handle(code, data, err):
            if err:
                errors[code] = err
            else:
                errors.pop(code, None)
                on_ok(code, data)
            finished.add(code)
            if checkpoint and len(finished) % 10 == 0:
                checkpoint()
            if progress:
                progress(min(len(finished), n), n)

        def sequential(todo):
            try:
                self.login()
            except BaoStockStopped:
                raise
            except Exception:  # noqa: BLE001 - 查询时还会重试登录
                pass
            for code in todo:
                handle(*fetch(code, *jobs[code]))

        try:
            sequential(list(jobs))
            if errors:                     # 失败的再试一次
                retry = list(errors)
                finished -= set(retry)
                sequential(retry)
        finally:
            USAGE.save()
            if checkpoint:
                checkpoint()
        return errors

    def update(self, codes: list[str], start: str, end: str, workers: int = 4, progress=None) -> dict[str, str]:
        """个股日线：并行下载 / 增量更新"""
        jobs = self.plan(codes, start, end)
        if not jobs:
            return {}
        manifest, tried = self._manifest(), {}

        def on_ok(code, df):
            if df is not None and len(df):
                if self.has(code):
                    old = self.load(code)
                    df = pd.concat([old[old.index < df.index[0]], df])
                df.to_parquet(self._path(code), compression="zstd")
            # 记录数据实际到达的日期（不是查询截止日）：收盘前运行过一次时，收盘后再运行仍会补取当天数据
            if self.has(code):
                manifest[code] = max(manifest.get(code, ""), self.load(code).index[-1].strftime("%Y-%m-%d"))
            if jobs[code][0] == start:
                tried[code] = start

        def save():
            self._save_manifest(manifest)
            if tried:
                self._record_starts("daily", tried)

        return self._run_jobs(jobs, self.fetcher, on_ok, workers, progress, save)

    # ---------- 财务数据 ----------
    def _fin_path(self, code: str) -> Path:
        return self.root / "fin" / f"{code}.parquet"

    def has_fin(self, code: str) -> bool:
        return self._fin_path(code).exists()

    def load_fin(self, code: str) -> pd.DataFrame:
        return _with_dates(pd.read_parquet(self._fin_path(code)))

    def plan_fundamentals(self, codes: list[str], start_year: int, today: dt.date | None = None) -> dict:
        """新股票下全部季度；已有的重下最近两个季度（有公司延迟披露）及之后的季度；今天已检查过的跳过"""
        return self._plan_quarterly(codes, start_year, self.has_fin, self.load_fin, self._fin_manifest(), today,
                                    "fin")

    def _plan_quarterly(self, codes, start_year, has, load, manifest, today=None, kind="fin") -> dict:
        """新股票下全部季度；已有的重下最近两个季度（有公司延迟披露）及之后的季度；今天已检查过的跳过。
        起始年往前改了（最早一期财报明显晚于起始年，又不是因为上市晚）时，再补上更早的那些季度"""
        from .fundamentals import quarters
        today = today or dt.date.today()
        qs = quarters(start_year, today)
        ipo, tried = self._ipo_dates(), self._starts().get(kind, {})
        first_q_end = pd.Timestamp(start_year, 3, 31)
        jobs = {}
        for code in codes:
            if not has(code):
                jobs[code] = (qs,)
                continue
            have = load(code)
            head = []
            if len(have) and start_year < tried.get(code, 9999):
                first = have["stat_date"].min()
                if _missing_head(first, first_q_end, ipo.get(code), HEAD_SLACK_REPORT):
                    head = [(y, q) for y, q in qs if pd.Timestamp(y, q * 3, 1) + pd.offsets.MonthEnd(0) < first]
            tail = []
            if manifest.get(code) != today.isoformat():
                last = have["stat_date"].max() if len(have) else pd.Timestamp(f"{start_year}-01-01")
                cut = (last - pd.DateOffset(months=3))
                tail = [(y, q) for y, q in qs if pd.Timestamp(y, q * 3, 1) >= cut.replace(day=1)] or qs[-2:]
            if head or tail:
                jobs[code] = (sorted(set(head) | set(tail)),)
        return jobs

    def _fin_manifest(self) -> dict:
        p = self.root / "fin_manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def update_fundamentals(self, codes: list[str], start_year: int = 2018, workers: int = 4, progress=None,
                            fetch=None) -> dict[str, str]:
        from .fundamentals import fetch_profit
        (self.root / "fin").mkdir(exist_ok=True)
        jobs = self.plan_fundamentals(codes, start_year)
        if not jobs:
            return {}
        manifest, today_s, tried = self._fin_manifest(), dt.date.today().isoformat(), {}

        def on_ok(code, df):
            if self.has_fin(code) and df is not None:
                old = self.load_fin(code)
                df = pd.concat([old[~old["stat_date"].isin(df["stat_date"])], df]).sort_values("stat_date")
            if df is not None:
                df.reset_index(drop=True).to_parquet(self._fin_path(code), compression="zstd")
            manifest[code] = today_s
            if jobs[code][0][0] == (start_year, 1):
                tried[code] = start_year

        def save():
            (self.root / "fin_manifest.json").write_text(json.dumps(manifest, indent=0), encoding="utf-8")
            if tried:
                self._record_starts("fin", tried)

        return self._run_jobs(jobs, fetch or fetch_profit, on_ok, workers, progress, save)

    # ---------- 排雷数据（资产负债表 + 现金流量表，见 fundamentals.fetch_risk） ----------
    def _risk_path(self, code: str) -> Path:
        return self.root / "risk" / f"{code}.parquet"

    def has_risk(self, code: str) -> bool:
        return self._risk_path(code).exists()

    def load_risk(self, code: str) -> pd.DataFrame:
        return _with_dates(pd.read_parquet(self._risk_path(code)))

    def _risk_manifest(self) -> dict:
        p = self.root / "risk_manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def plan_risk(self, codes: list[str], start_year: int, today: dt.date | None = None) -> dict:
        return self._plan_quarterly(codes, start_year, self.has_risk, self.load_risk, self._risk_manifest(), today,
                                    "risk")

    def risk_requests(self, codes: list[str], start_year: int) -> int:
        """还要多少次请求（界面据此估计要下载几天）"""
        from .fundamentals import RISK_REQUESTS_PER_QUARTER
        return sum(len(j[0]) for j in self.plan_risk(codes, start_year).values()) * RISK_REQUESTS_PER_QUARTER

    def update_risk(self, codes: list[str], start_year: int = 2018, workers: int = 4, progress=None,
                    fetch=None) -> dict[str, str]:
        from .fundamentals import fetch_risk
        (self.root / "risk").mkdir(exist_ok=True)
        jobs = self.plan_risk(codes, start_year)
        if not jobs:
            return {}
        manifest, today_s, tried = self._risk_manifest(), dt.date.today().isoformat(), {}

        def on_ok(code, df):
            if self.has_risk(code) and df is not None:
                old = self.load_risk(code)
                df = pd.concat([old[~old["stat_date"].isin(df["stat_date"])], df]).sort_values("stat_date")
            if df is not None:
                df.reset_index(drop=True).to_parquet(self._risk_path(code), compression="zstd")
            manifest[code] = today_s
            if jobs[code][0][0] == (start_year, 1):
                tried[code] = start_year

        def save():
            (self.root / "risk_manifest.json").write_text(json.dumps(manifest, indent=0), encoding="utf-8")
            if tried:
                self._record_starts("risk", tried)

        return self._run_jobs(jobs, fetch or fetch_risk, on_ok, workers, progress, save)

    # ---------- 分红送转 ----------
    def _div_path(self, code: str) -> Path:
        return self.root / "div" / f"{code}.parquet"

    def has_div(self, code: str) -> bool:
        return self._div_path(code).exists()

    def load_div(self, code: str) -> pd.DataFrame:
        return pd.read_parquet(self._div_path(code))

    def _div_manifest(self) -> dict:
        p = self.root / "div_manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def _adj_changed_since(self, code: str, since: dt.date) -> bool:
        """本地日线的后复权因子在 since（含）之后是否相对之前发生过跳变；无本地日线时保守返回 True"""
        if not self.has(code):
            return True
        s = pd.read_parquet(self._path(code), columns=["adj_factor"])["adj_factor"].dropna()
        if s.empty:
            return True
        ts = pd.Timestamp(since)
        recent = s[s.index >= ts]
        if recent.empty:
            return False
        prev = s[s.index < ts]
        base = float(prev.iloc[-1]) if len(prev) else float(recent.iloc[0])
        if base <= 0:
            return True
        return bool(((recent - base).abs() / base >= 1e-6).any())

    def plan_dividends(self, codes: list[str], start_year: int, today: dt.date | None = None) -> dict:
        """
        新股票下全部年份；已有的平时只在本地日线的后复权因子发生变化时重查（除权除息必改复权因子），
        复权因子未变时最多隔 DIV_RECHECK_DAYS 天兜底重查一次；今天已检查过的跳过。
        重查时从上次检查那年到今年（往年已定，不用重下）；1～2 月连去年一起；没有检查记录的从去年起
        """
        from .dividends import years
        today = today or dt.date.today()
        ys = years(start_year, today)
        manifest, jobs = self._div_manifest(), {}
        ipo, tried = self._ipo_dates(), self._starts().get("div", {})
        for code in codes:
            if not self.has_div(code):
                jobs[code] = (ys,)
                continue
            if start_year < tried.get(code, 9999):
                # 起始年往前改了：最早一次除权明显晚于起始年（又不是上市晚）时全部年份重下。没分过红的看不出来，不补
                ex = self.load_div(code)["ex_date"]
                if len(ex) and _missing_head(ex.min(), pd.Timestamp(start_year, 12, 31), ipo.get(code),
                                             HEAD_SLACK_DIV):
                    jobs[code] = (ys,)
                    continue
            if (last := manifest.get(code)) != today.isoformat():
                if last:
                    last_date = dt.date.fromisoformat(last)
                    if (today - last_date).days < DIV_RECHECK_DAYS and not self._adj_changed_since(code, last_date):
                        continue
                since = int(last[:4]) if last else today.year - 1
                if today.month <= 2:
                    since = min(since, today.year - 1)
                jobs[code] = ([y for y in ys if y >= since] or ys[-1:],)
        return jobs

    def _rights_path(self) -> Path:
        return self.root / "rights.parquet"

    def update_rights(self, fetch=None) -> str:
        """配股表（全市场一次下载，用来区分漏记的分红和配股）；每天最多一次。返回错误信息（成功为空）"""
        from .dividends import fetch_rights
        p = self._rights_path()
        if p.exists() and dt.date.fromtimestamp(p.stat().st_mtime) >= dt.date.today():
            return ""
        try:
            df = (fetch or fetch_rights)()
        except Exception as e:  # noqa: BLE001 - 东方财富接口不稳定：沿用旧表
            return f"{type(e).__name__}: {e}"
        self.root.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)
        return ""

    def load_rights(self) -> dict | None:
        """代码 -> 配股的股权登记日列表；从没下载成功过时为 None"""
        p = self._rights_path()
        if not p.exists():
            return None
        df = pd.read_parquet(p)
        return {c: list(g["record_date"]) for c, g in df.groupby("code")}

    def update_dividends(self, codes: list[str], start_year: int = 2018, workers: int = 4, progress=None,
                         fetch=None) -> dict[str, str]:
        from .dividends import fetch_dividends
        (self.root / "div").mkdir(exist_ok=True)
        if fetch is None:
            self.update_rights()
        jobs = self.plan_dividends(codes, start_year)
        if not jobs:
            return {}
        manifest, today_s, tried = self._div_manifest(), dt.date.today().isoformat(), {}

        def on_ok(code, df):
            if df is None:
                return
            if self.has_div(code):
                first_year = min(jobs[code][0])
                old = self.load_div(code)
                df = pd.concat([old[old["ex_date"].dt.year < first_year], df]).sort_values("ex_date")
            df.reset_index(drop=True).to_parquet(self._div_path(code), compression="zstd")
            manifest[code] = today_s
            if min(jobs[code][0]) == start_year:
                tried[code] = start_year

        def save():
            (self.root / "div_manifest.json").write_text(json.dumps(manifest, indent=0), encoding="utf-8")
            if tried:
                self._record_starts("div", tried)

        return self._run_jobs(jobs, fetch or fetch_dividends, on_ok, workers, progress, save)

    # ---------- 行业 ----------
    def update_industry(self) -> pd.DataFrame:
        """证监会行业分类（BaoStock 只提供当前分类，没有历史）"""
        import baostock as bs
        self.login()
        df = _query(bs.query_stock_industry)[["code", "industry"]]
        df["industry"] = df["industry"].replace("", "未分类")
        df.to_parquet(self.root / "industry.parquet")
        return df

    def load_industry(self) -> pd.Series:
        p = self.root / "industry.parquet"
        if not p.exists():
            return pd.Series(dtype=str)
        df = pd.read_parquet(p)
        return df.set_index("code")["industry"]

    # ---------- 数据包：导出 / 导入 ----------
    def export_zip(self) -> bytes:
        """把全部选股数据打成 zip（parquet 已压缩，zip 只做归档）"""
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for f in sorted(self.root.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(self.root).as_posix())
        return buf.getvalue()

    def import_zip(self, fileobj) -> int:
        """
        导入数据包：覆盖同名文件；进度记录取两边较新的日期。返回导入的个股数量。
        只接受本数据目录结构内的文件，拒绝绝对路径和 ".." 等越界路径。
        """
        import zipfile
        allowed_dirs = {"daily", "index", "universe", "fin", "div", "risk"}
        allowed_files = {"basics.parquet", "manifest.json", "industry.parquet", "fin_manifest.json",
                         "div_manifest.json", "risk_manifest.json", "starts.json", "rights.parquet"}
        extra_manifests = ("fin_manifest.json", "div_manifest.json", "risk_manifest.json")
        with zipfile.ZipFile(fileobj) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            for n in names:
                parts = Path(n).parts
                ok = (not Path(n).is_absolute() and ".." not in parts and
                      ((len(parts) == 2 and parts[0] in allowed_dirs and n.endswith(".parquet"))
                       or (len(parts) == 1 and parts[0] in allowed_files)))
                if not ok:
                    raise ValueError(f"unexpected file in data pack / 数据包中有不认识的文件: {n}")
            incoming = json.loads(z.read("manifest.json")) if "manifest.json" in names else {}
            incoming_extra = {m: json.loads(z.read(m)) for m in extra_manifests if m in names}
            for n in names:
                if n not in ("manifest.json", "starts.json", *extra_manifests):   # 进度记录需要合并，不能直接覆盖
                    target = self.root / n
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(n))
        # 导入的文件覆盖了本地的，两边的 starts.json 都不再可靠：删掉，下次按数据本身判断要不要补前段
        (self.root / "starts.json").unlink(missing_ok=True)
        merged = self._manifest()
        for code, d in incoming.items():
            merged[code] = max(d, merged.get(code, ""))
        self._save_manifest(merged)
        for m, incoming_m in incoming_extra.items():
            p = self.root / m
            have = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            for code, d in incoming_m.items():
                have[code] = max(d, have.get(code, ""))
            p.write_text(json.dumps(have, indent=0), encoding="utf-8")
        return sum(1 for n in names if n.startswith("daily/"))

    # ---------- 指数（基准 + 交易日历） ----------
    def update_index(self, code: str, start: str, end: str) -> pd.DataFrame:
        import baostock as bs
        self.login()
        df = _query(bs.query_history_k_data_plus, code, "date,open,close", start_date=start, end_date=end,
                    frequency="d")
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")[["open", "close"]].apply(pd.to_numeric, errors="coerce")
        path = self.root / "index" / f"{code}.parquet"
        if path.exists():           # 与已有的合并：下载较短的区间不会把更早的交易日删掉（指数决定交易日历）
            old = pd.read_parquet(path)
            df = pd.concat([old[~old.index.isin(df.index)], df]).sort_index()
        df.to_parquet(path)
        if tr_code(code):
            self.update_tr_index(tr_code(code), self._tr_from(tr_code(code), df.index[0], start), end)
        return df

    def _tr_from(self, code: str, first: pd.Timestamp, start: str) -> str:
        """全收益指数从哪天下载：还没有、或比价格指数（交易日历）开始得晚时，从价格指数第一天补齐"""
        path = self.root / "index" / f"{code}.parquet"
        if path.exists() and pd.read_parquet(path).index[0] <= first:
            return start
        return first.strftime("%Y-%m-%d")

    def ensure_tr_index(self, index_code: str) -> str:
        """全收益指数没覆盖价格指数的整个区间时补下载（升级后第一次载入、上次官网没连上）；已覆盖则什么都不做"""
        code, path = tr_code(index_code), self.root / "index" / f"{index_code}.parquet"
        if not code or not path.exists():
            return ""
        cal = pd.read_parquet(path).index
        tr = self.root / "index" / f"{code}.parquet"
        if tr.exists() and pd.read_parquet(tr).index.intersection(cal).size == cal.size:
            return ""
        return self.update_tr_index(code, cal[0].strftime("%Y-%m-%d"), cal[-1].strftime("%Y-%m-%d"))

    def update_tr_index(self, code: str, start: str, end: str) -> str:
        """全收益指数（中证指数官网）；失败只记日志、返回错误，回测退回价格指数并提示"""
        try:
            raw = pd.DataFrame(self.tr_fetcher(code, start, end))
            if raw.empty:
                raise ValueError("no data")
            df = raw.assign(date=pd.to_datetime(raw["date"])).set_index("date")[["close"]].astype(float)
        except Exception as e:  # noqa: BLE001
            log.warning("total return index %s: %s", code, e)
            return f"{type(e).__name__}: {e}"
        path = self.root / "index" / f"{code}.parquet"
        if path.exists():
            old = pd.read_parquet(path)
            df = pd.concat([old[~old.index.isin(df.index)], df]).sort_index()
        df.to_parquet(path)
        return ""

    def load_index(self, code: str) -> pd.DataFrame:
        return pd.read_parquet(self.root / "index" / f"{code}.parquet")

    # ---------- 历史成分股 ----------
    def update_universe(self, name: str, start: str, end: str, progress=None) -> pd.DataFrame:
        """在区间内每月月末查询一次成分股快照（指数一般半年调整一次，按月查足够）"""
        path = self.root / "universe" / f"{name}.parquet"
        old = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=["date", "code", "name"])
        done = set(pd.to_datetime(old["date"]).dt.strftime("%Y-%m-%d")) if len(old) else set()
        dates = [start] + [d.strftime("%Y-%m-%d") for d in pd.date_range(start, end, freq="ME")] + [end]
        if "query" not in UNIVERSES[name]:
            return self._update_listed(path, old, dates)
        import baostock as bs
        fn = getattr(bs, UNIVERSES[name]["query"])
        todo = [d for d in dict.fromkeys(dates) if d not in done]
        self.login()
        parts = [old]
        for i, d in enumerate(todo, 1):
            snap = _query(fn, date=d)
            parts.append(pd.DataFrame({"date": pd.Timestamp(d), "code": snap["code"], "name": snap["code_name"]}))
            if progress:
                progress(i, len(todo))
        uni = pd.concat(parts, ignore_index=True)
        uni["date"] = pd.to_datetime(uni["date"])
        uni = uni.drop_duplicates(["date", "code"]).sort_values(["date", "code"]).reset_index(drop=True)
        uni.to_parquet(path)
        return uni

    def _update_listed(self, path: Path, old: pd.DataFrame, dates: list[str]) -> pd.DataFrame:
        """全 A：先刷新上市 / 退市日期，再把已有的和新的快照日期全部按最新的 basics 重新生成"""
        basics = self.update_basics()
        all_dates = sorted(set(pd.to_datetime(old["date"])) | set(pd.to_datetime(dates))) if len(old) \
            else pd.to_datetime(dates)
        uni = listed_snapshots(basics, all_dates).sort_values(["date", "code"]).reset_index(drop=True)
        uni.to_parquet(path)
        return uni

    def load_universe(self, name: str) -> pd.DataFrame:
        return pd.read_parquet(self.root / "universe" / f"{name}.parquet")

    def has_universe(self, name: str) -> bool:
        return (self.root / "universe" / f"{name}.parquet").exists()

    # ---------- 基本信息 ----------
    def update_basics(self) -> pd.DataFrame:
        import baostock as bs
        self.login()
        df = _query(bs.query_stock_basic)
        df = df[df["type"] == "1"][["code", "code_name", "ipoDate", "outDate"]].rename(
            columns={"code_name": "name", "ipoDate": "ipo_date", "outDate": "out_date"})
        df["ipo_date"] = pd.to_datetime(df["ipo_date"], errors="coerce")
        df["out_date"] = pd.to_datetime(df["out_date"], errors="coerce")
        df.to_parquet(self.root / "basics.parquet")
        return df

    def load_basics(self) -> pd.DataFrame:
        return pd.read_parquet(self.root / "basics.parquet")


def today() -> str:
    return dt.date.today().strftime("%Y-%m-%d")


def _with_dates(df: pd.DataFrame) -> pd.DataFrame:
    """旧版本把「没有任何财报」的股票存成全 object 类型的空表，读入时转回日期 / 数字，免得算因子时报错"""
    for c in df.columns:
        if c in ("stat_date", "pub_date"):
            df[c] = pd.to_datetime(df[c], errors="coerce")
        elif df[c].dtype == object:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df
