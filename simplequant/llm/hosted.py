"""
SimpleQuant 云端 AI 托管服务客户端

服务端在 SimpleQuant-site/worker（默认 https://api.simplequant.org，可用环境变量
SIMPLEQUANT_HOSTED_URL 覆盖，便于本地测试）。
"""

from __future__ import annotations

import functools
import json
import os
import re
import ssl
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from ..i18n import L, pick
from ..paths import CACHE_DIR
from .config import CONFIG_DIR

_UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")

HOSTED_API_ROOT = os.environ.get("SIMPLEQUANT_HOSTED_URL", "https://api.simplequant.org").rstrip("/")
HOSTED_AI_BASE = HOSTED_API_ROOT if HOSTED_API_ROOT.endswith("/v1/ai") else f"{HOSTED_API_ROOT}/v1/ai"


@functools.lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """构造 HTTPS 校验上下文：合并系统根证书与 certifi 证书包，避免 macOS 打包版或缺失 GTS 根证书的 Windows 校验失败。"""
    try:
        ctx = ssl.create_default_context()
    except OSError:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
    try:
        import certifi
        cafile = certifi.where()
        if cafile and os.path.isfile(cafile):
            ctx.load_verify_locations(cafile=cafile)
    except Exception:  # noqa: BLE001 - certifi 不可用时退回系统默认证书
        pass
    return ctx


class HostedError(RuntimeError):
    """云端托管服务调用失败（鉴权失败、额度用尽、网络异常等）。"""

    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


def api_root() -> str:
    env = os.environ.get("SIMPLEQUANT_HOSTED_URL", "").strip().rstrip("/")
    base = env or HOSTED_API_ROOT
    if base.endswith("/v1/ai"):
        base = base[:-6]
    return base


def ai_base_url() -> str:
    return f"{api_root()}/v1/ai"


def device_id(config_dir: Path | None = None, telemetry_path: Path | None = None) -> str:
    """返回本机稳定的匿名设备编号（uuid4），用于新机免费体验计数。"""
    cdir = config_dir or CONFIG_DIR
    id_file = cdir / "device_id"
    try:
        saved = id_file.read_text(encoding="utf-8").strip().lower()
        if _UUID4_RE.match(saved):
            return saved
    except OSError:
        pass

    # 若匿名统计已生成过 install_id，则优先复用，保持同机一致
    tpath = telemetry_path or (CACHE_DIR / "telemetry.json")
    found = ""
    try:
        data = json.loads(tpath.read_text(encoding="utf-8"))
        cand = str(data.get("install_id", "")).strip().lower()
        if _UUID4_RE.match(cand):
            found = cand
    except (OSError, ValueError, AttributeError):
        pass

    val = found or str(uuid.uuid4())
    try:
        cdir.mkdir(parents=True, exist_ok=True)
        id_file.write_text(val, encoding="utf-8")
    except OSError:
        pass
    return val


def hosted_token(api_key: str = "") -> str:
    """解析托管接口凭证：已填额度码则用额度码，留空则使用本机免费体验凭证。"""
    code = (api_key or "").strip()
    if code:
        return code
    return f"trial:{device_id()}"


def _parse_err_body(raw: bytes) -> tuple[str, str]:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            return str(err.get("code", "")), str(err.get("message", ""))
    except ValueError:
        pass
    return "", ""


def _friendly_error(status: int, code: str, server_msg: str, lang: str = "zh") -> str:
    if code == "trial_exhausted":
        return pick(L(
            "当前设备的免费体验次数已用完，请前往「设置」填入托管额度码，或切换为自有 API Key。",
            "Free trial quota for this device has been exhausted. Enter a hosted voucher code in Settings or switch to your own API key.",
        ), lang)
    if code == "quota_exhausted":
        return pick(L(
            "当前额度码的 AI 使用次数已用完，请前往「设置」更换额度码，或切换为自有 API Key。",
            "AI quota for this voucher code has been exhausted. Enter a new voucher code in Settings or switch to your own API key.",
        ), lang)
    if code == "ai_not_included":
        return pick(L(
            "当前额度码不包含 AI 托管额度，请使用含 AI 额度的额度码，或切换为自有 API Key。",
            "This voucher code does not include AI hosting quota. Use a voucher with AI quota or switch to your own API key.",
        ), lang)
    if code == "invalid_voucher" or status == 401:
        return pick(L(
            "额度码无效，请核对后重试。",
            "Invalid voucher code. Please verify and try again.",
        ), lang)
    if status == 429:
        return pick(L("请求过于频繁，请稍后再试。", "Too many requests. Please try again later."), lang)
    if server_msg:
        return server_msg
    return pick(L(f"云端服务返回异常（HTTP {status}）。", f"Cloud service returned an error (HTTP {status})."), lang)


def query_quota(api_key: str = "", timeout: float = 10.0, lang: str = "zh") -> dict:
    """查询当前托管凭证（免费体验或额度码）的剩余次数。"""
    token = hosted_token(api_key)
    req = urllib.request.Request(
        f"{api_root()}/v1/ai/quota",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "SimpleQuant"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        code, msg = _parse_err_body(e.read())
        raise HostedError(_friendly_error(e.code, code, msg, lang), status=e.code, code=code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HostedError(pick(L(f"无法连接云端托管服务：{e}", f"Unable to reach hosted service: {e}"), lang)) from e


def _post_json(path: str, payload: dict, api_key: str = "", timeout: float = 120.0, lang: str = "zh") -> dict:
    """调用云端托管 JSON 接口并统一转换鉴权/额度错误。"""
    token = hosted_token(api_key)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{api_root()}{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "SimpleQuant",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        code, msg = _parse_err_body(e.read())
        raise HostedError(_friendly_error(e.code, code, msg, lang), status=e.code, code=code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HostedError(pick(L(f"无法连接云端托管服务：{e}", f"Unable to reach hosted service: {e}"), lang)) from e


def deep_iterate(payload: dict, api_key: str = "", timeout: float = 120.0, lang: str = "zh") -> dict:
    """云端托管专属：基于 V1 策略与可信度体检生成 V2 修订草案。"""
    return _post_json("/v1/ai/research/iterate", payload, api_key=api_key, timeout=timeout, lang=lang)


def deep_compare(payload: dict, api_key: str = "", timeout: float = 90.0, lang: str = "zh") -> dict:
    """云端托管专属：对比 V1 与 V2 实测结果并出具结论。"""
    return _post_json("/v1/ai/research/compare", payload, api_key=api_key, timeout=timeout, lang=lang)


def fetch_research_topics(timeout: float = 5.0) -> list[dict]:
    """拉取云端精选研究专题；离线或异常时返回空列表。"""
    req = urllib.request.Request(
        f"{api_root()}/v1/research/topics",
        headers={"User-Agent": "SimpleQuant"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            topics = data.get("topics")
            return list(topics) if isinstance(topics, list) else []
    except Exception:  # noqa: BLE001
        return []
