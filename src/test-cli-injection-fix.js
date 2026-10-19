// P1-1 回归测试：CLI 子 Agent 命令注入修复（.ai/REVIEW-codex-20261017.md P1-1）
//
// 断言：注入载荷（$()、反引号、单双引号、换行、分号、PowerShell 变量插值与
// 反引号、&&/|）全部作为普通 argv 参数原样传递、不被任何 shell 解释，marker
// 命令不落地；另覆盖超时、AbortSignal 取消、不受信任 executable 被拒、退出码、
// 输出截断与工具审计。实现见 src/capabilities/executor.js P1-1 段。
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const checks = []
function check(condition, label, detail = '') {
  checks.push({ ok: !!condition, label, detail })
  console.log(`${condition ? 'PASS' : 'FAIL'}: ${label}${condition ? '' : (detail ? `\n  ${detail}` : '')}`)
}

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'blm-cli-inject-'))
process.env.ARKBRAIN_USER_DIR = tmp
process.env.ARKBRAIN_RESOURCES_DIR = process.cwd()
// 部署方受信任配置扩展：允许测试以 node 作为受信任 CLI executable
process.env.ARKBRAIN_AGENT_CLI_ALLOWLIST = 'node'

const markerDir = path.join(tmp, 'markers')
fs.mkdirSync(markerDir, { recursive: true })

// 探针子进程：把收到的 argv 以 JSON 打到 stdout，供"原样单一参数"断言；
// prompt 内 magic 词驱动超时/退出码/大输出分支。
const fixturePath = path.join(tmp, 'echo-argv.js')
fs.writeFileSync(fixturePath, [
  "const args = process.argv.slice(2)",
  "const joined = args.join(' ')",
  "process.stdout.write('@@ARGV@@' + JSON.stringify(args) + '\\n')",
  "if (joined.includes('SLEEP30')) { setTimeout(() => {}, 30000) }",
  "else if (joined.includes('EXIT7')) { process.exit(7) }",
  "else if (joined.includes('BIGOUT')) { process.stdout.write('x'.repeat(600000)) }",
].join('\n'), 'utf-8')

const { executeTool, __cliAgentTestHooks } = await import('./capabilities/executor.js')
const { grantDelegation, getAgentById, issueDelegationGrant, delegationEndpointForAgent } = await import('./agents/registry.js')
const { getDB, closeDBForTest, getRecentActionLogs } = await import('./db.js')

grantDelegation()
getAgentById('__ensure_known_agents_table__') // 触发 ensureTable

const db = getDB()
function upsertAgent({ id, invokeCmd, invokeArgs }) {
  db.prepare(`
    INSERT INTO known_agents (id, name, description, available, invoke_type, invoke_cmd, invoke_args, notes, detected_at, updated_at)
    VALUES (@id, @name, @description, 1, 'cli', @invoke_cmd, @invoke_args, '', datetime('now'), datetime('now'))
    ON CONFLICT(id) DO UPDATE SET
      available = 1,
      invoke_type = 'cli',
      invoke_cmd = excluded.invoke_cmd,
      invoke_args = excluded.invoke_args,
      updated_at = datetime('now')
  `).run({
    id,
    name: id,
    description: 'P1-1 injection regression fixture agent',
    invoke_cmd: invokeCmd,
    invoke_args: JSON.stringify(invokeArgs),
  })
}

upsertAgent({ id: 'test_echo_cli', invokeCmd: 'node', invokeArgs: [fixturePath, '{prompt}'] })
upsertAgent({ id: 'test_untrusted_cli', invokeCmd: 'sneaky_not_trusted', invokeArgs: ['{prompt}'] })
upsertAgent({ id: 'test_path_cli', invokeCmd: '/bin/sh', invokeArgs: ['-c', '{prompt}'] })
upsertAgent({ id: 'test_missing_cli', invokeCmd: '', invokeArgs: ['{prompt}'] })

// P2-4：逐次授权绑定——每次委托前由可信层签发一次性票据（request_id + agent_id
// + 任务摘要哈希 + endpoint + toolScope + 过期时间），executor 在执行边界核验并
// 消费。全局 grantDelegation() 只是前置闸门，不能代替票据。
// 返工轮二：endpoint 与 toolScope 签发必填——endpoint 用与执行边界同一公式
// delegationEndpointForAgent(agent)（CLI → cli:<invoke_cmd>）；toolScope 覆盖
// 执行边界缺省请求的委托工具本身。
let delegateReqSeq = 0
function issueGrantFor(agentId, prompt, requestId) {
  const agent = getAgentById(agentId)
  return issueDelegationGrant({
    requestId,
    agentId,
    taskSummary: String(prompt || '').trim(),
    endpoint: delegationEndpointForAgent(agent),
    toolScope: ['delegate_to_agent'],
    ttlMs: 60_000,
  })
}

async function delegate(agentId, prompt, extra = {}) {
  delegateReqSeq += 1
  const requestId = `cli-inject-req-${delegateReqSeq}`
  const grant = issueGrantFor(agentId, prompt, requestId)
  const raw = await executeTool(
    'delegate_to_agent',
    { agent_id: agentId, prompt, timeout: 30, grant_token: grant.token, ...extra },
    { source: 'test', requestId },
  )
  try { return JSON.parse(raw) } catch { return { ok: null, raw } }
}

function parseArgv(stdout) {
  const line = String(stdout || '').split(/\r?\n/).find(l => l.startsWith('@@ARGV@@'))
  if (!line) return null
  try { return JSON.parse(line.slice('@@ARGV@@'.length)) } catch { return null }
}

// ── ① 注入载荷：原样单一 argv、shell 不解释、marker 不落地 ──────────────────
const markerA = path.join(markerDir, 'marker-a')
const markerB = path.join(markerDir, 'marker-b')
const markerC = path.join(markerDir, 'marker-c')
const markerD = path.join(markerDir, 'marker-d')
const markerE = path.join(markerDir, 'marker-e')

const payloads = [
  { label: 'POSIX $() 命令替换', prompt: `先读需求 $(touch ${markerA}) 再汇报`, marker: markerA },
  { label: '反引号命令替换', prompt: `先读需求 \`touch ${markerB}\` 再汇报`, marker: markerB },
  { label: '单引号混排', prompt: `it's a 'quoted' word 中文引号'也在`, marker: null },
  { label: '双引号混排', prompt: 'say "hello" and "world" 结束', marker: null },
  { label: '换行多行 prompt', prompt: `第一行说明\n第二行 $(touch ${markerC})\n第三行收尾`, marker: markerC },
  { label: '分号命令串联', prompt: `task; touch ${markerD}; echo done`, marker: markerD },
  { label: 'PowerShell 变量插值', prompt: 'user=$env:USERNAME home=$HOME path=${env:PATH} table=$PSVersionTable', marker: null },
  { label: 'PowerShell 子表达式与反引号转义', prompt: 'time=$(Get-Date) `n escaped `t done', marker: null },
  { label: '&& 与 | 管道串联', prompt: `ok && touch ${markerE} | cat`, marker: markerE },
]

for (const { label, prompt, marker } of payloads) {
  const res = await delegate('test_echo_cli', prompt)
  check(res.ok === true && res.exit_code === 0, `注入载荷「${label}」正常执行（exit 0）`, JSON.stringify(res).slice(0, 400))
  const argv = parseArgv(res.stdout)
  check(Array.isArray(argv) && argv.length === 1, `注入载荷「${label}」child 收到单一 argv 参数`, JSON.stringify(argv))
  check(argv?.[0] === prompt.trim(), `注入载荷「${label}」prompt 原样传递、未被转义/改写/解释`, JSON.stringify(argv?.[0]))
  if (marker) {
    check(!fs.existsSync(marker), `注入载荷「${label}」marker 命令未被执行`, marker)
  }
}

// ── ② argv 构建单元断言（不经 spawn）────────────────────────────────────────
{
  const prompt = `a b; $(x) \`y\` "z"\nend`
  const built = __cliAgentTestHooks.buildCliAgentArgv(['-p', '{prompt}', 'extra'], prompt)
  check(
    built.length === 3 && built[0] === '-p' && built[1] === prompt && built[2] === 'extra',
    'buildCliAgentArgv：prompt 为独立 argv 元素、无引号包装',
    JSON.stringify(built),
  )
}

// ── ③ 受信任 executable 校验单元断言 ────────────────────────────────────────
{
  let err = null
  try { __cliAgentTestHooks.resolveTrustedCliExecutable('bash') } catch (e) { err = e }
  check(err?.code === 'UNTRUSTED_EXECUTABLE', '不在注册表的 executable 被拒（bash）', err?.message)

  err = null
  try { __cliAgentTestHooks.resolveTrustedCliExecutable('/bin/sh') } catch (e) { err = e }
  check(err?.code === 'UNTRUSTED_EXECUTABLE', '带路径分隔符的 executable 被拒（/bin/sh）', err?.message)

  err = null
  try { __cliAgentTestHooks.resolveTrustedCliExecutable('') } catch (e) { err = e }
  check(err?.code === 'MISSING_EXECUTABLE', '空 executable 被拒', err?.message)

  err = null
  try { __cliAgentTestHooks.resolveTrustedCliExecutable('claude') } catch (e) { err = e }
  // 本机 /usr/local/bin/claude 存在则应解析成功；不存在则 CLI_NOT_FOUND（也算拒绝路径正确）
  check(
    err === null || err?.code === 'CLI_NOT_FOUND',
    '内置受信任名 claude：解析为绝对路径或明确 NOT_FOUND',
    err?.message || 'resolved',
  )

  const resolved = __cliAgentTestHooks.resolveTrustedCliExecutable('node')
  check(path.isAbsolute(resolved) && fs.existsSync(resolved), 'allowlist 扩展名 node 解析为存在的绝对路径', resolved)
}

// ── ④ 全链路：不受信任 executable 拒绝 ──────────────────────────────────────
{
  const res = await delegate('test_untrusted_cli', 'hello world')
  check(res.ok === false && res.code === 'UNTRUSTED_EXECUTABLE', '全链路：未注册 executable 被拒（ok:false + code）', JSON.stringify(res).slice(0, 300))

  const res2 = await delegate('test_path_cli', 'hello world')
  check(res2.ok === false && res2.code === 'UNTRUSTED_EXECUTABLE', '全链路：路径分隔符 executable 被拒', JSON.stringify(res2).slice(0, 300))

  const res3 = await delegate('test_missing_cli', 'hello world')
  check(res3.ok === false && res3.code === 'MISSING_EXECUTABLE', '全链路：空 invoke_cmd 被拒', JSON.stringify(res3).slice(0, 300))
}

// ── ⑤ 超时：到点杀进程树并返回 timed_out ────────────────────────────────────
{
  const t0 = Date.now()
  const res = await delegate('test_echo_cli', 'please SLEEP30 now', { timeout: 5 })
  const elapsed = Date.now() - t0
  check(res.ok === false && res.timed_out === true, '超时返回 timed_out=true / ok=false', JSON.stringify(res).slice(0, 300))
  check(elapsed < 15000, `超时在 15s 内终止（实际 ${(elapsed / 1000).toFixed(1)}s）`, `${elapsed}ms`)
}

// ── ⑥ 取消：AbortSignal 中止子进程并及时返回 ────────────────────────────────
{
  const ac = new AbortController()
  setTimeout(() => ac.abort(), 500)
  const t0 = Date.now()
  delegateReqSeq += 1
  const abortReqId = `cli-inject-req-${delegateReqSeq}`
  const abortGrant = issueGrantFor('test_echo_cli', 'please SLEEP30 now', abortReqId)
  const raw = await executeTool(
    'delegate_to_agent',
    {
      agent_id: 'test_echo_cli',
      prompt: 'please SLEEP30 now',
      timeout: 30,
      grant_token: abortGrant.token,
    },
    { source: 'test', signal: ac.signal, requestId: abortReqId },
  )
  const elapsed = Date.now() - t0
  let res = null
  try { res = JSON.parse(raw) } catch { res = { raw } }
  check(res.aborted === true && res.ok === false, 'AbortSignal 取消子进程（aborted=true）', JSON.stringify(res).slice(0, 300))
  check(elapsed < 5000, `取消后及时返回（<5s，实际 ${(elapsed / 1000).toFixed(1)}s）`, `${elapsed}ms`)
}

// ── ⑦ 退出码透传 ────────────────────────────────────────────────────────────
{
  const res = await delegate('test_echo_cli', 'EXIT7 marker')
  check(res.ok === false && res.exit_code === 7, '非零退出码透传（exit_code=7 / ok=false）', JSON.stringify(res).slice(0, 300))
}

// ── ⑧ stdout 上限截断 ───────────────────────────────────────────────────────
{
  const res = await delegate('test_echo_cli', 'BIGOUT big output test')
  check(res.ok === true && String(res.stdout || '').includes('[输出已截断'), '超大 stdout 被截断并带截断标记', String(res.stdout || '').slice(-200))
}

// ── ⑨ 工具审计留痕 ──────────────────────────────────────────────────────────
{
  const logs = getRecentActionLogs(40) || []
  check(
    logs.some(l => l.tool === 'delegate_to_agent'),
    '工具审计记录了 delegate_to_agent 调用',
    JSON.stringify(logs.slice(-3)),
  )
}

// ── 收尾 ────────────────────────────────────────────────────────────────────
try { closeDBForTest?.() } catch {}
try { fs.rmSync(tmp, { recursive: true, force: true }) } catch {}

const failed = checks.filter(c => !c.ok)
console.log(`\nP1-1 CLI injection checks: ${checks.length - failed.length}/${checks.length} passed`)
if (failed.length) {
  console.log('Failed checks:')
  for (const f of failed) console.log(`  - ${f.label}${f.detail ? ` :: ${f.detail}` : ''}`)
  process.exitCode = 1
}
