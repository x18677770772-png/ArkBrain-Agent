import crypto from 'crypto'
import { getDB, getConfig, setConfig } from '../db.js'
import { config } from '../config.js'
import { detectAgents } from './detector.js'

const CONFIG_KEY_ASKED = 'agent_delegation_asked'
const CONFIG_KEY_ALLOWED = 'agent_delegation_allowed'

// 确保 known_agents 表存在（db.js initSchema 调用前的兜底，也可直接在 db.js 里加）
function ensureTable() {
  const db = getDB()
  db.exec(`
    CREATE TABLE IF NOT EXISTS known_agents (
      id                TEXT PRIMARY KEY,
      name              TEXT NOT NULL,
      description       TEXT NOT NULL DEFAULT '',
      available         INTEGER NOT NULL DEFAULT 0,
      version           TEXT,
      invoke_type       TEXT,
      invoke_cmd        TEXT,
      invoke_args       TEXT NOT NULL DEFAULT '[]',
      notes             TEXT NOT NULL DEFAULT '',
      docs_url          TEXT,
      docs_search_query TEXT,
      detected_at       TEXT NOT NULL,
      updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
    );
  `)
}

// 保存一批 Agent 探测结果到数据库
function saveAgents(agents) {
  const db = getDB()
  const stmt = db.prepare(`
    INSERT INTO known_agents (id, name, description, available, version, invoke_type, invoke_cmd, invoke_args, notes, docs_url, docs_search_query, detected_at, updated_at)
    VALUES (@id, @name, @description, @available, @version, @invoke_type, @invoke_cmd, @invoke_args, @notes, @docs_url, @docs_search_query, @detected_at, datetime('now'))
    ON CONFLICT(id) DO UPDATE SET
      name              = excluded.name,
      description       = excluded.description,
      available         = excluded.available,
      version           = excluded.version,
      invoke_type       = excluded.invoke_type,
      invoke_cmd        = excluded.invoke_cmd,
      invoke_args       = excluded.invoke_args,
      notes             = excluded.notes,
      docs_url          = excluded.docs_url,
      docs_search_query = excluded.docs_search_query,
      detected_at       = excluded.detected_at,
      updated_at        = datetime('now')
  `)
  const insertAll = db.transaction((list) => {
    for (const a of list) stmt.run({
      id:                a.id,
      name:              a.name,
      description:       a.description,
      available:         a.available ? 1 : 0,
      version:           a.version || null,
      invoke_type:       a.invokeType || null,
      invoke_cmd:        a.invokeCmd || null,
      invoke_args:       JSON.stringify(a.invokeArgs || []),
      notes:             a.notes || '',
      docs_url:          a.docsUrl || null,
      docs_search_query: a.docsSearchQuery || null,
      detected_at:       a.detectedAt || new Date().toISOString(),
    })
  })
  insertAll(agents)
}

// 读取所有可用 Agent
export function getAvailableAgents() {
  ensureTable()
  const db = getDB()
  return db.prepare(`
    SELECT * FROM known_agents WHERE available = 1 ORDER BY id ASC
  `).all().map(row => ({
    ...row,
    invokeArgs: JSON.parse(row.invoke_args || '[]'),
    available: !!row.available,
  }))
}

// 读取所有 Agent（含不可用）
export function getAllAgents() {
  ensureTable()
  const db = getDB()
  return db.prepare(`SELECT * FROM known_agents ORDER BY available DESC, id ASC`).all().map(row => ({
    ...row,
    invokeArgs: JSON.parse(row.invoke_args || '[]'),
    available: !!row.available,
  }))
}

// 按 id 获取单个 Agent
export function getAgentById(id) {
  ensureTable()
  const db = getDB()
  const row = db.prepare(`SELECT * FROM known_agents WHERE id = ?`).get(id)
  if (!row) return null
  return { ...row, invokeArgs: JSON.parse(row.invoke_args || '[]'), available: !!row.available }
}

// ── 委托权限管理 ─────────────────────────────────────────────────────────────

export function hasDelegationBeenAsked() {
  return getConfig(CONFIG_KEY_ASKED) === 'true'
}

export function isDelegationAllowed() {
  return getConfig(CONFIG_KEY_ALLOWED) === 'true'
}

export function markDelegationAsked() {
  setConfig(CONFIG_KEY_ASKED, 'true')
}

export function grantDelegation() {
  setConfig(CONFIG_KEY_ALLOWED, 'true')
}

export function revokeDelegation() {
  setConfig(CONFIG_KEY_ALLOWED, 'false')
}

// ── P2-4：逐次授权绑定（.ai/REVIEW-codex-20261017.md P2-4）────────────────────
// 全局 agent_delegation_allowed 只是前置闸门（一次性用户意愿），不能代替本次
// 委托的授权票据。可信 UI/runtime 在用户确认后调用 issueDelegationGrant 颁发
// 一次性票据，绑定 request_id + agent_id + 任务摘要哈希 + 数据范围 + 工具范围
// + endpoint + 过期时间；executor 在执行边界 consumeDelegationGrant 核验并消费
// ——缺失 / 过期 / 不匹配 / 越界 / 重放一律拒绝。模型文字（prompt 中伪造"用户
// 已同意"）与 grant_agent_delegation 工具参数都不能代替可信层签发。
// 返工轮二（2026-10-19，Codex Verify FAIL 两缺口）：
// · endpoint 签发必填、消费时任一侧为空即拒绝（不再"一方为空跳过比较"）；
// · toolScope 签发必填（可为空数组 = 禁全部工具），消费时校验本次委托请求的
//   工具全部在 toolScope 内，越界拒绝（tool_scope_mismatch）。
const delegationGrants = new Map()
const DEFAULT_GRANT_TTL_MS = 5 * 60_000
const MAX_GRANT_TTL_MS = 30 * 60_000

export function hashDelegationTask(taskSummary) {
  return crypto.createHash('sha256').update(String(taskSummary || '')).digest('hex')
}

// P2-4 endpoint 归一化公式（可信签发层与执行边界必须共用，保证两侧可比对）：
// · HTTP agent → endpoint URL（去尾斜杠）；invoke_cmd 为空 → ''（签发即被必填拦截）；
// · CLI agent  → "cli:<invoke_cmd>"（invoke_cmd 为空时为 "cli:"，保持两侧公式一致；
//   空 executable 由执行边界的 resolveTrustedCliExecutable 给出 MISSING_EXECUTABLE）。
export function delegationEndpointForAgent(agent = {}) {
  const type = String(agent?.invoke_type || '').trim().toLowerCase()
  const cmd = String(agent?.invoke_cmd || '').trim()
  if (type === 'http') return cmd.replace(/\/$/, '')
  if (type === 'cli') return `cli:${cmd}`
  return cmd ? `${type || 'agent'}:${cmd}` : ''
}

function pruneDelegationGrants(now = Date.now()) {
  for (const [token, grant] of delegationGrants) {
    if (grant.consumed || now > grant.expiresAt) delegationGrants.delete(token)
  }
}

// 可信 UI/runtime 专用：模型不可调用本函数（无对应工具入口）。
// 返工轮二：endpoint 与 toolScope 均为签发必填——endpoint 缺失直接抛错；
// toolScope 必填但可为空数组（空 = 禁全部工具），缺失（undefined）抛错。
export function issueDelegationGrant({
  requestId,
  agentId,
  taskSummary,
  dataScope = [],
  toolScope,
  endpoint = '',
  ttlMs = DEFAULT_GRANT_TTL_MS,
} = {}) {
  const rid = String(requestId || '').trim()
  const aid = String(agentId || '').trim()
  if (!rid) throw new Error('issueDelegationGrant requires requestId')
  if (!aid) throw new Error('issueDelegationGrant requires agentId')
  const normalizedEndpoint = String(endpoint || '').trim().replace(/\/$/, '')
  if (!normalizedEndpoint) {
    throw new Error('issueDelegationGrant requires a non-empty endpoint (bind the delegation target; empty endpoint is rejected fail-closed)')
  }
  if (!Array.isArray(toolScope)) {
    throw new Error('issueDelegationGrant requires toolScope (array; pass [] to deny all tools)')
  }
  const ttl = Math.min(Math.max(Number(ttlMs) || DEFAULT_GRANT_TTL_MS, 1_000), MAX_GRANT_TTL_MS)
  const token = crypto.randomBytes(16).toString('hex')
  const grant = {
    token,
    requestId: rid,
    agentId: aid,
    taskDigest: hashDelegationTask(taskSummary),
    dataScope: (Array.isArray(dataScope) ? dataScope : []).map(item => String(item)),
    toolScope: toolScope.map(item => String(item)),
    endpoint: normalizedEndpoint,
    issuedAt: Date.now(),
    expiresAt: Date.now() + ttl,
    consumed: false,
  }
  pruneDelegationGrants()
  delegationGrants.set(token, grant)
  return {
    token: grant.token,
    requestId: grant.requestId,
    agentId: grant.agentId,
    taskDigest: grant.taskDigest,
    dataScope: [...grant.dataScope],
    toolScope: [...grant.toolScope],
    endpoint: grant.endpoint,
    expiresAt: grant.expiresAt,
  }
}

// 执行边界消费：任一字段不匹配即拒绝（不部分放行），消费后不可重放。
// 返工轮二：endpoint 任一侧为空即拒绝（fail-closed，不再跳过比较）；tools =
// 本次委托请求使用的工具，必须全部落在票据 toolScope 内（空 toolScope = 全禁）。
export function consumeDelegationGrant({
  requestId,
  agentId,
  taskSummary,
  dataScope = [],
  tools = [],
  endpoint = '',
  grantToken,
} = {}) {
  const token = String(grantToken || '').trim()
  if (!token || !delegationGrants.has(token)) {
    // 顺带清理其它过期票据；本 token 未知 → missing
    pruneDelegationGrants()
    return { ok: false, reason: 'missing_or_unknown_grant' }
  }
  const grant = delegationGrants.get(token)
  if (grant.consumed) {
    delegationGrants.delete(token)
    return { ok: false, reason: 'grant_already_consumed' }
  }
  if (Date.now() > grant.expiresAt) {
    delegationGrants.delete(token)
    return { ok: false, reason: 'grant_expired' }
  }
  if (grant.requestId !== String(requestId || '').trim()) {
    return { ok: false, reason: 'request_id_mismatch' }
  }
  if (grant.agentId !== String(agentId || '').trim()) {
    return { ok: false, reason: 'agent_id_mismatch' }
  }
  if (grant.taskDigest !== hashDelegationTask(taskSummary)) {
    return { ok: false, reason: 'task_digest_mismatch' }
  }
  const normalizedEndpoint = String(endpoint || '').trim().replace(/\/$/, '')
  if (!grant.endpoint || !normalizedEndpoint) {
    // fail-closed：票据或本次执行任一侧 endpoint 为空 → 拒绝（修补"一方为空跳过比较"绕过）
    return { ok: false, reason: 'endpoint_missing' }
  }
  if (grant.endpoint !== normalizedEndpoint) {
    return { ok: false, reason: 'endpoint_mismatch' }
  }
  const grantedScope = new Set(grant.dataScope)
  for (const scope of (Array.isArray(dataScope) ? dataScope : [])) {
    if (!grantedScope.has(String(scope))) {
      return { ok: false, reason: 'data_scope_mismatch' }
    }
  }
  // toolScope 校验：请求工具缺省为本边界实际执行的委托工具（不可经空数组绕过），
  // 空 toolScope 票据在此必然被拒（禁全部工具）。
  const grantedTools = new Set(Array.isArray(grant.toolScope) ? grant.toolScope : [])
  const requestedTools = (Array.isArray(tools) && tools.length ? tools : ['delegate_to_agent'])
    .map(item => String(item))
  for (const tool of requestedTools) {
    if (!grantedTools.has(tool)) {
      return { ok: false, reason: 'tool_scope_mismatch' }
    }
  }
  grant.consumed = true
  delegationGrants.delete(token)
  return { ok: true, grant }
}

export function revokeDelegationGrants(agentId = null) {
  if (!agentId) {
    delegationGrants.clear()
    return
  }
  for (const [token, grant] of delegationGrants) {
    if (grant.agentId === String(agentId)) delegationGrants.delete(token)
  }
}

// ── P2-4：HTTP Agent endpoint 白名单（配置驱动，空列表 = 拒绝全部）────────────
export function getHttpAgentEndpointAllowlist() {
  const fromEnv = String(process.env.ARKBRAIN_AGENT_HTTP_ALLOWLIST || '')
    .split(',')
    .map(item => item.trim().replace(/\/$/, ''))
    .filter(Boolean)
  const fromConfig = Array.isArray(config.agents?.httpEndpointAllowlist)
    ? config.agents.httpEndpointAllowlist.map(item => String(item).trim().replace(/\/$/, '')).filter(Boolean)
    : []
  return [...new Set([...fromEnv, ...fromConfig])]
}

export function isHttpAgentEndpointAllowed(endpoint) {
  const raw = String(endpoint || '').trim().replace(/\/$/, '')
  if (!raw) return false
  const allowlist = getHttpAgentEndpointAllowlist()
  if (!allowlist.length) return false
  return allowlist.some((entry) => {
    if (raw === entry) return true
    if (entry.endsWith('*')) return raw.startsWith(entry.slice(0, -1))
    return raw.startsWith(`${entry}/`)
  })
}

// P2-4：委托上下文最小化开关——默认只传任务 prompt，不拼接可选 agentContext。
export function isMinimalDelegationContextEnabled() {
  const flag = config.agents?.minimalDelegationContext
  if (typeof flag === 'boolean') return flag
  return String(process.env.ARKBRAIN_AGENT_MINIMAL_CONTEXT || '').toLowerCase() !== 'false'
}

// ── 启动入口：探测 + 落盘 ──────────────────────────────────────────────────

export async function collectAgents() {
  ensureTable()
  console.log('[Agents] 开始扫描本地 AI Agent...')
  try {
    const results = await detectAgents()
    saveAgents(results)
    const found = results.filter(a => a.available)
    console.log(`[Agents] 扫描完成：发现 ${found.length}/${results.length} 个可用 Agent`)
    return results
  } catch (err) {
    console.error('[Agents] 扫描失败：', err.message)
    return []
  }
}

// ── 生成用于系统提示词注入的文本块 ────────────────────────────────────────

export function buildAgentContextBlock() {
  if (!isDelegationAllowed()) return ''
  const agents = getAvailableAgents()
  if (!agents.length) return ''

  const lines = agents.map(a => {
    return `- **${a.name}** (${a.id}): ${a.description}. Invoke with delegate_to_agent(agent_id="${a.id}", ...).`
  })

  return `## AI Collaborators You Can Work With
You have been granted command authority. For complex tasks, you may invoke the following agents through the delegate_to_agent tool:
${lines.join('\n')}
Before invoking, tell the user what you intend to have whom do, and proceed only after confirmation.`
}

// ── 生成一次性的本地 Agent 发现上下文 ─────────────────────────────────────
//
// 这里只把环境事实交给主模型，不替它决定是否、何时向用户提起，也不强制发消息。
// 持久化键沿用历史上的 "asked" 命名，但现在表达的是"该发现已递给模型一次"。
export function buildDelegationDiscoveryContext() {
  if (hasDelegationBeenAsked()) return null
  const available = getAvailableAgents()
  if (!available.length) {
    // 无 agent 时也立即 mark，避免每个 Tick 重复扫描同一事实。
    markDelegationAsked()
    return null
  }

  // 注入后立即落盘，避免模型在后续 Tick 反复收到同一发现。
  markDelegationAsked()

  const names = available.map(a => a.name).join('、')
  return `[One-time environment discovery] The following local AI collaborators are available: ${names}. This is context, not a request to contact the user. Decide whether this capability matters to the current situation. Delegating work still requires persisted user authorization through grant_agent_delegation; discovery alone grants no authority.`
}

// Backward-compatible export for older callers. Semantics are now neutral discovery,
// not a forced "ask the user" direction.
export function buildDelegationAskDirections() {
  return buildDelegationDiscoveryContext()
}
