"""工具页共用的本地场内基金日线。"""

import re

import numpy as np
import pandas as pd

from . import library
from .base import RAW_CLOSE
from .cash_dividend import asset_kind


def is_code(code: str) -> bool:
    return re.fullmatch(r"(?:sh\.(?:50|51|52|56|58)|sz\.(?:15|16|18))\d{4}", code) is not None


def datasets() -> dict[str, list[library.DatasetMeta]]:
    """按交易所代码分组，仅接受可识别的本地基金日线。"""
    result = {}
    for meta in library.list_datasets(library.LIB_DIR):
        symbol = str(meta.symbol).lower()
        if meta.freq != "1d" or not re.fullmatch(r"(?:(?:sh|sz)\.)?\d{6}", symbol):
            continue
        exchange, _, code = symbol.rpartition(".")
        kind = asset_kind(meta)
        if kind != "fund" and not (kind is None and meta.source != "csv" and is_code(symbol)):
            continue
        exchange = exchange or ("sz" if code.startswith(("15", "16", "18")) else "sh")
        result.setdefault(f"{exchange}.{code}", []).append(meta)
    return result


def name(meta: library.DatasetMeta) -> str:
    return meta.name.removeprefix(f"{meta.symbol} ").strip() or meta.symbol


def securities(basics: pd.DataFrame | None, funds: dict) -> pd.DataFrame | None:
    """让现有代码、名称搜索与粘贴解析同时识别股票和本地基金。"""
    if not funds:
        return basics
    rows = pd.DataFrame({"code": list(funds), "name": [name(items[0]) for items in funds.values()]})
    return pd.concat([basics, rows], ignore_index=True).drop_duplicates("code", keep="last")


def load(metas: list[library.DatasetMeta], end=None) -> tuple[library.DatasetMeta | None, pd.DataFrame]:
    """保留一份连续的价格序列，并用同日的本地不复权价格补足市值口径。"""
    def rank(meta):
        last = min(meta.end, str(pd.Timestamp(end).date())) if end is not None else meta.end
        return last, bool(meta.adjust), meta.adjust == "hfq", -int(meta.start.replace("-", "") or 0)

    chosen = None
    bars = pd.DataFrame()
    for meta in sorted(metas, key=rank, reverse=True):
        try:
            data = library.load(meta.id, library.LIB_DIR).loc[:end]
        except (OSError, ValueError):
            continue
        if "close" not in data:
            continue
        data = data.loc[data["close"].gt(0) & np.isfinite(data["close"])]
        if data.empty:
            continue
        raw = data["close"] if not meta.adjust else data.get(RAW_CLOSE)
        if raw is not None:
            raw = raw.where(raw.gt(0) & np.isfinite(raw))
        if chosen is None:
            chosen, bars = meta, data.copy()
            bars[RAW_CLOSE] = raw if raw is not None else float("nan")
            if pd.notna(bars[RAW_CLOSE].iloc[-1]):
                break
        elif raw is not None:
            bars[RAW_CLOSE] = bars[RAW_CLOSE].combine_first(raw.reindex(bars.index))
            if pd.notna(bars[RAW_CLOSE].iloc[-1]):
                break
    return chosen, bars
