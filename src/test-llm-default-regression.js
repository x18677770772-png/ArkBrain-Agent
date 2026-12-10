// Run: node src/test-llm-default-regression.js
//
// Verifies that the default (responses) buildLLMRequestParams output in the
// current working tree is byte-for-byte identical to the baseline `main` (081a76f).

import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..')
const SRC_DIR = path.join(REPO_ROOT, 'src')

const tmpUserDir = fs.mkdtempSync(path.join(os.tmpdir(), 'arkbrain-reg-user-'))
const tmpBaseDir = fs.mkdtempSync(path.join(os.tmpdir(), 'arkbrain-reg-base-'))
process.env.ARKBRAIN_USER_DIR = tmpUserDir

for (const k of [
  'DEEPSEEK_API_KEY', 'MINIMAX_API_KEY', 'OPENAI_API_KEY', 'DASHSCOPE_API_KEY',
  'MOONSHOT_API_KEY', 'ZHIPU_API_KEY', 'MIMO_API_KEY',
]) delete process.env[k]

function rewriteRelativeImports(source, { configTargetUrl = null } = {}) {
  return source.replace(/(from\s+['"]|import\s+['"])(\.[^'"]+)(['"])/g, (_m, prefix, rel, suffix) => {
    if (configTargetUrl && rel === './config.js') {
      return `${prefix}${configTargetUrl}${suffix}`
    }
    const absUrl = pathToFileURL(path.resolve(SRC_DIR, rel)).href
    return `${prefix}${absUrl}${suffix}`
  })
}

try {
  // Symlink node_modules so bare package imports (e.g. 'openai') resolve in tmpBaseDir
  fs.symlinkSync(path.join(REPO_ROOT, 'node_modules'), path.join(tmpBaseDir, 'node_modules'))

  const baseConfigSrc = execFileSync('git', ['show', '081a76f:src/config.js'], {
    cwd: REPO_ROOT,
    encoding: 'utf-8',
  })
  const baseLlmSrc = execFileSync('git', ['show', '081a76f:src/llm.js'], {
    cwd: REPO_ROOT,
    encoding: 'utf-8',
  })

  const baseConfigPath = path.join(tmpBaseDir, 'config.js')
  const baseLlmPath = path.join(tmpBaseDir, 'llm.js')
  const baseConfigUrl = pathToFileURL(baseConfigPath).href

  fs.writeFileSync(baseConfigPath, rewriteRelativeImports(baseConfigSrc), 'utf-8')
  fs.writeFileSync(baseLlmPath, rewriteRelativeImports(baseLlmSrc, { configTargetUrl: baseConfigUrl }), 'utf-8')

  const baseConfigMod = await import(baseConfigUrl)
  const baseLlmMod = await import(pathToFileURL(baseLlmPath).href)

  const currentConfigMod = await import('./config.js')
  const currentLlmMod = await import('./llm.js')

  assert.equal(currentConfigMod.config.apiFormat, 'responses', 'default config.apiFormat must be responses')

  const sampleTools = [
    {
      type: 'function',
      function: {
        name: 'read_file',
        description: 'Read a file from disk',
        parameters: {
          type: 'object',
          properties: { path: { type: 'string' } },
          required: ['path'],
        },
      },
    },
  ]

  const multiTurnMessages = [
    { role: 'system', content: 'You are ArkBrain.' },
    { role: 'user', content: 'Inspect readme.txt' },
    { type: 'reasoning', id: 'rs_1', summary: [], content: [{ type: 'reasoning_text', text: 'Checking file.' }] },
    { type: 'function_call', id: 'fc_1', call_id: 'call_1', name: 'read_file', arguments: '{"path":"readme.txt"}', status: 'completed' },
    { type: 'function_call_output', call_id: 'call_1', output: 'hello world' },
    { role: 'assistant', phase: 'commentary', content: 'Almost done.' },
    { role: 'user', content: 'Summarize it.' },
  ]

  const scenarios = [
    {
      name: 'deepseek default thinking=true + tools',
      provider: 'deepseek',
      model: 'deepseek-v4-pro',
      input: { messages: multiTurnMessages, toolSchemas: sampleTools, temperature: 0.5, topP: 0.9, maxTokens: 1024, thinking: true },
    },
    {
      name: 'deepseek thinking=false',
      provider: 'deepseek',
      model: 'deepseek-v4-pro',
      input: { messages: [{ role: 'user', content: 'hi' }], toolSchemas: [], temperature: 0.7, topP: 0.95, maxTokens: 512, thinking: false },
    },
    {
      name: 'openai gpt-5 thinking=true (encrypted reasoning include)',
      provider: 'openai',
      model: 'gpt-5',
      input: { messages: multiTurnMessages, toolSchemas: sampleTools, temperature: 0.5, topP: 0.9, maxTokens: 2048, thinking: true },
    },
    {
      name: 'openai gpt-5 thinking=false',
      provider: 'openai',
      model: 'gpt-5',
      input: { messages: [{ role: 'user', content: 'quick' }], toolSchemas: [], temperature: 0.5, topP: 0.9, maxTokens: 256, thinking: false },
    },
    {
      name: 'zhipu temperature clamping (1.5 -> 1)',
      provider: 'zhipu',
      model: 'glm-5.1',
      input: { messages: [{ role: 'user', content: 'clamp' }], toolSchemas: sampleTools, temperature: 1.5, topP: 0.8, maxTokens: 500, thinking: true },
    },
    {
      name: 'moonshot kimi-k2.6 sampling omission',
      provider: 'moonshot',
      model: 'kimi-k2.6',
      input: { messages: [{ role: 'user', content: 'kimi' }], toolSchemas: sampleTools, temperature: 0.6, topP: 0.9, maxTokens: 400, thinking: false },
    },
  ]

  for (const s of scenarios) {
    baseConfigMod.config.provider = s.provider
    baseConfigMod.config.model = s.model
    currentConfigMod.config.provider = s.provider
    currentConfigMod.config.model = s.model
    currentConfigMod.config.apiFormat = 'responses'

    const before = baseLlmMod.__internals.buildLLMRequestParams({ ...s.input, model: s.model })
    const after = currentLlmMod.__internals.buildLLMRequestParams({ ...s.input, model: s.model })

    assert.deepStrictEqual(after, before, `deepStrictEqual mismatch on: ${s.name}`)
    assert.equal(JSON.stringify(after), JSON.stringify(before), `JSON byte-for-byte mismatch on: ${s.name}`)
    console.log(`PASS regression: ${s.name}`)
  }

  console.log(`\nAll ${scenarios.length} default Responses regression scenarios matched 081a76f byte-for-byte.`)
} finally {
  try { fs.rmSync(tmpBaseDir, { recursive: true, force: true }) } catch {}
  try { fs.rmSync(tmpUserDir, { recursive: true, force: true }) } catch {}
}
