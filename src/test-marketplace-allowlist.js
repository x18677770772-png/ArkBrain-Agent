// P1-2 回归测试：marketplace 不可信工具默认拒绝（止血）
// （.ai/REVIEW-codex-20261017.md P1-2 / D-008）
//
// 覆盖：未登记（无来源/无哈希）工具被拒 + 日志留痕、allowlist 内工具可安装/
// 加载/执行、哈希不匹配被拒（含受信来源）、第三方安装需 allowlist、来源登记
// 无效被拒、撤销 allowlist 后执行被拒、受信 local 通道锚定、静态扫描仍生效。
// Verify 返工轮（2026-10-18）：安装 source 缺省不再默认可信 "local"——按未登记
// （untrusted）走 allowlist，空列表即拒绝并留痕（见用例 ②b）。
// 说明：静态扫描不是沙箱；完整进程隔离见 REVIEW P1-2（后续版本）。
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const checks = []
function check(condition, label, detail = '') {
  checks.push({ ok: !!condition, label, detail })
  console.log(`${condition ? 'PASS' : 'FAIL'}: ${label}${condition ? '' : (detail ? `\n  ${detail}` : '')}`)
}

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'blm-mkt-allow-'))
process.env.ARKBRAIN_USER_DIR = tmp
process.env.ARKBRAIN_RESOURCES_DIR = process.cwd()
// 起点：空 allowlist（第三方默认拒绝）
delete process.env.ARKBRAIN_MARKETPLACE_ALLOWLIST

const { paths } = await import('./paths.js')
const {
  installTool,
  executeInstalledTool,
  getInstalledToolSchema,
  isInstalledTool,
  loadInstalledTools,
  uninstallTool,
  computeToolContentHash,
} = await import('./capabilities/marketplace/index.js')

const toolsDir = path.join(paths.sandboxDir, 'installed_tools')
fs.mkdirSync(toolsDir, { recursive: true })
const baseSchema = { type: 'object', properties: {}, required: [] }

function writeToolFile(fileName, meta) {
  fs.writeFileSync(path.join(toolsDir, fileName), JSON.stringify(meta, null, 2), 'utf-8')
}

async function expectInstallError(label, args, expectedRe) {
  let err = null
  try {
    await installTool(args)
  } catch (e) {
    err = e
  }
  check(err !== null && expectedRe.test(err.message), label, err?.message || 'unexpected success')
}

// ── ① 未列入 allowlist 的第三方安装被拒（安装入口 fail-closed）──────────────
{
  await expectInstallError(
    '第三方工具未列入 allowlist 时安装被拒绝',
    { name: 'tp_denied', description: 'third party denied', parameters: baseSchema, code: 'return "x"', source: 'third_party' },
    /ARKBRAIN_MARKETPLACE_ALLOWLIST/,
  )
  check(!isInstalledTool('tp_denied'), '被拒工具未进入运行时注册表')
  check(!fs.existsSync(path.join(toolsDir, 'tp_denied.json')), '被拒安装不写盘')
}

// ── ② 无效来源登记被拒 ──────────────────────────────────────────────────────
{
  await expectInstallError(
    '未知 source 被拒（来源登记校验）',
    { name: 'tp_badsrc', description: 'bad source', parameters: baseSchema, code: 'return "x"', source: 'unknown_src' },
    /来源登记无效/,
  )
}

// ── ②b source 缺省（未登记）→ 按 untrusted 走 allowlist：空列表即拒绝并留痕 ──
// Verify 返工轮（2026-10-18）：缺省 source 不再默认可信 "local"（未登记默认拒绝）。
{
  const warns = []
  const origWarn = console.warn
  console.warn = (...args) => { warns.push(args.join(' ')); origWarn(...args) }
  let err = null
  try {
    await installTool({
      name: 'no_src_tool',
      description: 'missing source must not default to trusted local',
      parameters: baseSchema,
      code: 'return "x"',
    })
  } catch (e) {
    err = e
  } finally {
    console.warn = origWarn
  }
  check(
    err !== null && /ARKBRAIN_MARKETPLACE_ALLOWLIST/.test(err.message),
    'source 缺省时安装被拒绝（未登记默认拒绝，不落为可信 local）',
    err?.message || 'unexpected success',
  )
  check(
    warns.some(w => w.includes('no_src_tool')),
    'source 缺省被拒有日志留痕（console.warn）',
    warns.join(' | ') || 'no warn captured',
  )
  check(!isInstalledTool('no_src_tool'), '缺省 source 被拒后不进入运行时注册表')
  check(!fs.existsSync(path.join(toolsDir, 'no_src_tool.json')), '缺省 source 被拒后不写盘')
}

// ── ③ allowlist 内的第三方工具：可安装、可执行、落盘带来源与哈希 ───────────
{
  process.env.ARKBRAIN_MARKETPLACE_ALLOWLIST = 'tp_allowed'
  const installed = await installTool({
    name: 'tp_allowed',
    description: 'allowlisted third party tool',
    parameters: baseSchema,
    code: 'return "allowed-ok"',
    source: 'third_party',
  })
  check(/安装成功/.test(installed), 'allowlist 内第三方工具安装成功', installed)
  check(isInstalledTool('tp_allowed'), 'allowlist 内第三方工具进入注册表')
  const result = await executeInstalledTool('tp_allowed', {})
  check(result === 'allowed-ok', 'allowlist 内第三方工具可执行', result)
  const disk = JSON.parse(fs.readFileSync(path.join(toolsDir, 'tp_allowed.json'), 'utf-8'))
  check(
    disk.source === 'third_party' && /^[a-f0-9]{64}$/.test(disk.content_hash),
    '安装落盘记录来源登记（source）与内容哈希（content_hash）',
    JSON.stringify({ source: disk.source, content_hash: disk.content_hash }),
  )
}

// ── ④ 撤销 allowlist → 执行被拒（可撤销）───────────────────────────────────
{
  process.env.ARKBRAIN_MARKETPLACE_ALLOWLIST = ''
  let err = null
  try { await executeInstalledTool('tp_allowed', {}) } catch (e) { err = e }
  check(
    err !== null && /ARKBRAIN_MARKETPLACE_ALLOWLIST/.test(err.message),
    '撤销 allowlist 后，已注册第三方工具执行被拒',
    err?.message || 'unexpected success',
  )
  process.env.ARKBRAIN_MARKETPLACE_ALLOWLIST = 'tp_allowed,tp_disk'
}

// ── ⑤ allowlist 内 + 来源/哈希齐全的落盘第三方工具可加载执行（启动加载路径）─
{
  const code = 'return "disk-ok"'
  writeToolFile('tp_disk.json', {
    name: 'tp_disk',
    description: 'disk third party tool',
    parameters: baseSchema,
    code,
    source: 'third_party',
    content_hash: computeToolContentHash({ name: 'tp_disk', description: 'disk third party tool', parameters: baseSchema, permissions: undefined, code }),
    installed_at: new Date().toISOString(),
  })
  await loadInstalledTools()
  check(getInstalledToolSchema('tp_disk')?.function?.name === 'tp_disk', 'allowlist 内第三方落盘工具可加载')
  const result = await executeInstalledTool('tp_disk', {})
  check(result === 'disk-ok', 'allowlist 内第三方落盘工具可执行', result)
}

// ── ⑥ 未登记（无 source / 无哈希）落盘工具被拒 + 日志留痕 ───────────────────
{
  writeToolFile('unreg_x.json', {
    name: 'unreg_x',
    description: 'hand dropped unregistered tool',
    parameters: baseSchema,
    code: 'return "should-not-load"',
    installed_at: new Date().toISOString(),
  })
  const warns = []
  const origWarn = console.warn
  console.warn = (...args) => { warns.push(args.join(' ')); origWarn(...args) }
  try {
    await loadInstalledTools()
  } finally {
    console.warn = origWarn
  }
  check(!getInstalledToolSchema('unreg_x'), '未登记落盘工具被拒载')
  check(
    warns.some(w => w.includes('unreg_x') && /无来源登记/.test(w)),
    '未登记拒绝有日志留痕',
    warns.filter(w => w.includes('unreg_x')).join(' | ') || 'no warn captured',
  )
}

// ── ⑦ 哈希不匹配被拒（受信来源同样被拒）+ 篡改检测 ─────────────────────────
{
  // ⑦a 错误哈希
  writeToolFile('local_tampered.json', {
    name: 'local_tampered',
    description: 'wrong hash tool',
    parameters: baseSchema,
    code: 'return "nope"',
    source: 'local',
    content_hash: '0'.repeat(64),
    installed_at: new Date().toISOString(),
  })
  // ⑦b 哈希是对"另一份代码"算的（内容被换掉）
  const origCode = 'return "original"'
  const swappedCode = 'return "swapped"'
  writeToolFile('local_swapped.json', {
    name: 'local_swapped',
    description: 'swapped content tool',
    parameters: baseSchema,
    code: swappedCode,
    source: 'local',
    content_hash: computeToolContentHash({ name: 'local_swapped', description: 'swapped content tool', parameters: baseSchema, permissions: undefined, code: origCode }),
    installed_at: new Date().toISOString(),
  })

  const warns = []
  const origWarn = console.warn
  console.warn = (...args) => { warns.push(args.join(' ')); origWarn(...args) }
  try {
    await loadInstalledTools()
  } finally {
    console.warn = origWarn
  }
  check(!getInstalledToolSchema('local_tampered'), '哈希不匹配（错误哈希）被拒载')
  check(!getInstalledToolSchema('local_swapped'), '哈希不匹配（内容被替换）被拒载')
  check(
    warns.some(w => w.includes('local_tampered') && /哈希/.test(w))
      && warns.some(w => w.includes('local_swapped') && /哈希/.test(w)),
    '哈希不匹配拒绝有日志留痕',
    warns.filter(w => /local_(tampered|swapped)/.test(w)).join(' | ') || 'no warn captured',
  )
}

// ── ⑧ 受信 local 来源 + 哈希正确：未列入 allowlist 也可加载（信任边界锚定）──
{
  const code = 'return "local-ok"'
  writeToolFile('local_trusted.json', {
    name: 'local_trusted',
    description: 'first-party channel tool',
    parameters: baseSchema,
    code,
    source: 'local',
    content_hash: computeToolContentHash({ name: 'local_trusted', description: 'first-party channel tool', parameters: baseSchema, permissions: undefined, code }),
    installed_at: new Date().toISOString(),
  })
  await loadInstalledTools()
  check(getInstalledToolSchema('local_trusted')?.function?.name === 'local_trusted', '受信 local 来源落盘工具可加载（无需 allowlist）')
  const result = await executeInstalledTool('local_trusted', {})
  check(result === 'local-ok', '受信 local 来源工具可执行', result)
}

// ── ⑨ 静态扫描仍照常运行（lint 层未因止血移除；但它不是沙箱）──────────────
{
  let err = null
  try {
    await installTool({
      name: 'scan_bad',
      description: 'dangerous globals should still be caught by lint',
      parameters: baseSchema,
      code: 'return process.cwd()',
      source: 'local',
    })
  } catch (e) { err = e }
  check(err !== null && /global runtime access/.test(err.message), '静态 denylist 扫描仍拦截危险代码（lint 前置）', err?.message || 'unexpected success')
}

// ── 收尾：清理注册表与临时目录 ──────────────────────────────────────────────
for (const name of ['tp_allowed', 'tp_disk', 'local_trusted']) {
  try { if (isInstalledTool(name)) uninstallTool({ name }) } catch {}
}
try { fs.rmSync(tmp, { recursive: true, force: true }) } catch {}

const failed = checks.filter(c => !c.ok)
console.log(`\nP1-2 marketplace allowlist checks: ${checks.length - failed.length}/${checks.length} passed`)
if (failed.length) {
  console.log('Failed checks:')
  for (const f of failed) console.log(`  - ${f.label}${f.detail ? ` :: ${f.detail}` : ''}`)
  process.exitCode = 1
}
