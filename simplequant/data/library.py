"""
本地数据库：下载/导入的行情统一保存为 parquet + json 元数据，回测时直接从这里读取。
目录：<项目>/data_cache/
"""

import json
import re
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from .base import FREQ_LABELS
from ..paths import CACHE_DIR

LIB_DIR = CACHE_DIR
ALIASES = "_aliases.json"     # 被新数据替换掉的旧 id → 新 id（界面记住的旧 id 自动改用新数据）


@dataclass
class DatasetMeta:
    id: str
    name: str            # 展示名，如 "510300 沪深300ETF"
    symbol: str
    source: str
    freq: str
    adjust: str = ""
    start: str = ""
    end: str = ""
    rows: int = 0
    created: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M"))
    extra: dict = field(default_factory=dict)

    @property
    def freq_label(self) -> str:
        return FREQ_LABELS.get(self.freq, self.freq)


def make_id(source: str, symbol: str, freq: str, adjust: str, start: str, end: str) -> str:
    raw = f"{source}_{symbol}_{freq}_{adjust or 'none'}_{start}_{end}"
    return re.sub(r"[^\w\-]+", "_", raw)


def save(df: pd.DataFrame, meta: DatasetMeta, lib_dir: Path = LIB_DIR) -> DatasetMeta:
    lib_dir.mkdir(parents=True, exist_ok=True)
    meta.rows = len(df)
    meta.start = df.index[0].strftime("%Y-%m-%d")
    meta.end = df.index[-1].strftime("%Y-%m-%d")
    df.to_parquet(lib_dir / f"{meta.id}.parquet")
    (lib_dir / f"{meta.id}.json").write_text(json.dumps(asdict(meta), ensure_ascii=False, indent=2), encoding="utf-8")
    from .. import telemetry
    telemetry.milestone("data")             # 第一次存下行情数据（下载、导入都走这里）
    return meta


def save_meta(meta: DatasetMeta, lib_dir: Path = LIB_DIR) -> None:
    """只改元数据（如补上名称），行情文件不动。
    行情文件已不在（补名称要联网等几十秒，这期间被新下载替换 / 合并删掉了）就不写，
    否则会写出一份没有行情文件的元数据，列表里有、一读就 FileNotFoundError（3.3.0 线上报错）"""
    if not exists(meta.id, lib_dir):
        return
    (lib_dir / f"{meta.id}.json").write_text(json.dumps(asdict(meta), ensure_ascii=False, indent=2), encoding="utf-8")


def load(dataset_id: str, lib_dir: Path = LIB_DIR) -> pd.DataFrame:
    return pd.read_parquet(lib_dir / f"{dataset_id}.parquet")


def exists(dataset_id: str, lib_dir: Path = LIB_DIR) -> bool:
    return (lib_dir / f"{dataset_id}.parquet").exists()


def list_datasets(lib_dir: Path = LIB_DIR) -> list[DatasetMeta]:
    """没有行情文件的元数据跳过（3.3.0 补名称留下的；保存时先写行情再写元数据，正常不会有）"""
    if not lib_dir.exists():
        return []
    metas = []
    for p in sorted(lib_dir.glob("*.json")):
        if p.name == ALIASES:
            continue
        if not p.with_suffix(".parquet").exists():
            continue
        try:
            metas.append(DatasetMeta(**json.loads(p.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError, TypeError):     # OSError：列出后、读取前被另一处删掉了
            continue
    return sorted(metas, key=lambda m: m.created, reverse=True)


def _symbol_sort_key(m: DatasetMeta) -> tuple:
    s = (m.symbol or "").strip()
    num = (0, int(s), s) if s.isdigit() else (1, 0, s.lower())
    return (num, m.freq, m.adjust, m.id)


def sort_by_symbol(metas: list[DatasetMeta]) -> list[DatasetMeta]:
    """按数字代码从小到大排序（非纯数字代码排在后面），同代码按周期、复权、id 稳定排序"""
    return sorted(metas, key=_symbol_sort_key)


def delete(dataset_id: str, lib_dir: Path = LIB_DIR) -> None:
    for ext in (".parquet", ".json"):
        (lib_dir / f"{dataset_id}{ext}").unlink(missing_ok=True)


def _aliases(lib_dir: Path) -> dict:
    try:
        return json.loads((lib_dir / ALIASES).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def replace(old_id: str, new_id: str, lib_dir: Path | None = None) -> None:
    """删掉旧数据，并记下由哪份新数据代替"""
    lib_dir = lib_dir or LIB_DIR
    delete(old_id, lib_dir)
    aliases = _aliases(lib_dir)
    aliases[old_id] = new_id
    aliases.pop(new_id, None)           # 新 id 以前被替换过、现在又下载回来
    (lib_dir / ALIASES).write_text(json.dumps(aliases, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve(dataset_id: str, lib_dir: Path | None = None) -> str:
    """已被替换的旧 id → 现在代替它的 id（可能被替换了不止一次）；没被替换过的原样返回"""
    aliases, seen = _aliases(lib_dir or LIB_DIR), set()
    while dataset_id in aliases and dataset_id not in seen:
        seen.add(dataset_id)
        dataset_id = aliases[dataset_id]
    return dataset_id
