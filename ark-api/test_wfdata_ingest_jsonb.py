"""万方入库 JSONB 回归：独占 schema、虚构文献，不接触 public 语料。"""
import asyncio
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import create_pool, load_dsn
from migrate import run_migrations
import evidence_ingest as ing


async def _bootstrap(schema):
    pool = await create_pool(server_settings={"search_path": schema})
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'CREATE SCHEMA "{schema}"')
        await run_migrations(pool)
    finally:
        await pool.close()


async def _drop(schema):
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        await pool.close()


@pytest.fixture(scope="module")
def isolated_schema():
    schema = "pytest_wfjson_" + uuid.uuid4().hex
    try:
        asyncio.run(_bootstrap(schema))
        yield schema
    finally:
        asyncio.run(_drop(schema))


def _record():
    return {
        "doc_id": "fictional-jsonb-roundtrip",
        "title": "虚构衰老机制研究",
        "abstract": "仅用于隔离测试的虚构摘要，含引号\"和\\路径。",
        "journal": "虚构医学测试期刊",
        "authors": ["虚构作者甲", "虚构作者乙"],
        "year": 2026,
        "core_tags": ["PKU"],
        "periodical_class_code": "R3",
        "tier": "A",
        "_topics": ["anti_aging", "nad_mito"],
    }


async def _check_roundtrip(conn, version):
    row = ing.build_wanfang_zh_row(_record(), version)
    stats = await ing.upsert_rows(conn, [row])
    assert stats == {"inserted": 1, "updated": 0, "skipped_conflict": 0, "retired": 0}
    rec = await conn.fetchrow("""
        SELECT jsonb_typeof(payload) AS payload_type,
               jsonb_typeof(authors) AS authors_type,
               payload #>> '{_derived,topics,0}' AS topic,
               payload #>> '{_derived,topics,1}' AS second_topic,
               payload->>'abstract' AS abstract,
               payload, checksum
          FROM evidence_documents
         WHERE source_system=$1 AND source_id=$2 AND source_version=$3
    """, row["source_system"], row["source_id"], version)
    assert rec["payload_type"] == "object"
    assert rec["authors_type"] == "array"
    assert (rec["topic"], rec["second_topic"]) == ("anti_aging", "nad_mito")
    assert rec["abstract"] == _record()["abstract"]
    # 默认 codec 返回 JSON 文本；custom codec 返回 dict，均须可重放 checksum。
    payload = rec["payload"]
    if isinstance(payload, str):
        import json
        payload = json.loads(payload)
    assert ing.checksum_of(payload) == rec["checksum"] == row["checksum"]
    again = await ing.upsert_rows(conn, [row])
    assert again == {"inserted": 0, "updated": 1, "skipped_conflict": 0, "retired": 0}
    assert await conn.fetchval("""
        SELECT count(*) FROM evidence_documents WHERE source_system=$1
          AND source_id=$2 AND source_version=$3
    """, row["source_system"], row["source_id"], version) == 1


async def _run_custom(schema):
    pool = await create_pool(server_settings={"search_path": schema})
    try:
        async with pool.acquire() as conn:
            await _check_roundtrip(conn, "pytest-custom-v1")
    finally:
        await pool.close()


async def _run_default(schema):
    conn = await asyncpg.connect(load_dsn(), server_settings={"search_path": schema})
    try:
        await _check_roundtrip(conn, "pytest-default-v1")
    finally:
        await conn.close()


def test_wanfang_jsonb_custom_pool(isolated_schema):
    """真实 create_pool 路径不得将 payload/authors 双编码成 JSON 字符串。"""
    asyncio.run(_run_custom(isolated_schema))


def test_wanfang_jsonb_default_codec(isolated_schema):
    """兼容 asyncpg 默认 codec，避免修复 custom 路径后破坏默认连接。"""
    asyncio.run(_run_default(isolated_schema))
