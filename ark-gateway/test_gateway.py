"""ark-gateway 测试（pytest + httpx MockTransport，不真调上游、不需要真 key）。

覆盖：脱敏三模式单元 / mimo OpenAI↔Anthropic 协议转换 / ark 直通 / 审计落库断言 /
限流触发 / 鉴权 / 脱敏开关 / metrics。
DB 用真 arkbrain-pg（与 ark-api test_slice.py 同一开发库）；测试行以 actor='pytest' 标记，
每个用例 teardown 清理。

Run: cd ark-gateway && python3 -m pytest test_gateway.py -v
"""
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 测试环境：os.environ 优先于 .env（config.get_env 语义），保证用例可复现
os.environ.setdefault("DATABASE_URL", "postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain")
os.environ.setdefault("ARK_GATEWAY_TOKEN", "test-gw-token")
os.environ.setdefault("ARK_PLAN_KEY", "test-ark-upstream-key")
os.environ.setdefault("MIMO_TOKEN", "test-mimo-upstream-key")
os.environ.setdefault("ARK_GATEWAY_DESENS", "on")
os.environ.setdefault("ARK_GATEWAY_RATE_LIMIT_PER_MIN", "60")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from desensitize import Desensitizer, id_checksum_ok  # noqa: E402
from providers import (anthropic_to_openai_response, openai_to_anthropic_body)  # noqa: E402

AUTH = {"Authorization": "Bearer test-gw-token"}

# 经 GB11643 校验位算法验算过的合法 18 位身份证（11010519491231002X）
VALID_ID = "11010519491231002X"
INVALID_ID = "110105194912310021"  # 末位校验不过


# ---------------------------------------------------------------- DB 辅助（真 PG）

def _run(coro):
    return asyncio.run(coro)


async def _with_conn(sql: str, *args):
    import asyncpg
    from db import load_dsn
    conn = await asyncpg.connect(load_dsn())
    try:
        if args or "?" in sql:
            return await conn.fetch(sql, *args)
        return await conn.execute(sql)
    finally:
        await conn.close()


def db_cleanup() -> None:
    try:
        _run(_with_conn("DELETE FROM llm_calls WHERE actor LIKE 'pytest%'"))
    except Exception as exc:  # 首次进入时表可能尚未由 lifespan 迁移创建
        if "does not exist" not in str(exc):
            raise


def db_fetch_call(request_id: str):
    rows = _run(_with_conn("SELECT * FROM llm_calls WHERE request_id = $1", request_id))
    if not rows:
        return None
    row = dict(rows[0])
    if isinstance(row.get("desens_hits"), str):  # 裸连接无 jsonb codec，手动还原
        row["desens_hits"] = json.loads(row["desens_hits"])
    return row


# ---------------------------------------------------------------- fixtures

@pytest.fixture()
def gw(monkeypatch):
    """每个用例独立 TestClient（lifespan 会跑迁移+建池+重置限流器）。"""
    monkeypatch.setenv("ARK_GATEWAY_RATE_LIMIT_PER_MIN", "60")
    monkeypatch.setenv("ARK_GATEWAY_DESENS", "on")
    db_cleanup()
    import app as app_module
    with TestClient(app_module.app) as client:
        yield client
    db_cleanup()


def mock_upstream(handler):
    """把 app.state.http 换成 MockTransport 客户端；返回 captured 请求记录 dict。"""
    import app as app_module
    captured: dict = {}

    def _wrapped(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return handler(request, captured)

    app_module.app.state.http = httpx.AsyncClient(
        transport=httpx.MockTransport(_wrapped))
    return captured


def ark_ok_response(_request, _captured):
    return httpx.Response(200, json={
        "id": "chatcmpl-ark-1", "object": "chat.completion",
        "model": "deepseek-v4.1-flash",
        "choices": [{"index": 0,
                     "message": {"role": "assistant", "content": "收到，正在整理方案"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def mimo_ok_response(_request, _captured):
    # 上游只见占位符，回显占位符（真实模型行为）——还原路径由此被真正锻炼
    return httpx.Response(200, json={
        "id": "msg_test_1", "type": "message", "role": "assistant",
        "model": "mimo-v2.6-flash",
        "content": [{"type": "text", "text": "已记录[NAME_1]的诉求：回访电话[PHONE_1]"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 8, "output_tokens": 4},
    })


# ================================================================ 脱敏三模式（单元）

def test_phone_replaced_and_deduped():
    d = Desensitizer()
    out = d.clean("联系电话13812345678，备用13812345678，另一13911112222")
    assert "13812345678" not in out and "13911112222" not in out
    assert out.count("[PHONE_1]") == 2 and "[PHONE_2]" in out  # 同值同占位符
    assert d.hits == {"phone": 2, "id": 0, "name": 0, "total": 2}
    assert d.restore(out) == "联系电话13812345678，备用13812345678，另一13911112222"


def test_phone_boundaries():
    d = Desensitizer()
    # 12 位/10 位/非 1[3-9] 开头不拦
    assert d.clean("123456789012") == "123456789012"
    assert d.clean("1234567890") == "1234567890"
    assert d.clean("12123456789") == "12123456789"  # 12 开头非 1[3-9]


def test_id_checksum_and_replace():
    assert id_checksum_ok(VALID_ID)
    assert not id_checksum_ok(INVALID_ID)
    d = Desensitizer()
    out = d.clean(f"身份证{VALID_ID}登记")
    assert VALID_ID not in out and "[ID_1]" in out
    assert d.hits["id"] == 1
    # 校验不过的 18 位不拦（订单号等防误杀）
    d2 = Desensitizer()
    assert INVALID_ID in d2.clean(f"订单{INVALID_ID}")
    assert d2.hits["id"] == 0


def test_name_title_patterns():
    d = Desensitizer()
    out = d.clean("请通知王先生和李女士复诊，另告知欧阳女士与老先生时间")
    assert "王先生" not in out and "李女士" not in out
    assert "[NAME_1]" in out and "[NAME_2]" in out
    # 复姓"欧阳女士"与词组"老先生"不拦（只拦单姓+称谓）
    assert "欧阳女士" in out and "老先生" in out
    assert d.hits["name"] == 2
    # 同姓同称谓跨次同占位符
    d3 = Desensitizer()
    out3 = d3.clean("张先生来电。张先生又来电。")
    assert out3 == "[NAME_1]来电。[NAME_1]又来电。"


def test_all_three_modes_combined():
    d = Desensitizer()
    text = f"患者{VALID_ID}，电话13812345678，联系王先生医生"
    out = d.clean(text)
    assert "[ID_1]" in out and "[PHONE_1]" in out and "[NAME_1]" in out
    assert d.hits == {"phone": 1, "id": 1, "name": 1, "total": 3}
    assert d.restore(out) == text


# ================================================================ 协议转换（纯函数）

def test_openai_to_anthropic_body_structure():
    body = openai_to_anthropic_body(
        "mimo-v2.6-flash",
        [{"role": "system", "content": "你是长寿医学助手"},
         {"role": "user", "content": "你好"},
         {"role": "assistant", "content": "您好"},
         {"role": "user", "content": "继续"}],
        {"temperature": 0.2, "max_tokens": 100, "stop": ["\n\n"]},
    )
    assert body["model"] == "mimo-v2.6-flash"
    assert body["system"] == "你是长寿医学助手"          # system 提升到顶层
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["max_tokens"] == 100
    assert body["temperature"] == 0.2
    assert body["stop_sequences"] == ["\n\n"]


def test_openai_to_anthropic_default_max_tokens():
    body = openai_to_anthropic_body("m", [{"role": "user", "content": "hi"}], {})
    assert body["max_tokens"] == 4096                    # Anthropic 必填，缺省补
    assert "system" not in body


def test_openai_to_anthropic_rejects_tool_role():
    with pytest.raises(ValueError, match="不支持的消息角色"):
        openai_to_anthropic_body("m", [{"role": "tool", "content": "x"}], {})


def test_anthropic_to_openai_response_shape():
    shaped = anthropic_to_openai_response({
        "id": "msg_9", "model": "mimo-v2.6-flash",
        "content": [{"type": "text", "text": "你好"}, {"type": "text", "text": "世界"},
                    {"type": "thinking", "thinking": "内部思考不外泄"}],
        "stop_reason": "max_tokens",
        "usage": {"input_tokens": 3, "output_tokens": 7},
    })
    assert shaped["object"] == "chat.completion"
    assert shaped["choices"][0]["message"] == {"role": "assistant", "content": "你好世界"}
    assert shaped["choices"][0]["finish_reason"] == "length"
    assert shaped["usage"] == {"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10}


# ================================================================ 端到端（mock 上游）

def test_auth_required(gw):
    payload = {"provider": "ark", "messages": [{"role": "user", "content": "hi"}]}
    r = gw.post("/v1/chat/completions", json=payload)  # 无 Authorization
    assert r.status_code == 401
    r = gw.post("/v1/chat/completions", json=payload,
                headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_ark_passthrough_desens_audit(gw):
    """ark 分支：OpenAI 直通；脱敏出域；响应还原；审计行只存哈希。"""
    captured = mock_upstream(ark_ok_response)
    prompt = "客户手机号13812345678，问下饮食建议"
    r = gw.post("/v1/chat/completions",
                headers=AUTH,
                json={"provider": "ark", "model": "deepseek-v4.1-flash",
                      "actor": "pytest-ark", "messages": [{"role": "user", "content": prompt}]})
    assert r.status_code == 200
    body = r.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "收到，正在整理方案"

    # 出域内容已脱敏（上游收到的是占位符，不是手机号原文）
    assert captured["url"].endswith("/api/plan/v3/chat/completions")
    assert "13812345678" not in json.dumps(captured["body"], ensure_ascii=False)
    assert "[PHONE_1]" in json.dumps(captured["body"], ensure_ascii=False)
    assert captured["headers"]["authorization"] == "Bearer test-ark-upstream-key"

    # 审计行：哈希而非原文；token/成本/脱敏命中齐全
    request_id = r.headers["x-request-id"]
    row = db_fetch_call(request_id)
    assert row is not None
    assert row["status"] == "ok"
    assert row["provider"] == "ark" and row["model"] == "deepseek-v4.1-flash"
    desens_prompt = "客户手机号[PHONE_1]，问下饮食建议"
    assert row["prompt_sha256"] == hashlib.sha256(desens_prompt.encode()).hexdigest()
    assert row["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest()  # 绝不存原文哈希等价物混淆
    assert row["response_sha256"] == hashlib.sha256("收到，正在整理方案".encode()).hexdigest()
    assert row["prompt_tokens"] == 10 and row["completion_tokens"] == 5
    assert float(row["cost_estimate"]) == pytest.approx(10 / 1e6 * 4.0 + 5 / 1e6 * 16.0)
    assert row["duration_ms"] >= 0
    assert row["actor"] == "pytest-ark"
    assert row["desens_hits"] == {"phone": 1, "id": 0, "name": 0, "total": 1}


def test_mimo_protocol_conversion_e2e(gw):
    """mimo 分支：OpenAI 请求→Anthropic 上游；Anthropic 响应→OpenAI 回包；脱敏还原。"""
    captured = mock_upstream(mimo_ok_response)
    r = gw.post("/v1/chat/completions",
                headers=AUTH,
                json={"provider": "mimo", "actor": "pytest-mimo",
                      "messages": [
                          {"role": "system", "content": "你是长寿医学助手"},
                          {"role": "user", "content": "王先生的回访电话是13812345678"},
                      ],
                      "temperature": 0.3})
    assert r.status_code == 200

    # 上游收到的是 Anthropic 结构
    assert captured["url"].endswith("/anthropic/v1/messages")
    assert captured["headers"]["x-api-key"] == "test-mimo-upstream-key"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    sent = captured["body"]
    assert sent["model"] == "mimo-v2.6-flash"
    assert sent["system"] == "你是长寿医学助手"
    # 称谓模式：王先生 → [NAME_1]（脱敏在 Adapter 前，铁律）
    assert sent["messages"] == [{"role": "user", "content": "[NAME_1]的回访电话是[PHONE_1]"}]
    assert sent["max_tokens"] == 4096                    # 缺省补齐
    assert sent["temperature"] == 0.3
    assert "13812345678" not in json.dumps(sent, ensure_ascii=False)

    # 回包归一化为 OpenAI 形状 + 占位符还原为原文（上游回显的占位符被换回）
    body = r.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "已记录王先生的诉求：回访电话13812345678"
    assert body["usage"]["prompt_tokens"] == 8 and body["usage"]["completion_tokens"] == 4

    # 审计行
    row = db_fetch_call(r.headers["x-request-id"])
    assert row["status"] == "ok" and row["provider"] == "mimo"
    assert row["prompt_tokens"] == 8 and row["completion_tokens"] == 4
    assert float(row["cost_estimate"]) == pytest.approx(8 / 1e6 * 4.0 + 4 / 1e6 * 16.0)
    assert row["desens_hits"]["phone"] == 1


def test_rate_limit_429(gw, monkeypatch):
    monkeypatch.setenv("ARK_GATEWAY_RATE_LIMIT_PER_MIN", "2")
    mock_upstream(ark_ok_response)
    payload = {"provider": "ark", "messages": [{"role": "user", "content": "hi"}]}
    assert gw.post("/v1/chat/completions", headers=AUTH, json=payload).status_code == 200
    assert gw.post("/v1/chat/completions", headers=AUTH, json=payload).status_code == 200
    r3 = gw.post("/v1/chat/completions", headers=AUTH, json=payload)
    assert r3.status_code == 429
    assert r3.json()["error"]["code"] == "rate_limit_exceeded"


def test_desens_off_passthrough(gw, monkeypatch):
    monkeypatch.setenv("ARK_GATEWAY_DESENS", "off")
    captured = mock_upstream(ark_ok_response)
    r = gw.post("/v1/chat/completions", headers=AUTH,
                json={"provider": "ark", "actor": "pytest-desensoff",
                      "messages": [{"role": "user", "content": "电话13812345678"}]})
    assert r.status_code == 200
    assert "13812345678" in json.dumps(captured["body"], ensure_ascii=False)  # 未脱敏直通
    row = db_fetch_call(r.headers["x-request-id"])
    assert row["desens_hits"] == {"phone": 0, "id": 0, "name": 0, "total": 0}


def test_reject_stream_and_unknown_provider(gw):
    r = gw.post("/v1/chat/completions", headers=AUTH,
                json={"provider": "ark", "stream": True,
                      "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "stream_not_supported"
    r = gw.post("/v1/chat/completions", headers=AUTH,
                json={"provider": "foo", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_provider"


def test_upstream_error_audited(gw):
    def handler(_req, _cap):
        return httpx.Response(500, json={"error": {"message": "boom"}})
    mock_upstream(handler)
    r = gw.post("/v1/chat/completions", headers=AUTH,
                json={"provider": "ark", "actor": "pytest-err",
                      "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 500
    row = db_fetch_call(r.headers["x-request-id"])
    assert row["status"] == "error" and row["prompt_tokens"] == 0


def test_metrics_requires_auth_and_aggregates(gw):
    mock_upstream(ark_ok_response)
    assert gw.get("/admin/metrics").status_code == 401
    r1 = gw.post("/v1/chat/completions", headers=AUTH,
                 json={"provider": "ark", "actor": "pytest-metrics",
                       "messages": [{"role": "user", "content": "hi"}]})
    assert r1.status_code == 200
    m = gw.get("/admin/metrics", headers=AUTH).json()
    assert m["calls"] >= 1
    assert m["cost_estimate"] > 0
    assert m["prompt_tokens"] >= 10 and m["completion_tokens"] >= 5
    assert "ark" in m["by_provider"]
    assert m["by_provider"]["ark"]["calls"] >= 1
    assert m["desens_hits_total"] >= 0


def test_healthz_no_auth(gw):
    r = gw.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] is True
