import fs from 'fs'
import path from 'path'
import { paths } from '../paths.js'
import { deleteSecret, getSecret, hasSecret, setSecret } from '../capabilities/secret-store.js'

const STORE_VERSION = 1
const MASKED_SECRET = '[configured]'
const SERVER_ID_RE = /^[a-z][a-z0-9_-]{0,39}$/
const ENV_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/
const RESERVED_SERVER_IDS = new Set(['builtin_chrome_devtools', 'builtin_playwright', 'builtin_playwright_reader'])

// ─── P2-1 止血：MCP server / command 默认拒绝（.ai/REVIEW-codex-20261017.md P2-1）──
// · ARKBRAIN_MCP_ALLOWLIST（逗号分隔 server id）：未登记的 user MCP server 在
//   运行时（getRuntimeMcpServers / reconcile）一律拒绝加载并 console.warn 留痕。
//   空列表 = 拒绝全部 user MCP server（fail-closed，与 marketplace 同语义）。
//   内建 server（builtIn chrome 等）不走该通道。
// · ARKBRAIN_MCP_COMMAND_ALLOWLIST（逗号分隔裸命令名）：stdio command 必须是
//   命中该 allowlist 的裸命令名；其余裸命令名（PATH 上任意可执行）一律拒绝——
//   防止篡改 MCP 配置即可在本机拉起任意进程。
// · ARKBRAIN_MCP_TRUSTED_PATHS（逗号分隔绝对路径前缀）：绝对路径 command 必须
//   命中受信前缀（等值或前缀+分隔符边界，比较前 path.normalize 防 ".." 绕过）；
//   allowlist 中的绝对路径条目同样作为受信前缀复用。**空列表 = 拒绝全部绝对
//   路径**（fail-closed）——任意绝对路径不再自动放行（P2-1 缺口二，2026-10-19 返工）。
// · allowedTools 缺失/空数组 = 拒绝该 server 全部远端工具（在 normalize 时显式
//   落 enforceAllowedTools，client-manager.isRemoteToolAllowed 缺省强制，P2-1 缺口一）。
export function getMcpServerAllowlist() {
  return new Set(
    String(process.env.ARKBRAIN_MCP_ALLOWLIST || '')
      .split(',')
      .map(s => s.trim().toLowerCase())
      .filter(Boolean),
  )
}

export function getMcpCommandAllowlist() {
  return new Set(
    String(process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST || '')
      .split(',')
      .map(s => s.trim().toLowerCase())
      .filter(Boolean),
  )
}

export function isMcpServerAllowlisted(serverId) {
  return getMcpServerAllowlist().has(String(serverId || '').trim().toLowerCase())
}

// 受信 executable 前缀登记（去尾分隔符 + normalize；跳过非绝对路径条目与根 "/"）。
export function getMcpTrustedPaths() {
  const rawEntries = [
    ...String(process.env.ARKBRAIN_MCP_TRUSTED_PATHS || '').split(','),
    // 复用 command allowlist：其中的绝对路径条目同样视为受信前缀
    ...String(process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST || '').split(','),
  ]
  const out = new Set()
  for (const entry of rawEntries) {
    const trimmed = String(entry || '').trim()
    if (!trimmed || !path.isAbsolute(trimmed)) continue
    const normalized = path.normalize(trimmed.replace(/[\\/]+$/, ''))
    if (normalized && normalized !== path.sep) out.add(normalized)
  }
  return out
}

function isTrustedExecutablePath(absPath) {
  for (const prefix of getMcpTrustedPaths()) {
    if (absPath === prefix) return true
    const withSep = prefix.endsWith(path.sep) ? prefix : prefix + path.sep
    if (absPath.startsWith(withSep)) return true
  }
  return false
}

// command 校验：绝对路径必须命中受信 registry（ARKBRAIN_MCP_TRUSTED_PATHS /
// command allowlist 中的绝对路径条目，前缀匹配）；裸命令名必须命中
// ARKBRAIN_MCP_COMMAND_ALLOWLIST。返回规范化 command 或抛错（fail-closed）。
export function validateMcpStdioCommand(command, serverId) {
  const raw = String(command || '').trim()
  if (!raw) throw new Error(`command is required for MCP server "${serverId}"`)
  if (raw.length > 4096) throw new Error(`command is too long for MCP server "${serverId}"`)
  if (path.isAbsolute(raw)) {
    // normalize 后再比前缀，防止 "/受信前缀/../恶意路径" 绕过登记
    const normalized = path.normalize(raw)
    if (!isTrustedExecutablePath(normalized)) {
      throw new Error(
        `MCP server "${serverId}" command "${raw}" rejected: absolute paths must match a trusted prefix in ARKBRAIN_MCP_TRUSTED_PATHS (or an absolute-path entry in ARKBRAIN_MCP_COMMAND_ALLOWLIST); an empty trusted registry rejects all absolute paths`,
      )
    }
    return normalized
  }
  const names = getMcpCommandAllowlist()
  const lowered = raw.toLowerCase()
  const base = lowered.replace(/\.(exe|com|cmd|bat)$/i, '')
  if (names.has(lowered) || names.has(base)) return raw
  throw new Error(
    `MCP server "${serverId}" command "${raw}" rejected: bare command names must be listed in ARKBRAIN_MCP_COMMAND_ALLOWLIST, or use an absolute path registered in ARKBRAIN_MCP_TRUSTED_PATHS`,
  )
}

function readStore() {
  try {
    const parsed = JSON.parse(fs.readFileSync(paths.mcpServersFile, 'utf-8'))
    if (parsed?.version === STORE_VERSION && Array.isArray(parsed.servers)) return parsed
  } catch {}
  return { version: STORE_VERSION, servers: [] }
}

function writeStore(store) {
  const tmp = `${paths.mcpServersFile}.tmp`
  fs.mkdirSync(path.dirname(paths.mcpServersFile), { recursive: true })
  fs.writeFileSync(tmp, JSON.stringify(store, null, 2), { encoding: 'utf-8', mode: 0o600 })
  try { fs.chmodSync(tmp, 0o600) } catch {}
  fs.renameSync(tmp, paths.mcpServersFile)
}

function normalizeStringArray(value, label, { max = 128 } = {}) {
  if (value === undefined) return []
  if (!Array.isArray(value)) throw new Error(`${label} must be an array`)
  return value.map((item, index) => {
    if (typeof item !== 'string') throw new Error(`${label}[${index}] must be a string`)
    if (item.length > 4096) throw new Error(`${label}[${index}] is too long`)
    return item
  }).slice(0, max)
}

function normalizeEnv(value = {}) {
  if (value === undefined || value === null) return {}
  if (typeof value !== 'object' || Array.isArray(value)) throw new Error('env must be an object')
  const out = {}
  for (const [name, raw] of Object.entries(value)) {
    if (!ENV_NAME_RE.test(name)) throw new Error(`invalid environment variable name: "${name}"`)
    if (typeof raw !== 'string') throw new Error(`env.${name} must be a string`)
    if (raw.length > 16_384) throw new Error(`env.${name} is too long`)
    out[name] = raw
  }
  return out
}

function normalizeStoredServer(raw = {}) {
  const id = String(raw.id || '').trim().toLowerCase()
  if (!SERVER_ID_RE.test(id)) {
    throw new Error('server id must start with a lowercase letter and contain only lowercase letters, numbers, _ or - (max 40)')
  }
  if (RESERVED_SERVER_IDS.has(id)) {
    throw new Error(`server id "${id}" is reserved for a built-in MCP server`)
  }
  const transport = String(raw.transport || 'stdio').trim().toLowerCase()
  if (transport !== 'stdio') throw new Error(`MCP MVP only supports stdio transport (server "${id}")`)
  // P2-1：command 必须命中受信 registry（绝对路径前缀 / COMMAND_ALLOWLIST 裸命令名）
  const command = validateMcpStdioCommand(raw.command, id)
  const cwd = String(raw.cwd || '').trim()
  if (cwd.length > 4096) throw new Error(`cwd is too long for MCP server "${id}"`)
  const timeoutMs = Number(raw.timeoutMs ?? 60_000)
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1_000 || timeoutMs > 300_000) {
    throw new Error(`timeoutMs for MCP server "${id}" must be an integer between 1000 and 300000`)
  }
  const envKeys = normalizeStringArray(raw.envKeys, 'envKeys', { max: 64 })
  for (const name of envKeys) {
    if (!ENV_NAME_RE.test(name)) throw new Error(`invalid environment variable name: "${name}"`)
  }
  return {
    id,
    name: String(raw.name || id).trim().slice(0, 120) || id,
    enabled: raw.enabled !== false,
    transport,
    command,
    args: normalizeStringArray(raw.args, 'args'),
    cwd,
    envKeys: [...new Set(envKeys)],
    allowedTools: [...new Set(normalizeStringArray(raw.allowedTools, 'allowedTools'))],
    // P2-1 缺口一（返工轮二）：缺省即强制逐工具 allowlist——仅显式 false 关闭。
    // allowedTools 缺失/空数组在该语义下 = 拒绝该 server 全部远端工具（fail-closed），
    // 与 client-manager.isRemoteToolAllowed 的缺省行为保持一致。
    enforceAllowedTools: raw.enforceAllowedTools === false ? false : true,
    allowAutonomousReadOnly: raw.allowAutonomousReadOnly === true,
    timeoutMs,
  }
}

function secretRef(serverId, envName) {
  return `mcp:${serverId}:env:${envName}`
}

function publicServer(server) {
  return {
    ...server,
    env: Object.fromEntries((server.envKeys || []).map(name => [
      name,
      hasSecret(secretRef(server.id, name)) ? MASKED_SECRET : '',
    ])),
  }
}

export function getMcpServersConfig() {
  const servers = []
  for (const raw of readStore().servers) {
    try { servers.push(publicServer(normalizeStoredServer(raw))) } catch (err) {
      console.warn(`[mcp] config for server "${raw?.id || '?'}" rejected: ${err?.message || err}`)
    }
  }
  return { version: STORE_VERSION, servers }
}

export function getRuntimeMcpServers() {
  const servers = []
  const allowlist = getMcpServerAllowlist()
  for (const raw of readStore().servers) {
    try {
      const server = normalizeStoredServer(raw)
      // P2-1：未登记 server 默认拒绝加载（空 allowlist = 全部拒绝，fail-closed）
      if (!allowlist.has(server.id)) {
        console.warn(
          `[mcp] server "${server.id}" is not in ARKBRAIN_MCP_ALLOWLIST; refusing to load (add its id to the allowlist to enable it)`,
        )
        continue
      }
      const env = {}
      for (const name of server.envKeys) {
        const value = getSecret(secretRef(server.id, name))
        if (value) env[name] = value
      }
      servers.push({ ...server, env })
    } catch (err) {
      console.warn(`[mcp] server "${raw?.id || '?'}" rejected at load: ${err?.message || err}`)
    }
  }
  return servers
}

export function setMcpServersConfig(input = {}) {
  const incoming = Array.isArray(input) ? input : input.servers
  if (!Array.isArray(incoming)) throw new Error('servers must be an array')
  if (incoming.length > 32) throw new Error('at most 32 MCP servers may be configured')

  const previous = new Map(readStore().servers.map(raw => {
    try {
      const server = normalizeStoredServer(raw)
      return [server.id, server]
    } catch {
      return [String(raw?.id || ''), null]
    }
  }))
  const seen = new Set()
  // Validate the complete update before mutating the encrypted secret store.
  // A bad second server must not partially change the first server's secrets.
  const normalizedInputs = incoming.map(raw => {
    const env = normalizeEnv(raw?.env)
    const id = String(raw?.id || '').trim().toLowerCase()
    const prior = previous.get(id)
    const requestedEnvKeys = new Set([
      ...(Array.isArray(raw?.envKeys) ? raw.envKeys : []),
      ...(prior?.envKeys || []),
      ...Object.keys(env),
    ])
    const server = normalizeStoredServer({ ...raw, envKeys: [...requestedEnvKeys] })
    if (seen.has(server.id)) throw new Error(`duplicate MCP server id: "${server.id}"`)
    seen.add(server.id)
    return { env, prior, server }
  })

  const servers = normalizedInputs.map(({ env, prior, server }) => {
    const retainedEnvKeys = []
    for (const name of server.envKeys) {
      const value = env[name]
      if (value && value !== MASKED_SECRET) setSecret(secretRef(server.id, name), value)
      if (value === '' && Object.prototype.hasOwnProperty.call(env, name)) {
        deleteSecret(secretRef(server.id, name))
      }
      if (hasSecret(secretRef(server.id, name))) retainedEnvKeys.push(name)
    }
    for (const name of prior?.envKeys || []) {
      if (!retainedEnvKeys.includes(name)) deleteSecret(secretRef(server.id, name))
    }
    return { ...server, envKeys: retainedEnvKeys }
  })

  for (const prior of previous.values()) {
    if (!prior || seen.has(prior.id)) continue
    for (const name of prior.envKeys || []) deleteSecret(secretRef(prior.id, name))
  }

  writeStore({ version: STORE_VERSION, servers })
  return getMcpServersConfig()
}

export const __internal = {
  MASKED_SECRET,
  RESERVED_SERVER_IDS,
  normalizeStoredServer,
  secretRef,
  getMcpServerAllowlist,
  getMcpCommandAllowlist,
  getMcpTrustedPaths,
  isMcpServerAllowlisted,
  validateMcpStdioCommand,
}
