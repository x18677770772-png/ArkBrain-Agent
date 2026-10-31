"""上游 Provider Adapter（裁决1：GW 内部多 Provider Adapter，业务零感知）。

M1+ 接三个 provider（D-013）：
  - ark ：火山方舟 Agent Plan，OpenAI 协议直通（deepseek-v4.1-flash）
  - mimo：小米 token plan，Anthropic 协议（mimo-v2.6-flash）——本文件做协议转换
  - baichuan：百川 M3-Plus，OpenAI 协议直通（自带循证 grounding/search_count）——首个扩位
"""
import httpx

# 上游端点（只读常量；key 从 .env 注入，不写死）
ARK_URL = "https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions"
MIMO_URL = "https://token-plan-cn.xiaomimimo.com/anthropic/v1/messages"
BAICHUAN_URL = "https://api.baichuan-ai.com/v1/chat/completions"

ARK_DEFAULT_MODEL = "deepseek-v4.1-flash"
MIMO_DEFAULT_MODEL = "mimo-v2.6-flash"
BAICHUAN_DEFAULT_MODEL = "Baichuan-M3-Plus"

# 透传字段（OpenAI 侧常见采样参数；两侧协议都认识的直接带）
_PASSTHROUGH = ("temperature", "top_p")

# Anthropic stop_reason → OpenAI finish_reason
_ANTHROPIC_STOP_TO_OPENAI = {
    "end_turn": "stop",
    "max_tokens": "length",
    "stop_sequence": "stop",
}


def build_ark_request(model: str, messages: list[dict], extra: dict,
                      api_key: str) -> httpx.Request:
    """ark：OpenAI 协议直通，只换 base、注入上游 key。"""
    body: dict = {"model": model, "messages": messages}
    if "max_tokens" in extra and extra["max_tokens"] is not None:
        body["max_tokens"] = extra["max_tokens"]
    for key in _PASSTHROUGH:
        if key in extra and extra[key] is not None:
            body[key] = extra[key]
    return httpx.Request(
        "POST", ARK_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=body,
    )


def build_baichuan_request(model: str, messages: list[dict], extra: dict,
                           api_key: str) -> httpx.Request:
    """baichuan：OpenAI 协议直通（M3-Plus 自带 grounding，响应含 search_count 透传）。"""
    body: dict = {"model": model, "messages": messages}
    if "max_tokens" in extra and extra["max_tokens"] is not None:
        body["max_tokens"] = extra["max_tokens"]
    for key in _PASSTHROUGH:
        if key in extra and extra[key] is not None:
            body[key] = extra[key]
    return httpx.Request(
        "POST", BAICHUAN_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=body,
    )


def openai_to_anthropic_body(model: str, messages: list[dict], extra: dict) -> dict:
    """OpenAI messages → Anthropic /v1/messages 请求体。

    - system 消息提升为顶层 system 字段（Anthropic 无 system 角色消息）
    - 只允许 user/assistant（M1 不支持 tool 调用，调用方传 tool 角色会被上游拒绝）
    - max_tokens 是 Anthropic 必填，缺省补 4096
    """
    system_parts: list[str] = []
    conversation: list[dict] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if not isinstance(content, str):
            # M1 只吃纯文本 content（多模态/分片 content 留后续）
            content = "" if content is None else str(content)
        if role == "system":
            system_parts.append(content)
        elif role in ("user", "assistant"):
            conversation.append({"role": role, "content": content})
        else:
            raise ValueError(f"mimo provider 不支持的消息角色: {role!r}（M1 仅 system/user/assistant）")

    body: dict = {
        "model": model,
        "messages": conversation,
        "max_tokens": extra.get("max_tokens") or 4096,
    }
    if system_parts:
        body["system"] = "\n\n".join(system_parts)
    for key in _PASSTHROUGH:
        if key in extra and extra[key] is not None:
            body[key] = extra[key]
    if extra.get("stop") is not None:
        stop = extra["stop"]
        body["stop_sequences"] = stop if isinstance(stop, list) else [stop]
    return body


def build_mimo_request(model: str, messages: list[dict], extra: dict,
                       api_key: str) -> httpx.Request:
    """mimo：OpenAI→Anthropic 转换后 POST，注入 x-api-key。"""
    return httpx.Request(
        "POST", MIMO_URL,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json=openai_to_anthropic_body(model, messages, extra),
    )


def anthropic_to_openai_response(resp: dict) -> dict:
    """Anthropic 响应 → OpenAI chat.completion 形状（业务方只见 OpenAI 协议）。"""
    text = "".join(
        block.get("text", "")
        for block in resp.get("content") or []
        if block.get("type") == "text"
    )
    usage = resp.get("usage") or {}
    prompt_tokens = usage.get("input_tokens") or 0
    completion_tokens = usage.get("output_tokens") or 0
    return {
        "id": resp.get("id", ""),
        "object": "chat.completion",
        "created": 0,  # Anthropic 响应不带 created；由上层不依赖该字段
        "model": resp.get("model", ""),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": _ANTHROPIC_STOP_TO_OPENAI.get(resp.get("stop_reason"), "stop"),
        }],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def extract_usage(openai_shaped: dict) -> tuple[int, int]:
    """从（已归一化的 OpenAI 形状）响应取 (prompt_tokens, completion_tokens)。"""
    usage = openai_shaped.get("usage") or {}
    return usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0


def extract_assistant_text(openai_shaped: dict) -> str:
    choices = openai_shaped.get("choices") or []
    if not choices:
        return ""
    return (choices[0].get("message") or {}).get("content") or ""
