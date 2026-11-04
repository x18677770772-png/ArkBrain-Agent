#!/usr/bin/env python3
"""evidence_documents 证据层测试（Phase 1 数据层第一张表）。

覆盖：
  · 迁移幂等（DDL 层 + runner 层）与对象存在性
  · 三类样例插入 / doc_key 反查 / 来源三元组唯一
  · 中文 CJK bigram 检索命中（title-only 行）
  · 撤稿状态流转 + 撤稿留痕 + 可引用候选排除
  · F1 回归：文献版本并存（v1 superseded → v2 active）、重复当前版本被拒、历史行按 id 可定位
  · F2 回归：撤稿传播（PMID / DOI / 别名）与未受影响对照
  · F3 回归：分级规则名必须带版本 + 分级四元组冻结

Run:
    /usr/bin/python3 ark-api/test_evidence.py          # 独立执行
    cd ark-api && /usr/bin/python3 -m pytest test_evidence.py -q

【测试隔离】每次 run 独占一个 schema（pytest_ev_<uuid4>），迁移与全部查询都在该 schema 内进行，
  结束即整体 DROP —— 与 public 及其它 run 完全隔离，既不误删真实语料，也不互相踩踏。
  隔离靠 connection 的 search_path 实现（create_pool(server_settings=...)）。

【负向断言】负向用例精确断言 asyncpg.UniqueViolationError / CheckViolationError
  及其 constraint_name —— 避免「抛了任意异常就算约束生效」的假绿。
"""
import asyncio
import hashlib
import os
import re
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 与 ark-gateway/test_gateway.py 同惯例：os.environ 优先，缺失时给开发库默认值，
# 保证测试可复现（ark-api/.env 不入库，CI/他机 clone 上不存在）。
os.environ.setdefault("DATABASE_URL", "postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain")

from db import create_pool  # noqa: E402
from migrate import run_migrations  # noqa: E402
from evidence_query import eligible_evidence, retract_literature  # noqa: E402

MIGRATIONS_DIR = HERE.parent / "migrations"
MIGRATION_SQL = MIGRATIONS_DIR / "0002_evidence_documents.sql"
MIGRATION_FIX_SQL = MIGRATIONS_DIR / "0003_evidence_version_fix.sql"

# 测试行前缀：行内清理的唯一依据（schema 级隔离之外的第二道保险）
TEST_PREFIX = "pytest-"

# 独占 schema 名：只允许安全字符，防 SQL 注入面
_SCHEMA_RE = re.compile(r"^pytest_ev_[0-9a-f]{12}$")


def _schema_name() -> str:
    return f"pytest_ev_{uuid.uuid4().hex[:12]}"


def _sha(seed: str) -> str:
    """测试用 checksum：sha256 十六进制（与设计文档 §4.2 的 checksum 语义一致）。"""
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 样例行
# grade_basis 必须带规则版本（<rule_name>@v<n>）——F3 分级可回放契约的硬约束。
SAMPLE_GENE = {
    "doc_type": "gene",
    "source_system": "opengenes",
    "source_id": f"{TEST_PREFIX}gene-tert",
    "doc_key": "TERT",
    "title": "TERT 与端粒维持",
    "evidence_grade": "moderate",
    "grade_basis": "opengenes.confidence_level@v1",
    "payload": {"symbol": "TERT", "confidence_level": "moderate"},
    "content_text": "TERT telomerase reverse transcriptase longevity telomere maintenance",
    "cited_by": [],
}
SAMPLE_DRUG = {
    "doc_type": "drug_evidence",
    "source_system": "drugage",
    "source_id": f"{TEST_PREFIX}drug-rapamycin",
    "doc_key": "Rapamycin|Mus musculus",
    "title": "Rapamycin prolongs lifespan in mice",
    "evidence_grade": "low",
    "grade_basis": "drugage.species_strain_sig@v1",
    "payload": {"compound": "Rapamycin", "species": "Mus musculus"},
    "content_text": "Rapamycin lifespan extension mice evidence",
    "cited_by": ["doi:10.9999/pytest.lit.001"],
}
SAMPLE_LITERATURE = {
    "doc_type": "literature",
    "source_system": "europe_pmc",
    "source_id": f"{TEST_PREFIX}lit-001",
    "doc_key": "99999999",
    "doi_pmid": "99999999",
    "title": "Epigenetic clock and aging",
    "evidence_grade": "high",
    "grade_basis": "europe_pmc.pub_type@v1",
    "payload": {"pmid": "99999999"},
    "content_text": "DNA methylation age prediction epigenetic clock",
    "cited_by": [],
}
# 中文检索验证行：content_text 故意留空 —— 命中与否只取决于 title 是否入索引
SAMPLE_CJK = {
    "doc_type": "clock",
    "source_system": "europe_pmc",
    "source_id": f"{TEST_PREFIX}clock-horvath",
    "doc_key": "HorvathClock2013",
    "title": "表观遗传时钟与衰老",
    "evidence_grade": "high",
    "grade_basis": "europe_pmc.clock_method@v1",
    "payload": {"clock_type": "DNA methylation age"},
    "content_text": "",
    "cited_by": [],
}


# ---------------------------------------------------------------- 独占 schema 环境
class EvidenceEnv:
    """独占 schema 的测试环境：schema 名 + 建在该 schema 上的连接池。

    连接池必须与查询在**同一个事件循环**内使用（asyncpg 绑定 loop），
    故每次操作都自建自销一个池（见 _run），而不是跨用例复用长驻池。
    """

    def __init__(self, schema: str):
        self.schema = schema
        self._settings = {"search_path": schema}

    async def _with_conn(self, fn):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await fn(conn)
        finally:
            await pool.close()

    def fetch(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetch(sql, *args)))

    def fetchrow(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchrow(sql, *args)))

    def fetchval(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchval(sql, *args)))

    def execute(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.execute(sql, *args)))

    async def _eligible(self, doc_key, tenant_id=1):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await eligible_evidence(doc_key, tenant_id, conn=conn)
        finally:
            await pool.close()

    async def _retract(self, ref, **kw):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await retract_literature(ref, conn=conn, **kw)
        finally:
            await pool.close()

    def eligible(self, doc_key, tenant_id=1):
        """同步包装：可引用候选（业务侧唯一入口）。"""
        return asyncio.run(self._eligible(doc_key, tenant_id))

    def retract(self, ref, **kw):
        """同步包装：撤稿写入（只作用于文献版本行）。"""
        return asyncio.run(self._retract(ref, **kw))


async def _create_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        await pool.close()


async def _drop_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        await pool.close()


async def _bootstrap(env: EvidenceEnv) -> None:
    """在独占 schema 内跑全部迁移（0001 建 tenants → 0002 建表 → 0003 修 F1/F2/F3）。"""
    pool = await create_pool(server_settings=env._settings)
    try:
        await run_migrations(pool)
    finally:
        await pool.close()


def _setup_env() -> EvidenceEnv:
    schema = _schema_name()
    assert _SCHEMA_RE.match(schema), f"schema 名不安全：{schema}"
    asyncio.run(_create_schema(schema))
    env = EvidenceEnv(schema)
    asyncio.run(_bootstrap(env))
    return env


def _teardown_env(env: EvidenceEnv) -> None:
    asyncio.run(_drop_schema(env.schema))


# ---------------------------------------------------------------- 行操作
def _insert_row(env: EvidenceEnv, row: dict, **overrides) -> None:
    """插入一条证据行（字段名与表列一一对应）。

    overrides 可覆盖任意列（source_version / status / alt_ids / doi_pmid ...），
    未给出的列走表默认值（status 默认 'active'）。
    """
    fields = {**row, **overrides}
    env.execute(
        """INSERT INTO evidence_documents
             (doc_type, source_system, source_id, source_version, doc_key, title, authors,
              doi_pmid, alt_ids, evidence_grade, grade_basis, status,
              retracted_at, retraction_source, payload, cited_by,
              content_text, checksum)
           VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9,$10,$11,$12,$13,$14,$15::jsonb,$16,$17,$18)""",
        fields["doc_type"], fields["source_system"], fields["source_id"],
        fields.get("source_version", ""), fields["doc_key"], fields["title"], "[]",
        fields.get("doi_pmid"), fields.get("alt_ids", []),
        fields["evidence_grade"], fields["grade_basis"],
        fields.get("status", "active"),
        fields.get("retracted_at"), fields.get("retraction_source"),
        fields["payload"], fields["cited_by"], fields["content_text"],
        fields.get("checksum") or _sha(fields["source_id"] + fields.get("source_version", "")),
    )


def _cleanup(env: EvidenceEnv) -> None:
    """行内清理：只删测试前缀行（隔离 schema 内的第二道保险）。"""
    env.execute("DELETE FROM evidence_documents WHERE source_id LIKE $1", TEST_PREFIX + "%")


# ================================================================ 用例

def test_migration_idempotent(env: EvidenceEnv) -> None:
    """迁移幂等：DDL 层连跑不报错、runner 层第二次无新增、对象齐全。"""
    # (1) DDL 层幂等：证据层两支迁移（0002 + 0003）作为一个整体连跑两次。
    #     必须**按序整体重跑**——单独重跑 0002 会把它自己的旧全行唯一索引
    #     (evidence_documents_doi_pmid_uidx) 重新造出来（0002 用 IF NOT EXISTS），
    #     而该索引正是 F1 的病根；只有 0003 跟在后面才会把它 DROP 掉。
    #     故此处断言重跑后旧索引不存在、新索引存在（见下）。
    ddl = MIGRATION_SQL.read_text(encoding="utf-8") + "\n" + \
        MIGRATION_FIX_SQL.read_text(encoding="utf-8")
    env.execute(ddl)
    env.execute(ddl)

    # (2) migrate.py 层幂等：schema_migrations 记账，已应用则跳过。
    async def _migrate_twice():
        pool = await create_pool(server_settings=env._settings)
        try:
            first = await run_migrations(pool)
            second = await run_migrations(pool)
            return first, second
        finally:
            await pool.close()

    _first, second = asyncio.run(_migrate_twice())
    assert second == [], f"第二次 run_migrations 应无新增（实际 {second}）"

    # (3) 记账落库（本 schema 内）
    for version in ("0001_init.sql", "0002_evidence_documents.sql",
                    "0003_evidence_version_fix.sql"):
        row = env.fetchrow("SELECT version FROM schema_migrations WHERE version = $1", version)
        assert row is not None, f"schema_migrations 未记录 {version}"

    # (4) 表与关键对象存在（限定本 schema：迁移只往当前 search_path 建表）
    tbl = env.fetchrow("""SELECT count(*) AS n FROM information_schema.tables
                           WHERE table_schema = $1
                             AND table_name = 'evidence_documents'
                             AND table_type = 'BASE TABLE'""", env.schema)
    assert tbl["n"] == 1, "evidence_documents 表不存在"

    # (5) 列齐全（含 id / doc_type / payload / content_tsv / embedding 占位
    #     + F1/F2/F3 新增列）
    cols = {r["column_name"] for r in env.fetch(
        """SELECT column_name FROM information_schema.columns
            WHERE table_schema = $1 AND table_name = 'evidence_documents'""", env.schema)}
    for name in ("id", "tenant_id", "doc_type", "source_system", "source_id",
                 "source_version", "doc_key", "title", "authors", "doi_pmid",
                 "evidence_grade", "grade_basis", "status", "retracted_at",
                 "retraction_source", "payload", "cited_by", "content_text",
                 "content_tsv", "embedding", "embedding_model", "checksum",
                 "ingested_at", "updated_at",
                 # F1/F2/F3 新增
                 "alt_ids", "retraction_notice_id", "doi_pmid_norm",
                 "cited_by_norm", "identifiers_norm", "version_group"):
        assert name in cols, f"列缺失：{name}"

    fns = {r["proname"] for r in env.fetch(
        """SELECT p.proname FROM pg_proc p
             JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = $1
              AND p.proname IN ('evidence_cjk_bigrams','evidence_search_query',
                                'evidence_cite_norm','evidence_cite_norm_array',
                                'evidence_identifiers_norm','evidence_eligible_candidates',
                                'evidence_documents_freeze_grading')""", env.schema)}
    assert fns == {"evidence_cjk_bigrams", "evidence_search_query", "evidence_cite_norm",
                   "evidence_cite_norm_array", "evidence_identifiers_norm",
                   "evidence_eligible_candidates", "evidence_documents_freeze_grading"}, \
        f"函数缺失：{fns}"

    idx = {r["indexname"] for r in env.fetch(
        """SELECT indexname FROM pg_indexes
            WHERE schemaname = $1 AND tablename = 'evidence_documents'""", env.schema)}
    for name in ("evidence_documents_type_grade_idx",
                 "evidence_documents_doi_pmid_active_uidx",
                 "evidence_documents_doi_pmid_norm_idx",
                 "evidence_documents_content_tsv_idx",
                 "evidence_documents_source_uniq",
                 "evidence_documents_doc_key_idx",
                 "evidence_documents_status_idx",
                 "evidence_documents_cited_by_gin",
                 "evidence_documents_cited_by_norm_gin",
                 "evidence_documents_identifiers_norm_gin",
                 "evidence_documents_version_group_idx"):
        assert name in idx, f"索引缺失：{name}"

    # F1 关键断言：0002 的全行唯一索引必须已被 0003 换掉（否则版本并存又会被它挡住）
    assert "evidence_documents_doi_pmid_uidx" not in idx, \
        "旧的 doi_pmid 全行唯一索引仍在（重跑 0002 会复活它）——F1 未真正修复"


def test_insert_three_types(env: EvidenceEnv) -> None:
    """插入 gene / drug_evidence / literature 各一条，回读字段一致且可按 doc_key 反查。"""
    _cleanup(env)
    try:
        for row in (SAMPLE_GENE, SAMPLE_DRUG, SAMPLE_LITERATURE):
            _insert_row(env, row)

        got = env.fetch("""SELECT doc_type, source_system, source_id, doc_key, title,
                                  evidence_grade, grade_basis, cited_by, checksum
                             FROM evidence_documents
                            WHERE source_id LIKE $1
                            ORDER BY doc_type""", TEST_PREFIX + "%")
        assert len(got) == 3, f"应回读 3 行（实际 {len(got)}）"

        by_type = {r["doc_type"]: r for r in got}
        assert set(by_type) == {"gene", "drug_evidence", "literature"}, f"类型不齐：{set(by_type)}"

        g = by_type["gene"]
        assert g["doc_key"] == "TERT" and g["evidence_grade"] == "moderate"
        assert g["grade_basis"] == "opengenes.confidence_level@v1"
        assert re.fullmatch(r"[0-9a-f]{64}", g["checksum"]), f"checksum 非 sha256：{g['checksum']}"

        d = by_type["drug_evidence"]
        assert d["doc_key"] == "Rapamycin|Mus musculus"
        assert list(d["cited_by"]) == ["doi:10.9999/pytest.lit.001"], f"cited_by 不对：{d['cited_by']}"

        lit = by_type["literature"]
        assert lit["source_system"] == "europe_pmc" and lit["doc_key"] == "99999999"

        # 反查锚点：AI 回答里的引用 → 证据行候选集（doc_key 非唯一，故按 doc_type + doc_key 查）
        hit = env.fetch("""SELECT id FROM evidence_documents
                            WHERE doc_type = 'gene' AND doc_key = 'TERT'""")
        assert len(hit) == 1, f"按 (doc_type, doc_key) 反查应命中 1 行（实际 {len(hit)}）"

        # 来源三元组唯一：同 source_system+source_id+source_version 不得重复
        # —— 精确断言异常类型与约束名（任意异常不算约束生效）
        import asyncpg
        try:
            _insert_row(env, SAMPLE_GENE)
            raise AssertionError("来源三元组唯一索引未生效（同三元组重复插入应报错）")
        except asyncpg.UniqueViolationError as exc:
            assert exc.constraint_name == "evidence_documents_source_uniq", \
                f"唯一约束名不符：{exc.constraint_name}"
    finally:
        _cleanup(env)


def test_cjk_search_hits_title(env: EvidenceEnv) -> None:
    """核心验证：title='表观遗传时钟与衰老' 必须能被 evidence_search_query('遗传') 命中。"""
    _cleanup(env)
    try:
        _insert_row(env, SAMPLE_CJK)

        # 检索侧与索引侧同构（evidence_search_query = 同一 bigram 函数 + simple 配置）
        # 断言限定在测试行的 doc_key 上，不做全库计数（真实语料入库后全库计数必失效）
        hits = env.fetch(
            """SELECT id, title FROM evidence_documents
                WHERE doc_key = $1 AND content_tsv @@ evidence_search_query($2)""",
            SAMPLE_CJK["doc_key"], "遗传")
        assert len(hits) == 1, f"中文 bigram 检索应命中 1 行（实际 {len(hits)}）"
        assert hits[0]["title"] == "表观遗传时钟与衰老"

        # 反向对照：切到拉丁词不应命中中文行
        miss = env.fetch(
            """SELECT id FROM evidence_documents
                WHERE doc_key = $1 AND content_tsv @@ evidence_search_query($2)""",
            SAMPLE_CJK["doc_key"], "CRISPR")
        assert len(miss) == 0, f"无关查询不应命中（实际 {len(miss)}）"

        # 分词函数本身的形态：重叠 bigram
        bigrams = env.fetchrow("SELECT evidence_cjk_bigrams($1) AS b", "表观遗传时钟与衰老")
        for gram in ("表观", "观遗", "遗传", "传时", "时钟", "钟与", "与衰", "衰老"):
            assert gram in bigrams["b"], f"bigram 缺 {gram}：{bigrams['b']}"
    finally:
        _cleanup(env)


def test_retraction_flow(env: EvidenceEnv) -> None:
    """撤稿状态流转：active → retracted，写入撤稿留痕字段，并从可引用候选中消失。"""
    import asyncpg
    _cleanup(env)
    try:
        _insert_row(env, SAMPLE_LITERATURE)

        before = env.fetchrow("""SELECT status, retracted_at, retraction_source
                                   FROM evidence_documents WHERE source_id = $1""",
                              SAMPLE_LITERATURE["source_id"])
        assert before["status"] == "active" and before["retracted_at"] is None

        env.execute(
            """UPDATE evidence_documents
                  SET status = 'retracted',
                      retracted_at = now(),
                      retraction_source = 'europe_pmc',
                      updated_at = now()
                WHERE source_id = $1""",
            SAMPLE_LITERATURE["source_id"])

        after = env.fetchrow("""SELECT status, retracted_at, retraction_source
                                  FROM evidence_documents WHERE source_id = $1""",
                             SAMPLE_LITERATURE["source_id"])
        assert after["status"] == "retracted", f"status 未流转（实际 {after['status']}）"
        assert after["retracted_at"] is not None, "retracted_at 留痕未写入"
        assert after["retraction_source"] == "europe_pmc", "retraction_source 未写入"

        # 撤稿后不再进入可引用候选集（统一入口）
        assert env.eligible(SAMPLE_LITERATURE["doc_key"]) == [], "撤稿行仍在候选集中"

        # 状态枚举受 CHECK 约束保护 —— 精确断言异常类型与约束名
        try:
            env.execute("UPDATE evidence_documents SET status = 'bogus' WHERE source_id = $1",
                        SAMPLE_LITERATURE["source_id"])
            raise AssertionError("status CHECK 约束未生效（应拒绝 'bogus'）")
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name == "evidence_documents_status_check", \
                f"CHECK 约束名不符：{exc.constraint_name}"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- F1 回归
def test_f1_version_chain_allows_supersede_then_new_active(env: EvidenceEnv) -> None:
    """F1 回归：同一文献实体 v1(superseded) 与 v2(active) 必须能并存。

    这是 Codex 实测复现的病根场景：0002 的 doi_pmid 全行唯一索引让 v2 永远插不进。
    走真实状态流转：v1 先以 active 落库 → 置 superseded → 再插 v2(active)。
    """
    _cleanup(env)
    try:
        base = dict(SAMPLE_LITERATURE)
        base["source_id"] = f"{TEST_PREFIX}lit-version"
        base["doi_pmid"] = "999999991"
        base["doc_key"] = "999999991"

        # v1 落库（active）
        _insert_row(env, base, source_version="v1", status="active")

        # v1 转 superseded（历史版本退出「当前版本」席位）
        env.execute("""UPDATE evidence_documents SET status = 'superseded', updated_at = now()
                        WHERE source_id = $1 AND source_version = 'v1'""",
                    base["source_id"])

        # v2 落库（active）—— 旧版会在这里被 doi_pmid 全行唯一索引拒掉
        _insert_row(env, base, source_version="v2", status="active")

        rows = env.fetch("""SELECT source_version, status FROM evidence_documents
                             WHERE source_id = $1 ORDER BY source_version""",
                         base["source_id"])
        assert len(rows) == 2, f"v1/v2 应并存（实际 {len(rows)} 行）"
        assert rows[0]["status"] == "superseded" and rows[0]["source_version"] == "v1"
        assert rows[1]["status"] == "active" and rows[1]["source_version"] == "v2"
    finally:
        _cleanup(env)


def test_f1_duplicate_active_version_rejected(env: EvidenceEnv) -> None:
    """F1 回归：同一文献实体同时只能有一条 active（当前）版本 —— 重复须被拒且约束名精确。"""
    import asyncpg
    _cleanup(env)
    try:
        base = dict(SAMPLE_LITERATURE)
        base["source_id"] = f"{TEST_PREFIX}lit-dup"
        base["doi_pmid"] = "999999992"
        base["doc_key"] = "999999992"

        _insert_row(env, base, source_version="v1", status="active")
        try:
            _insert_row(env, base, source_version="v2", status="active")
            raise AssertionError("同一文献实体的第二条 active 版本应被拒")
        except asyncpg.UniqueViolationError as exc:
            assert exc.constraint_name == "evidence_documents_doi_pmid_active_uidx", \
                f"唯一约束名不符：{exc.constraint_name}"
    finally:
        _cleanup(env)


def test_f1_history_row_locatable_by_id(env: EvidenceEnv) -> None:
    """F1 回归：历史（superseded）版本仍可按 id 定位，不被去重边界误伤。"""
    _cleanup(env)
    try:
        base = dict(SAMPLE_LITERATURE)
        base["source_id"] = f"{TEST_PREFIX}lit-hist"
        base["doi_pmid"] = "999999993"
        base["doc_key"] = "999999993"

        _insert_row(env, base, source_version="v1", status="superseded")
        hist_id = env.fetchval("SELECT id FROM evidence_documents WHERE source_id = $1",
                               base["source_id"])

        found = env.fetchrow("""SELECT id, status, source_version FROM evidence_documents
                                 WHERE id = $1""", hist_id)
        assert found is not None, "历史版本行无法按 id 定位"
        assert found["status"] == "superseded"
        assert found["source_version"] == "v1"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- F2 回归
def _retracted_literature(env: EvidenceEnv, source_id: str, doi: str, **kw) -> None:
    base = dict(SAMPLE_LITERATURE)
    base["source_id"] = source_id
    base["doi_pmid"] = doi
    base["doc_key"] = doi
    base.update(kw)
    env.execute(
        """INSERT INTO evidence_documents
             (doc_type, source_system, source_id, doc_key, doi_pmid, alt_ids,
              evidence_grade, grade_basis, status, retracted_at, retraction_source, checksum)
           VALUES ('literature','europe_pmc',$1,$2,$3,$4,'high','europe_pmc.pub_type@v1',
                   'retracted', now(), 'manual', $5)""",
        base["source_id"], base["doc_key"], base["doi_pmid"], base.get("alt_ids", []),
        _sha(base["source_id"]))


def test_f2_retraction_propagates_pmid(env: EvidenceEnv) -> None:
    """F2 回归：被撤稿文献的 PMID 形态引用必须传播到派生证据行。"""
    _cleanup(env)
    try:
        _retracted_literature(env, f"{TEST_PREFIX}lit-pmid", "999999991")
        derived = dict(SAMPLE_DRUG)
        derived["source_id"] = f"{TEST_PREFIX}derived-pmid"
        derived["doc_key"] = "derived-pmid-key"
        derived["cited_by"] = ["pmid:999999991"]
        _insert_row(env, derived)

        # 派生行本身**不**被伪写成撤稿（Codex F2b）
        row = env.fetchrow("SELECT status FROM evidence_documents WHERE source_id = $1",
                           derived["source_id"])
        assert row["status"] == "active", "派生行被伪写成撤稿（F2b 未修复）"

        # 但它不再可引用（撤稿传播生效）
        assert env.eligible(derived["doc_key"]) == [], "撤稿传播未命中 PMID 形态引用"
    finally:
        _cleanup(env)


def test_f2_retraction_propagates_doi(env: EvidenceEnv) -> None:
    """F2 回归：被撤稿文献的 DOI 形态引用必须传播（Codex 实测漏排的就是这一路）。"""
    _cleanup(env)
    try:
        _retracted_literature(env, f"{TEST_PREFIX}lit-doi", "10.9999/review.fake")
        derived = dict(SAMPLE_DRUG)
        derived["source_id"] = f"{TEST_PREFIX}derived-doi"
        derived["doc_key"] = "derived-doi-key"
        derived["cited_by"] = ["doi:10.9999/review.fake"]
        _insert_row(env, derived)

        row = env.fetchrow("SELECT status FROM evidence_documents WHERE source_id = $1",
                           derived["source_id"])
        assert row["status"] == "active", "派生行被伪写成撤稿（F2b 未修复）"

        assert env.eligible(derived["doc_key"]) == [], "撤稿传播未命中 DOI 形态引用"
    finally:
        _cleanup(env)


def test_f2_retraction_propagates_alias(env: EvidenceEnv) -> None:
    """F2 回归：撤稿信号按文献的**别名标识符**（alt_ids）也能命中同一实体。"""
    _cleanup(env)
    try:
        _retracted_literature(env, f"{TEST_PREFIX}lit-alias", "999999994",
                              alt_ids=["doi:10.9999/alias.paper"])
        derived = dict(SAMPLE_DRUG)
        derived["source_id"] = f"{TEST_PREFIX}derived-alias"
        derived["doc_key"] = "derived-alias-key"
        derived["cited_by"] = ["doi:10.9999/alias.paper"]
        _insert_row(env, derived)

        assert env.eligible(derived["doc_key"]) == [], "撤稿传播未命中别名标识符"
    finally:
        _cleanup(env)


def test_f2_unaffected_row_still_eligible(env: EvidenceEnv) -> None:
    """F2 回归对照：未受影响的派生行必须仍在可引用候选中（防「一刀切全排除」）。"""
    _cleanup(env)
    try:
        _retracted_literature(env, f"{TEST_PREFIX}lit-other", "10.9999/other.paper")
        derived = dict(SAMPLE_DRUG)
        derived["source_id"] = f"{TEST_PREFIX}derived-ok"
        derived["doc_key"] = "derived-ok-key"
        derived["cited_by"] = ["doi:10.1111/unrelated.paper"]
        _insert_row(env, derived)

        rows = env.eligible(derived["doc_key"])
        assert len(rows) == 1, f"未受影响的行应仍可引用（实际 {len(rows)} 行）"
        assert rows[0]["source_id"] == derived["source_id"]
        assert rows[0]["version_resolution"] == "unique_current"
        assert rows[0]["doc_key_candidate_count"] == 1
    finally:
        _cleanup(env)


def test_f2_retract_write_only_touches_literature(env: EvidenceEnv) -> None:
    """F2b 回归：撤稿写入只作用于文献版本行，派生行状态不被改写。"""
    _cleanup(env)
    try:
        lit = dict(SAMPLE_LITERATURE)
        lit["source_id"] = f"{TEST_PREFIX}lit-retract"
        lit["doi_pmid"] = "999999995"
        lit["doc_key"] = "999999995"
        _insert_row(env, lit)

        derived = dict(SAMPLE_DRUG)
        derived["source_id"] = f"{TEST_PREFIX}derived-retract"
        derived["doc_key"] = "derived-retract-key"
        derived["cited_by"] = ["pmid:999999995"]
        _insert_row(env, derived)

        # 走业务侧入口做撤稿（ref 带前缀）
        hit = env.retract("pmid:999999995", retraction_source="europe_pmc")
        assert len(hit) == 1, f"撤稿应命中 1 行文献（实际 {len(hit)}）"
        assert hit[0]["doc_type"] == "literature"
        assert hit[0]["status"] == "retracted"

        # 派生行状态未被改写（仍是 active，只是检索期被排除）
        row = env.fetchrow("SELECT status, retracted_at FROM evidence_documents WHERE source_id = $1",
                           derived["source_id"])
        assert row["status"] == "active", "撤稿误改了派生证据行"
        assert row["retracted_at"] is None, "派生行被写入了撤稿留痕"

        # 文献行留痕完整
        lrow = env.fetchrow("""SELECT status, retracted_at, retraction_source
                                  FROM evidence_documents WHERE source_id = $1""",
                             lit["source_id"])
        assert lrow["status"] == "retracted"
        assert lrow["retracted_at"] is not None
        assert lrow["retraction_source"] == "europe_pmc"
    finally:
        _cleanup(env)


def test_f2_candidate_marks_ambiguity(env: EvidenceEnv) -> None:
    """F2/F3 回归：同一 doc_key 下多条独立证据必须**都**返回并标歧义，不得代评测侧任挑。"""
    _cleanup(env)
    try:
        for i in (1, 2):
            row = dict(SAMPLE_GENE)
            row["source_id"] = f"{TEST_PREFIX}gene-ambig-{i}"
            row["doc_key"] = "AMBIG"
            _insert_row(env, row)

        rows = env.eligible("AMBIG")
        assert len(rows) == 2, f"两条独立证据都应返回（实际 {len(rows)}）"
        assert all(r["doc_key_candidate_count"] == 2 for r in rows), "候选计数未反映歧义"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- F3 回归
def test_f3_grade_basis_requires_rule_version(env: EvidenceEnv) -> None:
    """F3 回归：分级规则名必须带版本（<rule_name>@v<n>），否则拒写。"""
    import asyncpg
    _cleanup(env)
    try:
        row = dict(SAMPLE_GENE)
        row["source_id"] = f"{TEST_PREFIX}gene-noversion"
        row["grade_basis"] = "opengenes.confidence_level"  # 缺 @v<n>
        try:
            _insert_row(env, row)
            raise AssertionError("grade_basis 缺规则版本应被拒")
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name == "evidence_documents_grade_basis_check", \
                f"CHECK 约束名不符：{exc.constraint_name}"
    finally:
        _cleanup(env)


def test_f3_grading_tuple_frozen(env: EvidenceEnv) -> None:
    """F3 回归：分级四元组（payload/等级/规则名/checksum）写入后不可变 → 分级可回放。"""
    _cleanup(env)
    try:
        row = dict(SAMPLE_GENE)
        row["source_id"] = f"{TEST_PREFIX}gene-freeze"
        _insert_row(env, row)

        import asyncpg
        try:
            env.execute("""UPDATE evidence_documents SET payload = '{"symbol":"X"}'::jsonb
                            WHERE source_id = $1""", row["source_id"])
            raise AssertionError("payload 应被冻结（改它等于改掉分级输入快照）")
        except asyncpg.exceptions.RaiseError as exc:
            assert "分级四元组" in str(exc), f"冻结触发器报错信息不符：{exc}"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- 用例清单
TESTS = [
    test_migration_idempotent,
    test_insert_three_types,
    test_cjk_search_hits_title,
    test_retraction_flow,
    test_f1_version_chain_allows_supersede_then_new_active,
    test_f1_duplicate_active_version_rejected,
    test_f1_history_row_locatable_by_id,
    test_f2_retraction_propagates_pmid,
    test_f2_retraction_propagates_doi,
    test_f2_retraction_propagates_alias,
    test_f2_unaffected_row_still_eligible,
    test_f2_retract_write_only_touches_literature,
    test_f2_candidate_marks_ambiguity,
    test_f3_grade_basis_requires_rule_version,
    test_f3_grading_tuple_frozen,
]


# ---------------------------------------------------------------- pytest 入口
# 模块级 fixture：整个模块共用一个独占 schema，模块结束即 DROP。
# （与旧版「共享 public schema + 前缀清理」相比：跨 run / 跨进程彻底隔离）
try:
    import pytest

    @pytest.fixture(scope="module")
    def env():
        e = _setup_env()
        try:
            yield e
        finally:
            _teardown_env(e)

except ImportError:  # pragma: no cover — 无 pytest 时仅脚本模式可用
    pytest = None


if __name__ == "__main__":
    env = _setup_env()
    failed = 0
    try:
        for t in TESTS:
            try:
                t(env)
                print(f"PASS: {t.__name__}")
            except Exception as exc:  # noqa: BLE001 — 独立执行器需打印全部失败项
                failed += 1
                print(f"FAIL: {t.__name__}: {exc}")
        print("\n全部通过" if failed == 0 else f"\n{failed} 项失败")
    finally:
        _teardown_env(env)
    sys.exit(1 if failed else 0)
