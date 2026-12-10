// Run: node src/test-llm-chat-completions.js
//
// Unit and local-HTTP SSE integration tests for OpenAI Chat Completions protocol support.

import assert from 'node:assert/strict'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { Readable } from 'node:stream'
import {
  buildChatCompletionsRequest,
  chatCompletionsStreamError,
  createChatCompletionsAccumulator,
  isAuthenticationError,
  isTransientError,
  normalizeApiFormat,
  toChatCompletionsMessages,
} from './llm-chat-completions.js'

const tmpUserDir = fs.mkdtempSync(path.join(os.tmpdir(), 'arkbrain-cc-test-'))
process.env.ARKBRAIN_USER_DIR = tmpUserDir

for (const k of [
  'DEEPSEEK_API_KEY', 'MINIMAX_API_KEY', 'OPENAI_API_KEY', 'DASHSCOPE_API_KEY',
  'MOONSHOT_API_KEY', 'ZHIPU_API_KEY', 'MIMO_API_KEY',
]) delete process.env[k]

const {
  activate,
  config,
  getActivationStatus,
  getProviderSummaries,
  saveLLMSettings,
  switchProviderConfig,
} = await import('./config.js')
const { callLLM, __internals } = await import('./llm.js')
const { handleSettingsRoutes } = await import('./api/routes/settings.js')
const { handleActivationRoutes } = await import('./api/routes/activation.js')

const { streamOnce, buildLLMRequestParams } = __internals

let currentHandler = null
const capturedRequests = []

const server = http.createServer(async (req, res) => {
  let rawBody = ''
  for await (const chunk of req) rawBody += chunk
  const body = rawBody ? JSON.parse(rawBody) : null
  const entry = { method: req.method, url: req.url, body }
  capturedRequests.push(entry)
  if (!currentHandler) {
    res.writeHead(500, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ error: { message: 'No handler configured' } }))
    return
  }
  await currentHandler(entry, req, res)
})

await new Promise((resolve, reject) => {
  server.once('error', reject)
  server.listen(0, '127.0.0.1', resolve)
})

const port = server.address().port
const mockBaseURL = `http://127.0.0.1:${port}/v1`

function writeSseChunk(res, payload) {
  res.write(`data: ${JSON.stringify(payload)}\n\n`)
}

function writeSseDone(res) {
  res.write('data: [DONE]\n\n')
  res.end()
}

function createMockRes() {
  return {
    statusCode: null,
    headers: null,
    body: '',
    writeHead(statusCode, headers) {
      this.statusCode = statusCode
      this.headers = headers
    },
    end(chunk = '') {
      this.body += String(chunk)
    },
  }
}

function createMockReq(method, payload) {
  const stream = Readable.from(payload !== undefined ? [Buffer.from(JSON.stringify(payload))] : [])
  stream.method = method
  stream.headers = { host: '127.0.0.1' }
  stream.socket = { remoteAddress: '127.0.0.1' }
  return stream
}

try {
  // ── Unit checks: buildChatCompletionsRequest & message conversion ──────────
  assert.equal(normalizeApiFormat(undefined), 'responses')
  assert.equal(normalizeApiFormat('chat-completions'), 'chat-completions')
  assert.throws(() => normalizeApiFormat('invalid-proto', { strict: true }), /Unsupported LLM API format/)

  const builtReq = buildChatCompletionsRequest({
    provider: 'openai',
    model: 'gpt-4o',
    messages: [
      { role: 'system', content: 'Be helpful.' },
      { role: 'user', content: 'Check file.' },
    ],
    toolSchemas: [{
      type: 'function',
      function: {
        name: 'read_file',
        description: 'Read a file',
        parameters: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] },
      },
    }],
    temperature: 0.3,
    topP: 0.9,
    maxTokens: 256,
    thinking: false,
    stream: true,
  })
  assert.equal(builtReq.model, 'gpt-4o')
  assert.equal(builtReq.stream, true)
  assert.equal(builtReq.store, false)
  assert.deepEqual(builtReq.stream_options, { include_usage: true })
  assert.equal(builtReq.max_completion_tokens, 256)
  assert.equal(builtReq.max_tokens, undefined)
  assert.equal(builtReq.tool_choice, 'auto')
  assert.equal(builtReq.tools[0].function.name, 'read_file')

  const genericReq = buildChatCompletionsRequest({
    provider: 'deepseek',
    model: 'deepseek-chat',
    messages: [{ role: 'user', content: 'hi' }],
    maxTokens: 128,
    stream: true,
  })
  assert.equal(genericReq.max_tokens, 128)
  assert.equal(genericReq.store, undefined)
  assert.equal(genericReq.stream_options, undefined)

  // Configure runtime to point at local mock server
  config.provider = 'custom'
  config.model = 'mock-chat-model'
  config.apiKey = 'mock-local-test-key'
  config.baseURL = mockBaseURL
  config.apiFormat = 'chat-completions'
  config.needsActivation = false

  const activeParams = buildLLMRequestParams({
    messages: [{ role: 'user', content: 'Hello' }],
    toolSchemas: [],
    temperature: 0.5,
    topP: 0.9,
    maxTokens: 100,
    thinking: false,
  })
  assert.ok(Array.isArray(activeParams.messages), 'chat-completions uses messages[]')
  assert.equal(activeParams.input, undefined, 'chat-completions does not emit Responses input[]')

  // ── Case 1: Pure text SSE stream (multi-delta concatenation) ────────────────
  capturedRequests.length = 0
  currentHandler = async (_entry, _req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    writeSseChunk(res, { id: 'c1', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { role: 'assistant', content: 'Hello' }, finish_reason: null }] })
    writeSseChunk(res, { id: 'c1', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { content: ', ' }, finish_reason: null }] })
    writeSseChunk(res, { id: 'c1', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { content: 'ArkBrain!' }, finish_reason: null }] })
    writeSseChunk(res, { id: 'c1', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })
    writeSseChunk(res, { id: 'c1', object: 'chat.completion.chunk', choices: [], usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 } })
    writeSseDone(res)
  }

  const streamEvents1 = []
  const res1 = await streamOnce({
    messages: [{ role: 'user', content: 'Say hi' }],
    toolSchemas: [],
    temperature: 0.5,
    topP: 0.9,
    onStream: ev => streamEvents1.push(ev),
  })
  assert.equal(capturedRequests.length, 1)
  assert.equal(capturedRequests[0].url, '/v1/chat/completions')
  assert.equal(res1.content, 'Hello, ArkBrain!')
  assert.deepEqual(res1.toolCalls, [])
  assert.equal(res1.aborted, false)
  assert.equal(res1.incomplete, false)
  assert.equal(
    streamEvents1.filter(e => e.event === 'chunk').map(e => e.text).join(''),
    'Hello, ArkBrain!',
  )
  console.log('PASS Case 1: pure text multi-delta SSE stream')

  // ── Case 2: Concurrent tool_calls fragmented across interleaved deltas ─────
  capturedRequests.length = 0
  currentHandler = async (_entry, _req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    writeSseChunk(res, {
      id: 'c2',
      object: 'chat.completion.chunk',
      choices: [{
        index: 0,
        delta: {
          role: 'assistant',
          tool_calls: [
            { index: 0, id: 'call_', type: 'function', function: { name: 'read_', arguments: '{"pa' } },
            { index: 1, id: 'call_', type: 'function', function: { name: 'list_d', arguments: '{"di' } },
          ],
        },
        finish_reason: null,
      }],
    })
    writeSseChunk(res, {
      id: 'c2',
      object: 'chat.completion.chunk',
      choices: [{
        index: 0,
        delta: {
          tool_calls: [
            { index: 0, id: 'a', function: { name: 'file', arguments: 'th":"a.txt"}' } },
            { index: 1, id: 'b', function: { name: 'ir', arguments: 'r":"."}' } },
          ],
        },
        finish_reason: null,
      }],
    })
    writeSseChunk(res, {
      id: 'c2',
      object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }],
    })
    writeSseDone(res)
  }

  const streamEvents2 = []
  const res2 = await streamOnce({
    messages: [{ role: 'user', content: 'Inspect files' }],
    toolSchemas: [
      { type: 'function', function: { name: 'read_file', parameters: { type: 'object', properties: {} } } },
      { type: 'function', function: { name: 'list_dir', parameters: { type: 'object', properties: {} } } },
    ],
    onStream: ev => streamEvents2.push(ev),
  })
  assert.equal(res2.toolCalls.length, 2)
  assert.deepEqual(
    res2.toolCalls.map(tc => ({ id: tc.id, name: tc.name, arguments: tc.arguments })),
    [
      { id: 'call_a', name: 'read_file', arguments: '{"path":"a.txt"}' },
      { id: 'call_b', name: 'list_dir', arguments: '{"dir":"."}' },
    ],
  )
  assert.equal(res2.outputItems.length, 1)
  assert.equal(res2.outputItems[0].role, 'assistant')
  assert.equal(res2.outputItems[0].tool_calls.length, 2)
  assert.equal(streamEvents2.filter(e => e.event === 'tool_preparing').length, 2)
  console.log('PASS Case 2: concurrent tool_calls fragment merging')

  // ── Case 3: Tool result replay (finish_reason:'tool_calls' -> role:'tool') ─
  const replayed = toChatCompletionsMessages([
    { role: 'system', content: 'System' },
    { role: 'user', content: 'Read a.txt' },
    ...res2.outputItems,
    { type: 'function_call_output', call_id: 'call_a', output: 'file-contents-a' },
    { role: 'tool', tool_call_id: 'call_b', content: 'dir-contents' },
  ])
  assert.equal(replayed[2].role, 'assistant')
  assert.equal(replayed[2].tool_calls[0].id, 'call_a')
  assert.deepEqual(replayed[3], { role: 'tool', tool_call_id: 'call_a', content: 'file-contents-a' })
  assert.deepEqual(replayed[4], { role: 'tool', tool_call_id: 'call_b', content: 'dir-contents' })
  assert.throws(() => toChatCompletionsMessages([{ role: 'tool', content: 'no id' }]), /tool_call_id/)

  // Full 2-round callLLM loop via local HTTP SSE server
  capturedRequests.length = 0
  let roundCounter = 0
  currentHandler = async (_entry, _req, res) => {
    roundCounter += 1
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    if (roundCounter === 1) {
      writeSseChunk(res, {
        id: 'loop1',
        object: 'chat.completion.chunk',
        choices: [{
          index: 0,
          delta: {
            role: 'assistant',
            tool_calls: [{ index: 0, id: 'call_loop_1', type: 'function', function: { name: 'read_file', arguments: '{"path":"note.txt"}' } }],
          },
          finish_reason: null,
        }],
      })
      writeSseChunk(res, { id: 'loop1', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] })
      writeSseDone(res)
      return
    }
    writeSseChunk(res, {
      id: 'loop2',
      object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: { role: 'assistant', content: 'The note says ok.' }, finish_reason: null }],
    })
    writeSseChunk(res, { id: 'loop2', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })
    writeSseDone(res)
  }

  const executedTools = []
  const loopResult = await callLLM({
    systemPrompt: 'Read note.txt and answer.',
    message: 'Check note.txt',
    tools: ['read_file'],
    mustReply: true,
    localReply: true,
    toolContext: { currentTargetId: 'ID:local-test' },
    _executeToolForTest: async (name, args) => {
      executedTools.push({ name, args })
      if (name === 'read_file') return JSON.stringify({ ok: true, content: 'ok' })
      if (name === 'send_message') return JSON.stringify({ ok: true, delivered: true, message_sent: true })
      throw new Error(`unexpected tool: ${name}`)
    },
  })
  assert.equal(roundCounter, 2)
  assert.equal(capturedRequests.length, 2)
  const round2Messages = capturedRequests[1].body.messages
  const assistantReplay = round2Messages.find(m => m.role === 'assistant' && Array.isArray(m.tool_calls))
  const toolReplay = round2Messages.find(m => m.role === 'tool' && m.tool_call_id === 'call_loop_1')
  assert.ok(assistantReplay, 'round 2 carries assistant tool_calls replay')
  assert.equal(assistantReplay.tool_calls[0].id, 'call_loop_1')
  assert.ok(toolReplay, 'round 2 carries role:tool message with matching tool_call_id')
  assert.equal(toolReplay.content, JSON.stringify({ ok: true, content: 'ok' }))
  assert.equal(loopResult.content, 'The note says ok.')
  assert.equal(loopResult.delivered, true)
  console.log('PASS Case 3: tool_calls replay (role:tool + tool_call_id) in callLLM loop')

  // ── Case 4: Mid-stream error event -> determinable thrown error ────────────
  currentHandler = async (_entry, _req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    writeSseChunk(res, {
      id: 'c4',
      object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: { role: 'assistant', content: '' }, finish_reason: null }],
    })
    writeSseChunk(res, {
      error: { message: 'Upstream gateway overloaded', code: 'upstream_overloaded', status: 503 },
    })
    writeSseDone(res)
  }

  let caughtErr = null
  try {
    await streamOnce({
      messages: [{ role: 'user', content: 'Trigger error' }],
      toolSchemas: [],
    })
  } catch (err) {
    caughtErr = err
  }
  assert.ok(caughtErr instanceof Error, 'mid-stream error event must throw')
  assert.equal(caughtErr.code, 'upstream_overloaded')
  assert.match(caughtErr.message, /Upstream gateway overloaded/)
  assert.equal(isTransientError(caughtErr), true)
  assert.equal(isTransientError({ code: 'ECHATCOMPLETIONSSTREAM', hadContent: true }), true)
  assert.equal(isAuthenticationError({ status: 401, message: 'Unauthorized' }), true)
  assert.equal(isAuthenticationError({ status: 400, message: 'Bad request' }), false)

  // Also test missing finish_reason accumulator error mapping
  const incompleteAcc = createChatCompletionsAccumulator()
  incompleteAcc.consume({ choices: [{ index: 0, delta: { content: 'partial' }, finish_reason: null }] })
  const missingTerminalErr = chatCompletionsStreamError(incompleteAcc.result())
  assert.equal(missingTerminalErr.code, 'ECHATCOMPLETIONSSTREAM')
  assert.equal(missingTerminalErr.hadContent, true)
  console.log('PASS Case 4: mid-stream error event & error classification')

  // ── Case 5: AbortController.abort() exits promptly ─────────────────────────
  let serverChunkTimer = null
  currentHandler = async (_entry, req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    writeSseChunk(res, {
      id: 'c5',
      object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: { role: 'assistant', content: 'First ' }, finish_reason: null }],
    })
    serverChunkTimer = setTimeout(() => {
      try {
        writeSseChunk(res, {
          id: 'c5',
          object: 'chat.completion.chunk',
          choices: [{ index: 0, delta: { content: 'Second' }, finish_reason: 'stop' }],
        })
        writeSseDone(res)
      } catch {}
    }, 5000)
    req.on('close', () => {
      if (serverChunkTimer) clearTimeout(serverChunkTimer)
    })
  }

  const abortController = new AbortController()
  const startedAt = Date.now()
  const abortRes = await streamOnce({
    messages: [{ role: 'user', content: 'Slow stream' }],
    toolSchemas: [],
    signal: abortController.signal,
    onStream: ev => {
      if (ev.event === 'chunk' && ev.text.includes('First')) {
        abortController.abort('user cancelled')
      }
    },
  })
  const elapsedMs = Date.now() - startedAt
  if (serverChunkTimer) clearTimeout(serverChunkTimer)
  assert.equal(abortRes.aborted, true)
  assert.match(abortRes.content, /First/)
  assert.ok(elapsedMs < 1500, `abort should exit promptly, took ${elapsedMs}ms`)
  console.log(`PASS Case 5: abort exited promptly in ${elapsedMs}ms`)

  // ── Case 6: Config + settings/activation API route checks for apiFormat ───
  const actStatusRes = createMockRes()
  const handledStatus = await handleActivationRoutes(
    createMockReq('GET'),
    actStatusRes,
    new URL('http://127.0.0.1/activation-status'),
  )
  assert.equal(handledStatus, true)
  assert.equal(actStatusRes.statusCode, 200)
  assert.equal(JSON.parse(actStatusRes.body).apiFormat, 'chat-completions')

  const postBadFormatRes = createMockRes()
  await handleSettingsRoutes(
    createMockReq('POST', { apiFormat: 'invalid-format' }),
    postBadFormatRes,
    new URL('http://127.0.0.1/settings/api-format'),
  )
  assert.equal(postBadFormatRes.statusCode, 400)

  const postFormatRes = createMockRes()
  await handleSettingsRoutes(
    createMockReq('POST', { apiFormat: 'responses' }),
    postFormatRes,
    new URL('http://127.0.0.1/settings/api-format'),
  )
  assert.equal(postFormatRes.statusCode, 200)
  assert.equal(JSON.parse(postFormatRes.body).apiFormat, 'responses')
  assert.equal(getActivationStatus().apiFormat, 'responses')

  const postModelFormatRes = createMockRes()
  await handleSettingsRoutes(
    createMockReq('POST', { apiFormat: 'chat-completions' }),
    postModelFormatRes,
    new URL('http://127.0.0.1/settings/model'),
  )
  assert.equal(postModelFormatRes.statusCode, 200)
  assert.equal(JSON.parse(postModelFormatRes.body).apiFormat, 'chat-completions')
  assert.equal(getActivationStatus().apiFormat, 'chat-completions')

  // Verify activation & config persistence with apiFormat against local mock server
  capturedRequests.length = 0
  currentHandler = async (_entry, _req, res) => {
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({
      id: 'chatcmpl_ping',
      object: 'chat.completion',
      choices: [{ index: 0, message: { role: 'assistant', content: 'hello' }, finish_reason: 'stop' }],
    }))
  }
  const actInfo = await activate({
    provider: 'custom',
    baseURL: mockBaseURL,
    model: 'local-chat-model',
    apiKey: 'mock-key',
    apiFormat: 'chat-completions',
  })
  assert.equal(actInfo.apiFormat, 'chat-completions')
  assert.equal(capturedRequests[0].url, '/v1/chat/completions')
  assert.equal(getProviderSummaries().custom.apiFormat, 'chat-completions')
  assert.equal(getActivationStatus().apiFormat, 'chat-completions')

  // Verify backward-compatible default when a stored provider file lacks apiFormat
  const legacyCustomFile = path.join(tmpUserDir, 'llm', 'custom.json')
  const savedCustom = JSON.parse(fs.readFileSync(legacyCustomFile, 'utf-8'))
  delete savedCustom.apiFormat
  fs.writeFileSync(legacyCustomFile, JSON.stringify(savedCustom, null, 2), 'utf-8')
  const switched = switchProviderConfig({ provider: 'custom' })
  assert.equal(switched.apiFormat, 'responses', 'missing apiFormat in legacy record defaults to responses')

  const updatedSettings = await saveLLMSettings({
    provider: 'custom',
    baseURL: mockBaseURL,
    model: 'local-chat-model-v2',
    apiKey: 'mock-key',
    apiFormat: 'chat-completions',
  })
  assert.equal(updatedSettings.apiFormat, 'chat-completions')
  assert.equal(JSON.parse(fs.readFileSync(legacyCustomFile, 'utf-8')).apiFormat, 'chat-completions')
  console.log('PASS Case 6: config, persistence, and settings/activation routes handle apiFormat')

  console.log('\nAll Chat Completions tests passed (6/6 cases).')
} finally {
  await new Promise(resolve => server.close(resolve))
  try { fs.rmSync(tmpUserDir, { recursive: true, force: true }) } catch {}
}
