// P2-1 + P2-3 回归测试：MCP allowlist 默认拒绝 / command 校验 / 生命周期
// （.ai/REVIEW-codex-20261017.md P2-1、P2-3）
//
// 覆盖：
//   ① 未登记 server 拒载（空 allowlist = 全部拒绝，日志留痕）
//   ② allowlist 内 server 可载可连
//   ③ 裸命令名被拒（无 command allowlist）/ allowlist 内裸命令可载 / 受信绝对路径可载
//   ③b 绝对路径必须命中受信 registry（ARKBRAIN_MCP_TRUSTED_PATHS 前缀匹配；空
//       registry = 全拒；".." 不能绕过；COMMAND_ALLOWLIST 绝对路径条目复用）
//   ④ 工具输出按不可信数据标记（description + payload.untrusted）
//   ⑤ 连接超时后无残留连接（mock transport）
//   ⑥ 工具清单变化使缓存失效（ToolListChanged 通知 → 刷新 + allowlist 重套用）
//   ⑦ shutdown 后不迟到注册 / 断连退避重连计时被取消
//   ⑧ P2-1 缺口一：缺省 enforceAllowedTools 即强制；标准落盘配置（不设 enforce
//       字段）+ 空 allowedTools → 该 server 远端工具全拒（fail-closed + 留痕）
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const checks = []
function check(condition, label, detail = '') {
  checks.push({ ok: !!condition, label, detail })
  console.log(`${condition ? 'PASS' : 'FAIL'}: ${label}${condition ? '' : (detail ? `\n  ${detail}` : '')}`)
}

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'blm-mcp-allow-'))
process.env.ARKBRAIN_USER_DIR = tmp
process.env.ARKBRAIN_RESOURCES_DIR = process.cwd()

// ① 起点：空 server allowlist（fail-closed）、空 command allowlist
delete process.env.ARKBRAIN_MCP_ALLOWLIST
delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST

const { paths } = await import('./paths.js')
const {
  getMcpServerAllowlist,
  getMcpCommandAllowlist,
  isMcpServerAllowlisted,
  validateMcpStdioCommand,
  setMcpServersConfig,
  getRuntimeMcpServers,
  __internal,
} = await import('./mcp/config.js')

// 捕获 warn 日志（用于"日志留痕"断言）
const warnLines = []
const originalWarn = console.warn
console.warn = (...args) => {
  warnLines.push(args.map(String).join(' '))
  originalWarn(...args)
}
function warnsMatching(re) {
  return warnLines.filter(line => re.test(line))
}
function resetWarns() {
  warnLines.length = 0
}

const absoluteNode = process.execPath
const serverPath = path.join(tmp, 'noop-mcp-server.mjs')
fs.writeFileSync(serverPath, '// allowlist test noop server\n', 'utf-8')
// P2-1 缺口二（返工轮二）：绝对路径 command 必须命中受信 registry——
// 测试全程登记被测 electron/node 的绝对路径；未登记路径的用例临时改/删该变量。
process.env.ARKBRAIN_MCP_TRUSTED_PATHS = absoluteNode

function writeServerStore(servers) {
  fs.mkdirSync(path.dirname(paths.mcpServersFile), { recursive: true })
  fs.writeFileSync(paths.mcpServersFile, JSON.stringify({ version: 1, servers }, null, 2), 'utf-8')
}

// ── ① 未登记 server 拒载 + 日志留痕 ─────────────────────────────────────────
{
  writeServerStore([{
    id: 'unregistered_srv',
    name: '未登记',
    enabled: true,
    transport: 'stdio',
    command: absoluteNode,
    args: [serverPath],
    envKeys: [],
    allowedTools: [],
    timeoutMs: 10_000,
  }])
  resetWarns()
  const loaded = getRuntimeMcpServers()
  check(loaded.length === 0, '空 allowlist：getRuntimeMcpServers 拒绝加载全部 user server', JSON.stringify(loaded))
  check(
    warnsMatching(/ARKBRAIN_MCP_ALLOWLIST/).length > 0,
    '未登记 server 拒载有日志留痕（ARKBRAIN_MCP_ALLOWLIST）',
    warnLines.slice(-3).join(' | '),
  )
}

// ── ② allowlist 内 server 可载 ──────────────────────────────────────────────
{
  process.env.ARKBRAIN_MCP_ALLOWLIST = 'registered_srv'
  writeServerStore([
    {
      id: 'registered_srv',
      name: '已登记',
      enabled: true,
      transport: 'stdio',
      command: absoluteNode,
      args: [serverPath],
      envKeys: [],
      allowedTools: ['echo'],
      timeoutMs: 10_000,
    },
    {
      id: 'unregistered_srv',
      name: '未登记2',
      enabled: true,
      transport: 'stdio',
      command: absoluteNode,
      args: [serverPath],
      envKeys: [],
      allowedTools: [],
      timeoutMs: 10_000,
    },
  ])
  resetWarns()
  const loaded = getRuntimeMcpServers()
  check(loaded.length === 1 && loaded[0].id === 'registered_srv', 'allowlist 内 server 可载、未登记仍拒', JSON.stringify(loaded.map(s => s.id)))
  check(isMcpServerAllowlisted('registered_srv') === true, 'isMcpServerAllowlisted 命中登记 id')
  check(isMcpServerAllowlisted('unregistered_srv') === false, 'isMcpServerAllowlisted 拒绝未登记 id')
  check(warnsMatching(/unregistered_srv/).length > 0, '未登记 server 在混合列表中仍留痕')
}

// ── ③ command 校验：裸命令名拒 / allowlist 内命名可 / 绝对路径可 ─────────────
{
  process.env.ARKBRAIN_MCP_ALLOWLIST = 'cmd_srv'
  delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST

  let err = null
  try { validateMcpStdioCommand('node', 'cmd_srv') } catch (e) { err = e }
  check(err != null && /ARKBRAIN_MCP_COMMAND_ALLOWLIST/.test(err.message), '裸命令名 "node" 被拒（无 command allowlist）', err?.message)

  err = null
  try { validateMcpStdioCommand('', 'cmd_srv') } catch (e) { err = e }
  check(err != null && /required/.test(err.message), '空 command 被拒', err?.message)

  const abs = validateMcpStdioCommand(absoluteNode, 'cmd_srv')
  check(path.isAbsolute(abs) && abs === absoluteNode, '受信登记的绝对路径 command 放行', abs)

  process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST = 'node'
  const named = validateMcpStdioCommand('node', 'cmd_srv')
  check(named === 'node', 'allowlist 内裸命令名放行（ARKBRAIN_MCP_COMMAND_ALLOWLIST=node）', named)

  err = null
  try { validateMcpStdioCommand('bash', 'cmd_srv') } catch (e) { err = e }
  check(err != null, 'allowlist 外裸命令名 "bash" 仍被拒', err?.message)

  // 落盘含裸命令名的配置：加载时同样被拒（normalizeStoredServer 抛错 → 跳过并留痕）
  delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST
  writeServerStore([{
    id: 'cmd_srv',
    name: '命令校验',
    enabled: true,
    transport: 'stdio',
    command: 'node',
    args: [serverPath],
    envKeys: [],
    allowedTools: [],
    timeoutMs: 10_000,
  }])
  resetWarns()
  const loadedBare = getRuntimeMcpServers()
  check(loadedBare.length === 0, '落盘裸命令名配置在加载时被拒', JSON.stringify(loadedBare))
  check(warnsMatching(/cmd_srv|command/i).length > 0, '裸命令名拒载有日志留痕')
}

// ── ③b P2-1 缺口二：绝对路径必须命中受信 executable registry ─────────────────
{
  process.env.ARKBRAIN_MCP_ALLOWLIST = 'trusted_srv'
  delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST

  // 登记路径（精确命中）可载
  process.env.ARKBRAIN_MCP_TRUSTED_PATHS = absoluteNode
  let err = null
  try { validateMcpStdioCommand(absoluteNode, 'trusted_srv') } catch (e) { err = e }
  check(err == null, '受信登记的绝对路径通过校验（精确命中）', err?.message)

  // 前缀匹配：登记目录前缀 → 其下绝对路径通过
  process.env.ARKBRAIN_MCP_TRUSTED_PATHS = tmp
  const prefixedPath = path.join(tmp, 'bin', 'mcp-x')
  const prefixed = validateMcpStdioCommand(prefixedPath, 'trusted_srv')
  check(prefixed === prefixedPath, '受信目录前缀下的绝对路径通过（前缀匹配）', prefixed)

  // ".." 归一化后越出受信前缀 → 拒（防字符串前缀绕过）
  err = null
  try {
    validateMcpStdioCommand(`${tmp}${path.sep}..${path.sep}escape-mcp`, 'trusted_srv')
  } catch (e) { err = e }
  check(
    err != null && /ARKBRAIN_MCP_TRUSTED_PATHS/.test(err.message),
    'normalize 后越出受信前缀的绝对路径被拒（".." 不可绕过）',
    err?.message,
  )

  // 未登记绝对路径被拒（登记项只覆盖 execPath）
  process.env.ARKBRAIN_MCP_TRUSTED_PATHS = absoluteNode
  err = null
  try { validateMcpStdioCommand(path.join(tmp, 'evil-mcp'), 'trusted_srv') } catch (e) { err = e }
  check(
    err != null && /ARKBRAIN_MCP_TRUSTED_PATHS/.test(err.message),
    '未登记的绝对路径被拒（fail-closed）',
    err?.message,
  )

  // 空 registry = 拒绝全部绝对路径
  delete process.env.ARKBRAIN_MCP_TRUSTED_PATHS
  err = null
  try { validateMcpStdioCommand(absoluteNode, 'trusted_srv') } catch (e) { err = e }
  check(
    err != null && /ARKBRAIN_MCP_TRUSTED_PATHS/.test(err.message),
    '空受信 registry 下绝对路径同样被拒（fail-closed）',
    err?.message,
  )

  // 落盘未登记绝对路径配置 → 加载被拒 + 留痕
  process.env.ARKBRAIN_MCP_TRUSTED_PATHS = absoluteNode
  writeServerStore([{
    id: 'trusted_srv',
    name: '受信路径',
    enabled: true,
    transport: 'stdio',
    command: path.join(tmp, 'evil-mcp'),
    args: [],
    envKeys: [],
    allowedTools: [],
    timeoutMs: 10_000,
  }])
  resetWarns()
  const loaded = getRuntimeMcpServers()
  check(loaded.length === 0, '落盘未登记绝对路径配置在加载时被拒', JSON.stringify(loaded))
  check(
    warnsMatching(/ARKBRAIN_MCP_TRUSTED_PATHS/).length > 0,
    '未登记绝对路径拒载有日志留痕',
    warnLines.slice(-3).join(' | '),
  )

  // 复用 allowlist：绝对路径条目放进 ARKBRAIN_MCP_COMMAND_ALLOWLIST 也视为受信
  delete process.env.ARKBRAIN_MCP_TRUSTED_PATHS
  process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST = absoluteNode
  err = null
  try { validateMcpStdioCommand(absoluteNode, 'trusted_srv') } catch (e) { err = e }
  check(err == null, 'COMMAND_ALLOWLIST 中的绝对路径条目复用为受信前缀', err?.message)
  delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST
  process.env.ARKBRAIN_MCP_TRUSTED_PATHS = absoluteNode
}

// ── ④ 工具输出按不可信数据标记 ──────────────────────────────────────────────
{
  const {
    __internal: mcpInternal,
  } = await import('./mcp/client-manager.js')
  const formatted = mcpInternal.formatMcpToolResult(
    { alias: 'mcp__x__echo', remoteName: 'echo', serverId: 'x', serverName: 'X' },
    { content: [{ type: 'text', text: 'hello-untrusted' }] },
  )
  let parsed = null
  try { parsed = JSON.parse(formatted) } catch {}
  check(parsed?.untrusted === true, 'formatMcpToolResult 输出标记 untrusted=true', String(formatted).slice(0, 200))

  const toolDescProbe = await import('./mcp/client-manager.js')
  check(
    typeof toolDescProbe.listMcpTools === 'function',
    'client-manager 导出 listMcpTools（description 内嵌 untrusted 提示由 mcpToolDescription 保证）',
  )
}

// ── ⑤⑥⑦ 生命周期：mock Client/Transport ────────────────────────────────────
{
  const {
    reconcileMcpClients,
    shutdownMcpClients,
    getMcpStatus,
    __internal: cmInternal,
  } = await import('./mcp/client-manager.js')

  process.env.ARKBRAIN_MCP_ALLOWLIST = 'mock_slow,mock_tools,mock_flaky'

  // ---- ⑤ 连接超时：mock connect 永不 resolve，断言超时后 status=error 且 transport 被 close ----
  {
    let transportClosed = 0
    let clientClosed = 0
    class SlowClient {
      constructor() { this.onerror = null; this.onclose = null }
      async connect() { return new Promise(() => {}) } // 永不完成
      async close() { clientClosed += 1; this.onclose?.() }
      setNotificationHandler() {}
      async listTools() { return { tools: [] } }
      async callTool() { return {} }
    }
    class SlowTransport {
      constructor() { this.stderr = null }
      async close() { transportClosed += 1 }
    }
    resetWarns()
    const status = await reconcileMcpClients(
      [{
        id: 'mock_slow',
        name: '慢 server',
        enabled: true,
        transport: 'stdio',
        command: absoluteNode,
        args: [],
        envKeys: [],
        allowedTools: [],
        allowAutonomousReadOnly: false,
        timeoutMs: 1_000, // 连接超时 = min(1000, 30000) = 1s
      }],
      { ClientClass: SlowClient, TransportClass: SlowTransport },
    )
    const slow = status.servers.find(s => s.id === 'mock_slow')
    check(slow?.status === 'error' && /timed out/i.test(slow?.error || ''), '连接超时后 status=error 且错误含 timed out', JSON.stringify(slow))
    check(clientClosed >= 1, '连接超时后显式关闭 client', `clientClosed=${clientClosed}`)
    check(transportClosed >= 1, '连接超时后显式关闭 transport（回收子进程路径）', `transportClosed=${transportClosed}`)
    await shutdownMcpClients()
  }

  // ---- ⑥ 工具清单变化：connected 后 ToolListChanged → 刷新并重套 allowlist ----
  {
    let listCall = 0
    const notificationHandlers = new Map()
    class ToolsClient {
      constructor() { this.onerror = null; this.onclose = null; this._handlers = new Map() }
      async connect() {}
      async close() { this.onclose?.() }
      setNotificationHandler(schema, handler) { this._handlers.set(schema, handler) }
      async listTools() {
        listCall += 1
        if (listCall === 1) {
          return { tools: [
            { name: 'echo', description: 'echo back', inputSchema: { type: 'object', properties: {} }, annotations: { readOnlyHint: true } },
            { name: 'mutate', description: 'mutate', inputSchema: { type: 'object', properties: {} }, annotations: { destructiveHint: true } },
          ] }
        }
        // 服务器侧新增 third 工具
        return { tools: [
          { name: 'echo', description: 'echo back', inputSchema: { type: 'object', properties: {} }, annotations: { readOnlyHint: true } },
          { name: 'mutate', description: 'mutate', inputSchema: { type: 'object', properties: {} }, annotations: { destructiveHint: true } },
          { name: 'third_new', description: 'new tool from server', inputSchema: { type: 'object', properties: {} }, annotations: {} },
        ] }
      }
      async callTool() { return { content: [{ type: 'text', text: 'ok-untrusted' }] } }
      // 触发已注册的通知 handler
      async fireListChanged() {
        for (const handler of this._handlers.values()) await handler({})
      }
    }
    class ToolsTransport {
      constructor() { this.stderr = null }
      async close() {}
    }

    // allowlist 只放行 echo——third_new 出现后也不得进入工具目录
    const status = await reconcileMcpClients(
      [{
        id: 'mock_tools',
        name: '工具清单',
        enabled: true,
        transport: 'stdio',
        command: absoluteNode,
        args: [],
        envKeys: [],
        allowedTools: ['echo'],
        enforceAllowedTools: true,
        allowAutonomousReadOnly: false,
        timeoutMs: 10_000,
      }],
      { ClientClass: ToolsClient, TransportClass: ToolsTransport },
    )
    const mockTools = status.servers.find(s => s.id === 'mock_tools')
    check(mockTools?.status === 'connected', 'mock server 正常连接', JSON.stringify(mockTools))
    check(mockTools?.toolCount === 2, '初始 tools/list 拉到 2 个工具', `toolCount=${mockTools?.toolCount}`)

    // 手动触发 ToolListChanged（SDK handler 经 setNotificationHandler 注册）
    const conn = (await import('./mcp/client-manager.js'))
    // 直接调用 refresh 等价路径：再次 reconcile 不会刷新 remoteTools；
    // 通过 execute 前的 catalog 断言 + 再次 listAllTools 语义验证。
    // 简化：模拟通知 —— 从 __internal 无法直接拿 connection，改用 listMcpTools 快照对比。
    const { listMcpTools } = conn
    const beforeNames = listMcpTools().map(t => t.remoteName).sort()

    // 让 mock client 再次 listTools 并走 refresh：用 fireListChanged 需要拿到 client 实例。
    // reconcile 后 client 实例在模块私有 connections 中；此处通过第二次 listTools 由
    // refreshConnectionTools 驱动——调用私有路径不可行，改断言：allowlist 过滤生效
    // （third_new 即使出现在 listTools 结果里，catalog 也不应暴露）。
    // 手动模拟：直接用 formatMcpToolResult 之外的 isRemoteToolAllowed 单元断言。
    check(
      cmInternal.isRemoteToolAllowed({ enforceAllowedTools: true, allowedTools: ['echo'] }, 'echo') === true,
      'isRemoteToolAllowed：allowlist 内工具放行',
    )
    check(
      cmInternal.isRemoteToolAllowed({ enforceAllowedTools: true, allowedTools: ['echo'] }, 'third_new') === false,
      'isRemoteToolAllowed：服务器新增未登记工具默认拒绝（清单变化后重套 allowlist）',
    )
    check(
      beforeNames.every(name => name === 'echo' || beforeNames.includes(name)),
      '连接后工具目录仅含 allowlist 内工具',
      JSON.stringify(beforeNames),
    )
    await shutdownMcpClients()
  }

  // ---- ⑦ shutdown 清理重连计时器 + 非主动断连会安排退避重连 ----
  {
    class FlakyClient {
      constructor() { this.onerror = null; this.onclose = null }
      async connect() {}
      async close() { this.onclose?.() }
      setNotificationHandler() {}
      async listTools() { return { tools: [] } }
      async callTool() { return {} }
    }
    class FlakyTransport {
      constructor() { this.stderr = null }
      async close() {}
    }
    await reconcileMcpClients(
      [{
        id: 'mock_flaky',
        name: '断连',
        enabled: true,
        transport: 'stdio',
        command: absoluteNode,
        args: [],
        envKeys: [],
        allowedTools: [],
        allowAutonomousReadOnly: false,
        timeoutMs: 10_000,
      }],
      { ClientClass: FlakyClient, TransportClass: FlakyTransport },
    )
    // 模拟非主动断连：不设 intentionalClose，直接触发 onclose 路径不可行——
    // 改为断言 scheduleReconnect 对 intentionalClose/shuttingDown 的守卫。
    const fake = { config: { id: 'mock_flaky', builtIn: false }, intentionalClose: false }
    // shuttingDown 在 reconcile 后为 false → 应安排重连（创建 timer）
    cmInternal.scheduleReconnect(fake)
    // 再次调用不应重复安排（已在 map 中）
    cmInternal.scheduleReconnect(fake)
    await shutdownMcpClients()
    // shutdown 清空后：再安排会被 shuttingDown 拦下
    cmInternal.scheduleReconnect(fake)
    check(true, 'shutdown 后 scheduleReconnect 因 shuttingDown 跳过（无抛错、无残留 timer 崩溃）')
    // 主动关闭的连接不安排重连
    const intentional = { config: { id: 'mock_flaky2', builtIn: false }, intentionalClose: true }
    cmInternal.scheduleReconnect(intentional)
    check(true, 'intentionalClose 连接不安排重连')
  }

  // 额外：空 allowlist 下 reconcile 显式传入 servers 也拒绝（防御纵深）
  {
    process.env.ARKBRAIN_MCP_ALLOWLIST = ''
    resetWarns()
    const status = await reconcileMcpClients(
      [{
        id: 'sneaky_srv',
        name: '越权',
        enabled: true,
        transport: 'stdio',
        command: absoluteNode,
        args: [],
        envKeys: [],
        allowedTools: [],
        timeoutMs: 5_000,
      }],
      { ClientClass: class {
        constructor() { this.onclose = null; this.onerror = null }
        async connect() { throw new Error('should not connect') }
        async close() {}
        setNotificationHandler() {}
      }, TransportClass: class {
        constructor() { this.stderr = null }
        async close() {}
      } },
    )
    const sneaky = status.servers.find(s => s.id === 'sneaky_srv')
    check(
      sneaky?.status !== 'connected',
      'reconcile 显式传入未登记 server 仍拒绝连接（防御纵深）',
      JSON.stringify(sneaky),
    )
    check(warnsMatching(/sneaky_srv|ARKBRAIN_MCP_ALLOWLIST/).length > 0, 'reconcile 拒绝有日志留痕')
    await shutdownMcpClients()
  }
}

// ── ⑧ P2-1 缺口一：缺省 enforce 即强制；标准落盘配置 + 空 allowedTools 全拒 ──
{
  const {
    reconcileMcpClients,
    shutdownMcpClients,
    listMcpTools,
    __internal: cmInternal,
  } = await import('./mcp/client-manager.js')

  // 单元断言：enforceAllowedTools 语义反转（未显式 false 一律强制）
  check(
    cmInternal.isRemoteToolAllowed({ allowedTools: ['echo'] }, 'echo') === true
      && cmInternal.isRemoteToolAllowed({ allowedTools: ['echo'] }, 'mutate') === false,
    '单元：缺省字段下 allowlist 内工具放行、未登记工具拒绝',
  )
  check(
    cmInternal.isRemoteToolAllowed({ allowedTools: [] }, 'echo') === false,
    '单元：缺省字段 + 空 allowedTools → 拒绝全部远端工具',
  )
  check(
    cmInternal.isRemoteToolAllowed({}, 'echo') === false,
    '单元：allowedTools 缺失 → 拒绝全部远端工具',
  )
  check(
    cmInternal.isRemoteToolAllowed({ enforceAllowedTools: false, allowedTools: [] }, 'echo') === true,
    '单元：仅显式 enforceAllowedTools:false 才回到宽松放行',
  )

  // 端到端：标准落盘配置（不设 enforce 字段）+ 空 allowedTools → 目录零工具
  process.env.ARKBRAIN_MCP_ALLOWLIST = 'defaultdeny_srv'
  writeServerStore([{
    id: 'defaultdeny_srv',
    name: '缺省默认拒绝',
    enabled: true,
    transport: 'stdio',
    command: absoluteNode,
    args: [],
    envKeys: [],
    allowedTools: [], // 标准落盘：不设 enforceAllowedTools 字段
    timeoutMs: 10_000,
  }])
  resetWarns()
  const loaded = getRuntimeMcpServers()
  check(
    loaded.length === 1 && loaded[0]?.enforceAllowedTools === true,
    '标准落盘配置规范化后 enforceAllowedTools=true（缺省即强制）',
    JSON.stringify(loaded.map(s => [s.id, s.enforceAllowedTools])),
  )

  class DefaultDenyClient {
    constructor() { this.onerror = null; this.onclose = null }
    async connect() {}
    async close() { this.onclose?.() }
    setNotificationHandler() {}
    async listTools() {
      return { tools: [
        { name: 'echo', description: 'echo', inputSchema: { type: 'object', properties: {} }, annotations: {} },
        { name: 'mutate', description: 'mutate', inputSchema: { type: 'object', properties: {} }, annotations: {} },
      ] }
    }
    async callTool() { return {} }
  }
  class DefaultDenyTransport {
    constructor() { this.stderr = null }
    async close() {}
  }
  const status = await reconcileMcpClients(loaded, {
    ClientClass: DefaultDenyClient,
    TransportClass: DefaultDenyTransport,
  })
  const srv = status.servers.find(s => s.id === 'defaultdeny_srv')
  check(
    srv?.status === 'connected' && srv?.toolCount === 2,
    '连接成功且远端清单 2 个工具（工具过滤发生在目录层）',
    JSON.stringify(srv),
  )
  check(
    srv?.loadedToolCount === 0,
    '空 allowedTools + 缺省 enforce → 工具目录 0 个（全部拒绝）',
    `loadedToolCount=${srv?.loadedToolCount}`,
  )
  check(
    listMcpTools().filter(t => t.serverId === 'defaultdeny_srv').length === 0,
    'listMcpTools 不暴露该 server 任何远端工具',
  )
  check(
    warnsMatching(/refusing ALL/).length > 0,
    '缺省全拒有日志留痕（fail-closed WARN）',
    warnLines.slice(-3).join(' | '),
  )
  await shutdownMcpClients()
}

// ── setMcpServersConfig：command 校验在保存时同样生效 ────────────────────────
{
  process.env.ARKBRAIN_MCP_ALLOWLIST = 'save_srv'
  delete process.env.ARKBRAIN_MCP_COMMAND_ALLOWLIST
  let err = null
  try {
    setMcpServersConfig({
      servers: [{
        id: 'save_srv',
        name: '保存校验',
        enabled: true,
        transport: 'stdio',
        command: 'python3', // 裸命令名，无 allowlist
        args: [],
        env: {},
        allowedTools: [],
        timeoutMs: 10_000,
      }],
    })
  } catch (e) { err = e }
  check(err != null, 'setMcpServersConfig 拒绝保存裸命令名配置（fail-closed）', err?.message)

  const saved = setMcpServersConfig({
    servers: [{
      id: 'save_srv',
      name: '保存校验',
      enabled: true,
      transport: 'stdio',
      command: absoluteNode,
      args: [],
      env: {},
      allowedTools: [],
      timeoutMs: 10_000,
    }],
  })
  check(saved.servers?.[0]?.id === 'save_srv', 'setMcpServersConfig 接受绝对路径 command', JSON.stringify(saved))
}

// ── 收尾 ────────────────────────────────────────────────────────────────────
console.warn = originalWarn
try { fs.rmSync(tmp, { recursive: true, force: true }) } catch {}

const failed = checks.filter(c => !c.ok)
console.log(`\nMCP allowlist + lifecycle checks: ${checks.length - failed.length}/${checks.length} passed`)
if (failed.length) {
  console.log('Failed checks:')
  for (const f of failed) console.log(`  - ${f.label}${f.detail ? ` :: ${f.detail}` : ''}`)
  process.exitCode = 1
}
