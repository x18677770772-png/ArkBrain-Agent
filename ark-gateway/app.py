"""ark-gateway — 方舟统一网关 M1（全系统唯一 LLM 出口，D-003/D-011）。

端点（仅监听 127.0.0.1:3725）：
  GET  /healthz              —— 存活探针（无鉴权、无密钥泄漏面）
  POST /v1/chat/completions  —— OpenAI 兼容统一出口；Bearer ARK_GATEWAY_TOKEN 鉴权
  GET  /admin/metrics        —— 今日调用数/成本/各 provider 用量（同 token 鉴权）

调用链（裁决1 顺序铁律）：
  鉴权 → 限流 → 脱敏闸门 → provider 路由/协议转换 → 上游 → 响应还原 → llm_calls 审计
边界：只做 LLM 出入口与安全，不做业务编排/Agent 逻辑；业务方谁也不许绕过（D-003）。
TODO(M1+): 灰度分流槽 / L3 provider 预留（百川 M3-Plus 等）——本轮不实现，只留注释。
"""
import hashlib
import hmac
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import providers
from config import get_bool, get_env, get_int, get_price, validate_prices
from db import create_pool, fetch_today_metrics, insert_llm_call
from desensitize import Desensitizer
from migrate import run_migrations
from ratelimit import RateLimiter

log = logging.getLogger("ark-gateway")

PROVIDERS = ("ark", "mimo", "baichuan")
UPSTREAM_TIMEOUT_S = 120.0

# HTTP 状态 → 统一 error.code（上游错误体补齐/转换用）
_STATUS_ERROR_CODE = {
    400: "invalid_request_error", 401: "invalid_api_key", 403: "permission_denied",
    404: "not_found", 408: "upstream_timeout", 409: "conflict",
    413: "payload_too_large", 422: "invalid_request_error",
    429: "rate_limit_exceeded", 500: "internal_upstream_error",
    502: "upstream_bad_gateway", 503: "upstream_unavailable", 504: "upstream_timeout",
}


def _status_error_code(status: int) -> str:
    return _STATUS_ERROR_CODE.get(status, "upstream_error")


def _error_string(value: Any, fallback: str) -> str:
    """JSON 错误字段始终为稳定字符串；空值使用固定兜底。"""
    if value is None or value == "":
        return fallback
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _normalize_upstream_error(provider: str, status: int, content: Any) -> Any:
    """上游 4xx/5xx 错误体归一（M1 统一协议契约，Review 返工 P2）。

    - mimo（Anthropic 协议 {"type":"error","error":{...}}）→ OpenAI 风格
      {"error":{"message","type","code"}}，Anthropic 信封不外泄；
    - ark/OpenAI 形状原样透传，仅在缺省时补 error.code（HTTP 状态映射）。
    """
    if provider == "mimo":
        err = content.get("error") if isinstance(content, dict) else None
        if isinstance(err, dict):
            return {"error": {
                "message": _error_string(err.get("message"),
                                         _error_string(err.get("type"), "upstream_error")),
                "type": _error_string(err.get("type"), "api_error"),
                "code": _status_error_code(status),
            }}
        # mimo 返回了非预期结构：兜底包一层，绝不透出 Anthropic 形状
        message = (json.dumps(content, ensure_ascii=False)
                   if isinstance(content, (dict, list)) else str(content))
        return {"error": {"message": message[:500], "type": "api_error",
                          "code": _status_error_code(status)}}

    # ark / OpenAI 形状：原样透传，仅补缺失的 error.code
    if isinstance(content, dict) and isinstance(content.get("error"), dict):
        error = {**content["error"]}
        error.setdefault("code", _status_error_code(status))
        return {**content, "error": error}
    return content


# ---------------------------------------------------------------- 启动/配置

@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_prices()  # 单价 fail-fast：nan/inf/负值拒绝带病启动（Review 返工 P2）
    app.state.pool = await create_pool()
    applied = await run_migrations(app.state.pool)
    if applied:
        log.info("migrations applied: %s", applied)
    # 独立 httpx 客户端（测试里可整体替换 transport 为 MockTransport）
    app.state.http = httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_S)
    app.state.limiter = RateLimiter()
    if not get_env("ARK_GATEWAY_TOKEN"):
        log.warning("ARK_GATEWAY_TOKEN 未配置——所有请求将 401（fail-closed）")
    yield
    await app.state.http.aclose()
    await app.state.pool.close()


app = FastAPI(title="ark-gateway (M1)", lifespan=lifespan)


def _err(status: int, code: str, message: str = "") -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "ok": False, "error": {"code": code, "message": message or code},
    })


def _err_rid(status: int, code: str, request_id: str, message: str = "") -> JSONResponse:
    """带 X-Request-Id 的错误回包（直接返回 Response 时注入头不会自动带上，须显式带）。"""
    return JSONResponse(status_code=status,
                        headers={"X-Request-Id": request_id},
                        content={"ok": False, "error": {"code": code, "message": message or code}})


# ---------------------------------------------------------------- 请求契约

class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role: str
    content: Any = None  # str（M1 主路径）；list 分片 content 降级为 str()


class ChatRequest(BaseModel):
    """OpenAI chat.completions 兼容 + 网关扩展字段（provider/tenant_id/actor）。"""
    model_config = ConfigDict(extra="allow")  # 采样参数透传上游
    provider: str
    model: str | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    tenant_id: int = 1
    actor: str = "unknown"
    # 扩展：max_tokens/temperature/top_p/stop 从 extra 取（pydantic extra=allow）


# ---------------------------------------------------------------- 辅助

def _check_auth(request: Request) -> str | None:
    """校验 Bearer ARK_GATEWAY_TOKEN；通过返回 token 明文（限流 key 用），失败返回 None。"""
    expected = get_env("ARK_GATEWAY_TOKEN") or ""
    auth = request.headers.get("authorization") or ""
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if not expected or not token:
        return None
    return token if hmac.compare_digest(token, expected) else None


def _content_to_str(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # OpenAI 分片 content：[{type,text},...]
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(part.get("text") or "")
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return str(content)


def _estimate_cost(provider: str, prompt_tokens: int, completion_tokens: int) -> Decimal:
    """按 provider 单价表估算（元/百万 token，.env 可配；启动时已 validate_prices fail-fast）。"""
    if provider == "ark":
        price_in = get_price("ARK_PRICE_IN", 4.0)
        price_out = get_price("ARK_PRICE_OUT", 16.0)
    elif provider == "baichuan":
        price_in = get_price("BAICHUAN_PRICE_IN", 0.0)
        price_out = get_price("BAICHUAN_PRICE_OUT", 0.0)
    else:
        price_in = get_price("MIMO_PRICE_IN", 4.0)
        price_out = get_price("MIMO_PRICE_OUT", 16.0)
    cost = prompt_tokens / 1_000_000 * price_in + completion_tokens / 1_000_000 * price_out
    return Decimal(str(round(cost, 6)))


def _upstream_key(provider: str) -> str | None:
    if provider == "ark":
        return get_env("ARK_PLAN_KEY")
    if provider == "baichuan":
        return get_env("BAICHUAN_API_KEY")
    return get_env("MIMO_TOKEN")


def _prepare_outbound(req: "ChatRequest") -> tuple[str, list[dict], Desensitizer, str]:
    """构造 model/出域消息/脱敏器/prompt_sha256（主链路与 429 限流审计共用同一算法）。"""
    if req.provider == "ark":
        model = req.model or providers.ARK_DEFAULT_MODEL
    elif req.provider == "baichuan":
        model = req.model or providers.BAICHUAN_DEFAULT_MODEL
    else:
        model = req.model or providers.MIMO_DEFAULT_MODEL
    raw_messages = [{"role": m.role, "content": _content_to_str(m.content)}
                    for m in req.messages]
    desens = Desensitizer()
    if get_bool("ARK_GATEWAY_DESENS", True):
        messages = [{**m, "content": desens.clean(m["content"])} for m in raw_messages]
    else:
        messages = raw_messages
    prompt_text = "\n".join(m["content"] for m in messages)
    prompt_sha256 = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
    return model, messages, desens, prompt_sha256


async def _write_llm_call(req: "ChatRequest", request_id: str, model: str,
                          prompt_sha256: str, status: str, response_sha256: str,
                          ptok: int, ctok: int, duration_ms: int,
                          desens_hits: dict) -> None:
    """llm_calls 全量审计写入（ok/error/rate_limited 同一入口；失败留痕不吞主链路）。"""
    try:
        await insert_llm_call(
            app.state.pool,
            tenant_id=req.tenant_id, request_id=request_id,
            provider=req.provider, model=model,
            prompt_sha256=prompt_sha256, response_sha256=response_sha256,
            prompt_tokens=ptok, completion_tokens=ctok,
            cost_estimate=_estimate_cost(req.provider, ptok, ctok),
            duration_ms=duration_ms, actor=req.actor,
            desens_hits=desens_hits, status=status)
    except Exception:
        # 审计失败不能吞掉主链路结果，但必须留痕（全量审计是硬要求，失败要可追查）
        log.exception("llm_calls audit insert failed request_id=%s", request_id)


# ---------------------------------------------------------------- 主端点

@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "service": "ark-gateway", "version": "M1"}


@app.post("/v1/chat/completions")
async def chat_completions(req: ChatRequest, request: Request,
                           resp: Response) -> Any:
    entered_at = time.monotonic()  # 429 审计 duration_ms 计时起点（含脱敏计算耗时）

    # ---- 1. 鉴权（共享服务密钥；上游 key 永不出 GW）
    token = _check_auth(request)
    if token is None:
        return _err(401, "unauthorized", "缺少或错误的 Bearer ARK_GATEWAY_TOKEN")

    request_id = uuid.uuid4().hex
    resp.headers["X-Request-Id"] = request_id  # 运维追查 + 审计行定位

    # ---- 2. 限流（每 token 每分钟 N 次，超限 429；限流也全量审计，D-011/Review返工P1）
    limit = get_int("ARK_GATEWAY_RATE_LIMIT_PER_MIN", 60)
    if not app.state.limiter.allow(token, limit):
        # rate_limited 落 llm_calls：prompt_sha256 照算（脱敏后）、tokens/cost=0、
        # desens_hits 记实际值、duration_ms 记录；带 X-Request-Id 供对账
        model_rl, _, desens_rl, prompt_sha_rl = _prepare_outbound(req)
        await _write_llm_call(
            req, request_id, model_rl, prompt_sha_rl,
            status="rate_limited", response_sha256="", ptok=0, ctok=0,
            duration_ms=int((time.monotonic() - entered_at) * 1000),
            desens_hits=desens_rl.hits)
        return _err_rid(429, "rate_limit_exceeded", request_id,
                        f"每分钟最多 {limit} 次调用")

    # ---- 3. 基本参数校验
    if req.provider not in PROVIDERS:
        return _err(400, "unknown_provider", f"provider 仅支持 {PROVIDERS}")
    if req.stream:
        return _err(400, "stream_not_supported", "M1 仅支持非流式（stream=true 留后续）")

    # ---- 4. 脱敏闸门（最迟上游调用前；开关 ARK_GATEWAY_DESENS 默认 on）
    model, messages, desens, prompt_sha256 = _prepare_outbound(req)
    desens_on = get_bool("ARK_GATEWAY_DESENS", True)
    # 响应侧还原独立开关（默认 off——上游可编造占位符触发 PII 注入，D-012 安全权衡）
    restore_on = get_bool("ARK_GATEWAY_RESTORE", False)

    extra = dict(req.__pydantic_extra__ or {})  # 采样参数透传
    key = _upstream_key(req.provider)

    async def _audit(status: str, response_sha256: str, ptok: int, ctok: int,
                     duration_ms: int) -> None:
        await _write_llm_call(req, request_id, model, prompt_sha256, status,
                              response_sha256, ptok, ctok, duration_ms, desens.hits)

    # ---- 5. provider 路由（协议转换在 providers.py）
    if not key:
        await _audit("error", "", 0, 0, 0)
        return _err_rid(500, "provider_key_missing", request_id,
                        f"{req.provider} 上游 key 未配置")

    if req.provider == "ark":
        upstream_req = providers.build_ark_request(model, messages, extra, key)
    elif req.provider == "baichuan":
        upstream_req = providers.build_baichuan_request(model, messages, extra, key)
    else:
        try:
            upstream_req = providers.build_mimo_request(model, messages, extra, key)
        except ValueError as exc:
            await _audit("error", "", 0, 0, 0)
            return _err_rid(400, "unsupported_message_role", request_id, str(exc))

    started = time.monotonic()
    try:
        upstream_resp = await app.state.http.send(upstream_req)
        duration_ms = int((time.monotonic() - started) * 1000)
        raw_body = await upstream_resp.aread()
    except httpx.TimeoutException:
        duration_ms = int((time.monotonic() - started) * 1000)
        await _audit("error", "", 0, 0, duration_ms)
        return _err_rid(504, "upstream_timeout", request_id, f"{req.provider} 上游超时")
    except httpx.HTTPError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        await _audit("error", "", 0, 0, duration_ms)
        log.warning("upstream error provider=%s request_id=%s err=%s",
                    req.provider, request_id, type(exc).__name__)
        return _err_rid(502, "upstream_unreachable", request_id,
                        f"{req.provider} 上游不可达")

    # ---- 6. 响应归一化（mimo：Anthropic → OpenAI，含错误体）+ 脱敏还原
    if upstream_resp.status_code >= 400:
        await _audit("error", hashlib.sha256(raw_body).hexdigest(), 0, 0, duration_ms)
        try:
            content = upstream_resp.json()
        except ValueError:  # 上游错误体非 JSON：截断透传，不裸抛 500
            content = {"error": {"message": raw_body.decode("utf-8", "replace")[:500]}}
        content = _normalize_upstream_error(req.provider, upstream_resp.status_code, content)
        return JSONResponse(status_code=upstream_resp.status_code,
                            headers={"X-Request-Id": request_id},
                            content=content)

    try:
        upstream_json = json.loads(raw_body)
    except ValueError:
        await _audit("error", hashlib.sha256(raw_body).hexdigest(), 0, 0, duration_ms)
        return _err_rid(502, "upstream_bad_json", request_id,
                        f"{req.provider} 上游返回非 JSON")
    if req.provider == "mimo":
        shaped = providers.anthropic_to_openai_response(upstream_json)
    else:
        shaped = upstream_json
    ptok, ctok = providers.extract_usage(shaped)
    assistant_text = providers.extract_assistant_text(shaped)
    # 响应还原：默认 off（D-012）；on 时按 desens.restore 三重约束执行
    if desens_on and restore_on and assistant_text and shaped.get("choices"):
        assistant_text = desens.restore(assistant_text)
        shaped["choices"][0]["message"]["content"] = assistant_text

    response_sha256 = hashlib.sha256(assistant_text.encode("utf-8")).hexdigest()
    await _audit("ok", response_sha256, ptok, ctok, duration_ms)
    return shaped


@app.get("/admin/metrics")
async def admin_metrics(request: Request) -> Any:
    if _check_auth(request) is None:
        return _err(401, "unauthorized", "缺少或错误的 Bearer ARK_GATEWAY_TOKEN")
    metrics = await fetch_today_metrics(app.state.pool)
    return {"date": time.strftime("%Y-%m-%d"), **metrics}
