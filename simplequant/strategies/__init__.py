"""
策略入口
策略统一用一个"策略描述"字典表示，既能保存成 JSON，也能直接拿去回测：
    {"kind": "template", "template": "sma_cross", "params": {"fast": 5, "slow": 20, "position_pct": 95}}
    {"kind": "rule", "rule": {...}}
    {"kind": "code", "code": "class Strategy(PerAsset): ...", "params": {...}}   （见 code_strategy.py）
"""

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .registry import TEMPLATES, Template, Param
from . import templates as _templates  # noqa: F401  注册内置模板
from .rule_strategy import RuleStrategy
from . import code_strategy
from ..i18n import pick, tr
from ..rules import describe_rule, describe_ind, describe_condition, INDICATORS
from ..rules.schema import MAX_DAYS, MAX_COOLDOWN, MAX_ADDS
from ..paths import STRATEGY_DIR

STORE_DIR = STRATEGY_DIR


def resolve(spec: dict):
    """策略描述 -> (策略类, 参数)"""
    if spec.get("kind") == "code":
        return code_strategy.resolve(spec)
    if spec.get("kind") == "rule":
        rule = spec["rule"]
        return RuleStrategy, {"rule": rule, "position_pct": rule.get("position_pct", 95)}
    tpl = TEMPLATES[spec["template"]]
    return tpl.cls, {**tpl.defaults(), **(spec.get("params") or {})}


def describe(spec: dict, lang: str = "zh") -> str:
    if spec.get("kind") == "code":
        return code_strategy.describe(spec, lang)
    if spec.get("kind") == "rule":
        return describe_rule(spec["rule"], lang)
    if spec.get("kind") == "selection":
        return describe_selection(spec, lang)
    tpl = TEMPLATES[spec["template"]]
    params = {**tpl.defaults(), **(spec.get("params") or {})}
    sep = "，" if lang == "zh" else ", "
    return (f"【{tr('rule.template', lang)}】{pick(tpl.label, lang)}\n"
            + sep.join(f"{pick(p.label, lang)}={params[p.name]:g}" for p in tpl.params))


def describe_selection(spec: dict, lang: str = "zh") -> str:
    from ..stocks import FACTORS, UNIVERSES, REBALANCE, WEIGHTING   # 延迟导入，避免循环依赖
    reb = spec.get("rebalance", "monthly")
    reb_text = pick(REBALANCE[reb], lang) if reb in REBALANCE else tr("sel.every_n", lang, n=reb)
    if spec.get("skip_months"):
        reb_text += ("，" if lang == "zh" else ", ") + tr("sel.skip_months", lang, months=(
            "、" if lang == "zh" else ", ").join(str(m) for m in spec["skip_months"]))
    sep = "、" if lang == "zh" else ", "
    weighting = spec.get("weighting", "manual")
    if weighting == "manual":
        facs = sep.join(
            tr("sel.factor_item", lang, name=pick(FACTORS.get(f["key"], {}).get("label", f["key"]), lang),
               dir=tr("sel.dir_up" if f.get("direction", 1) > 0 else "sel.dir_down", lang), w=f"{f.get('weight', 1):g}")
            for f in spec["factors"])
    else:   # IC 加权 / 机器学习：方向和权重由历史数据自动决定，只列因子名
        names = sep.join(pick(FACTORS.get(f["key"], {}).get("label", f["key"]), lang) for f in spec["factors"])
        how = pick(WEIGHTING.get(weighting, WEIGHTING["manual"]), lang)
        if weighting == "ml":
            from ..stocks.ml import MODELS, PARAM_LABELS, config
            cfg = config(spec)
            how = pick(MODELS[cfg["model"]], lang) + ("，" if lang == "zh" else ", ") +                 ("，" if lang == "zh" else ", ").join(f"{pick(PARAM_LABELS[k], lang)} {v:g}"
                                                     for k, v in cfg.items() if k != "model")
        facs = f"{names}（{how}）" if lang == "zh" else f"{names} ({how})"
    from ..stocks.selection import (keep_top_n, uses_buffer, uses_drawdown_stop, drawdown_stop_threshold,
                                    industry_filter_of, industry_short, uses_risk_exempt_fin, active_factor_filters,
                                    allocation_mode, effective_max_single_pct, max_single_pct_of)
    neutral = [tr(f"sel.neutral_{k}", lang) for k, v in (spec.get("neutralize") or {}).items() if v]
    top_text = tr("sel.top_n", lang, n=spec["top_n"]) + (
        tr("sel.keep_n", lang, m=keep_top_n(spec)) if uses_buffer(spec) else "")
    text = (f"【{tr('sel.kind', lang)}】{pick(UNIVERSES[spec['universe']]['label'], lang)} · {reb_text} · "
            + top_text + f"\n【{tr('sel.factors', lang)}】{facs}")
    if neutral:
        text += f"\n【{tr('sel.neutral', lang)}】" + sep.join(neutral)
    market = spec.get("market") or {}
    for side, key in (("sell", "sel.market_out"), ("buy", "sel.market_back")):
        block = market.get(side) or {}
        if block.get("conditions"):
            joiner = tr("rule.and" if block.get("logic", "all") == "all" else "rule.or", lang)
            text += f"\n【{tr(key, lang)}】" + joiner.join(describe_condition(c, lang) for c in block["conditions"])
    if (market.get("sell") or {}).get("conditions") and not (market.get("buy") or {}).get("conditions"):
        text += f"\n【{tr('sel.market_back', lang)}】" + tr("sel.market_back_auto", lang)
    if uses_drawdown_stop(spec):
        dd_pct = drawdown_stop_threshold(spec) * 100
        text += f"\n【{tr('sel.dd_stop_title', lang)}】" + tr("sel.dd_stop_desc", lang, dd=f"{dd_pct:g}")
    is_cb = UNIVERSES[spec["universe"]].get("kind") == "cb"
    if is_cb:                                                        # 可转债：价格上限等条件 + 因子区间条件
        from ..bonds.panel import CB_FILTERS, cb_filters
        flt = cb_filters(spec.get("filters"))
        items = [f"{pick(m['label'], lang)} {flt[k]:g}" for k, m in CB_FILTERS.items() if flt.get(k) is not None]
    else:                                                            # 股票：行业、价格/市值、排雷与因子区间条件
        from ..stocks.panel import STOCK_FILTERS, RISK_FILTERS
        flt = spec.get("filters") or {}
        items = []
        ind_flt = industry_filter_of(flt)
        if ind_flt is not None:
            ind_mode, inds = ind_flt
            shown = sep.join(industry_short(x) if lang == "zh" else x for x in inds[:4])
            if len(inds) > 4:
                shown += tr("sel.ind_more", lang, n=len(inds))
            items.append(tr("sel.ind_include" if ind_mode == "include" else "sel.ind_exclude", lang, items=shown))
        items.extend(f"{pick(m['label'], lang)} {float(flt[k]):g}"
                     for k, m in {**STOCK_FILTERS, **RISK_FILTERS}.items() if flt.get(k) not in (None, ""))
        if uses_risk_exempt_fin(spec):
            items.append(tr("sel.risk_exempt_fin", lang))
    for ff in active_factor_filters(spec.get("filters")):
        fname = pick(FACTORS[ff["key"]]["label"], lang) if ff["key"] in FACTORS else ff["key"]
        lo, hi = ff["min"], ff["max"]
        if ff["mode"] == "pct":
            scope = tr("sel.ff_scope_ind", lang) if ff["scope"] == "industry" and not is_cb else ""
            if lo is not None and hi is not None:
                items.append(tr("sel.ff_pct_both", lang, name=fname, scope=scope, lo=f"{lo:g}", hi=f"{hi:g}"))
            elif lo is not None:
                items.append(tr("sel.ff_pct_min", lang, name=fname, scope=scope, lo=f"{lo:g}"))
            else:
                items.append(tr("sel.ff_pct_max", lang, name=fname, scope=scope, hi=f"{hi:g}"))
        else:
            if lo is not None and hi is not None:
                items.append(tr("sel.ff_val_both", lang, name=fname, lo=f"{lo:g}", hi=f"{hi:g}"))
            elif lo is not None:
                items.append(tr("sel.ff_val_min", lang, name=fname, lo=f"{lo:g}"))
            else:
                items.append(tr("sel.ff_val_max", lang, name=fname, hi=f"{hi:g}"))
    if items:
        text += f"\n【{tr('sel.filters', lang)}】" + sep.join(items)
    if spec.get("dividend") == "cash":
        text += " · " + tr("sel.div_cash", lang)
    if allocation_mode(spec) == "rank":
        max_single_pct = max_single_pct_of(spec)
        cap = effective_max_single_pct(spec.get("position_pct", 95), spec["top_n"], max_single_pct)
        key = "sel.alloc_rank_auto" if max_single_pct is None else "sel.alloc_rank"
        text += f"\n【{tr('sel.alloc_title', lang)}】" + tr(key, lang, cap=cap)
    return text


def runnable_on_single_assets(spec: dict) -> bool:
    """模板/规则/代码策略可以在单标的回测和参数优化里用；选股策略只能在选股页用"""
    return spec.get("kind") in ("rule", "template", "code")


def min_assets(spec: dict) -> int:
    if spec.get("kind") == "code":
        return code_strategy.min_assets(spec)
    return TEMPLATES[spec["template"]].min_assets if spec.get("kind") == "template" else 1


def is_valid_combo(spec: dict) -> bool:
    """参数组合是否有意义（模板声明的约束）"""
    if spec.get("kind") != "template":
        return True
    tpl = TEMPLATES[spec["template"]]
    return tpl.constraint is None or tpl.constraint({**tpl.defaults(), **(spec.get("params") or {})})


# ---------- 可调参数（参数优化用） ----------
@dataclass
class Tunable:
    path: str            # 在策略描述里的位置，如 "params.fast" / "rule.buy.conditions.0.left.params.period"
    label: str
    value: float
    is_int: bool
    min: float | None = None
    max: float | None = None


def tunables(spec: dict, lang: str = "zh") -> list[Tunable]:
    out = []
    if spec.get("kind") == "template":
        tpl = TEMPLATES[spec["template"]]
        params = {**tpl.defaults(), **(spec.get("params") or {})}
        for p in tpl.params:
            out.append(Tunable(f"params.{p.name}", pick(p.label, lang), params[p.name], p.is_int, p.min, p.max))
        return out

    if spec.get("kind") == "code":       # 代码里 params 声明的数值参数
        cls, params = code_strategy.resolve(spec)
        for k, v in params.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                lo, hi = (10, 100) if k == "position_pct" else (None, None)
                out.append(Tunable(f"params.{k}", k, v, isinstance(v, int), lo, hi))
        return out

    rule = spec["rule"]
    for side in ("buy", "sell"):
        for i, c in enumerate((rule.get(side) or {}).get("conditions", [])):
            prefix = f"{tr('rule.' + side, lang)}{'' if lang == 'zh' else ' #'}{i + 1}"
            for pos in ("left", "right"):
                s = c.get(pos) or {}
                base = f"rule.{side}.conditions.{i}.{pos}"
                if "value" in s:
                    what = "数值" if lang == "zh" else "value"
                    out.append(Tunable(f"{base}.value", f"{prefix} · {what}", s["value"], False))
                    continue
                for name, plabel, default in INDICATORS.get(s.get("ind"), {}).get("params", []):
                    v = (s.get("params") or {}).get(name, default)
                    out.append(Tunable(f"{base}.params.{name}",
                                       f"{prefix} · {describe_ind(s, lang)} · {pick(plabel, lang)}",
                                       v, isinstance(default, int), min=1 if isinstance(default, int) else 0.1))
            if c.get("days", 1) > 1:             # 设了「连续 N 根 K 线」才列出
                what = "连续 K 线数" if lang == "zh" else "bars in a row"
                out.append(Tunable(f"rule.{side}.conditions.{i}.days", f"{prefix} · {what}", c["days"], True, 1, MAX_DAYS))
    out.append(Tunable("rule.position_pct", tr("rule.position", lang) + " (%)",
                       rule.get("position_pct", 95), True, 10, 100))
    if rule.get("cooldown"):
        out.append(Tunable("rule.cooldown", tr("rule.cooldown_title", lang), rule["cooldown"], True, 0, MAX_COOLDOWN))
    if scale := rule.get("scale"):
        title = tr("rule.scale_title", lang)
        out.append(Tunable("rule.scale.adds", f"{title} · {'加仓次数' if lang == 'zh' else 'adds'}", scale["adds"],
                           True, 1, MAX_ADDS))
        if scale.get("when") != "signal":
            out.append(Tunable("rule.scale.pct", f"{title} · {'涨跌幅' if lang == 'zh' else 'move'} (%)",
                               scale["pct"], False, 0.1, 99))
    return out


def set_path(spec: dict, path: str, value) -> dict:
    """返回修改了 path 处数值的新策略描述"""
    new = copy.deepcopy(spec)
    keys = path.split(".")
    node = new
    for k in keys[:-1]:
        node = node[int(k)] if isinstance(node, list) else node.setdefault(k, {})
    node[keys[-1]] = value
    return new


# ---------- 保存的策略 ----------
def _path(name: str, store_dir: Path) -> Path:
    return store_dir / (re.sub(r'[\\/:*?"<>|]+', "_", name.strip()) + ".json")


def save_strategy(name: str, spec: dict, store_dir: Path = STORE_DIR, *, broker: dict | None = None) -> Path:
    """
    broker：一起记下的资金与费率（asdict(BrokerConfig)；也可以直接放在 spec["broker"] 里）。
    没给时沿用同名文件里原来记的（在策略页改规则后重新保存，不丢回测页存下的资金）
    """
    store_dir.mkdir(parents=True, exist_ok=True)
    path = _path(name, store_dir)
    data = {"name": name, **spec}
    if broker is not None:
        data["broker"] = broker
    elif "broker" not in data and path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8")).get("broker")
        except (json.JSONDecodeError, AttributeError):
            old = None
        if isinstance(old, dict):
            data["broker"] = old
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read_all(store_dir: Path) -> dict[str, dict]:
    """文件名 → 文件内容（含 name；选股策略可能带 broker）"""
    if not store_dir.exists():
        return {}
    out = {}
    for p in sorted(store_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out[d.pop("name", p.stem)] = d
        except json.JSONDecodeError:
            continue
    return out


def list_strategies(store_dir: Path = STORE_DIR) -> dict[str, dict]:
    """名字 → 策略描述（不含保存时一起记下的资金与费率，见 strategy_brokers）"""
    return {n: {k: v for k, v in d.items() if k != "broker"} for n, d in _read_all(store_dir).items()}


def strategy_brokers(store_dir: Path = STORE_DIR) -> dict[str, dict]:
    """名字 → 保存时的资金与费率（asdict(BrokerConfig)，选股页保存时写入）；没记的策略不在其中"""
    return {n: d["broker"] for n, d in _read_all(store_dir).items() if isinstance(d.get("broker"), dict)}


def delete_strategy(name: str, store_dir: Path = STORE_DIR) -> None:
    _path(name, store_dir).unlink(missing_ok=True)
