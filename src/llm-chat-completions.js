// OpenAI Chat Completions wire-format helpers for ArkBrain-Agent.
//
// Keeps ArkBrain's upper tool loop provider-neutral by converting internal
// messages and tool outputs into Chat Completions request bodies, assembling
// streamed SSE deltas (text, reasoning, and indexed tool_calls), and returning
// results isomorphic to the Responses path.

export const DEFAULT_LLM_API_FORMAT = 'responses'
export const LLM_API_FORMATS = Object.freeze(['responses', 'chat-completions'])

/**
 * Normalize an LLM API format identifier.
 * Missing/empty values fall back to `fallback`; explicit invalid values
 * throw when `strict` is true or fall back otherwise.
 */
export function normalizeApiFormat(value, { fallback = DEFAULT_LLM_API_FORMAT, strict = false } = {}) {
  if (value === undefined || value === null || value === '') {
    return fallback
  }
  const normalized = String(value).trim().toLowerCase()
  if (LLM_API_FORMATS.includes(normalized)) {
    return normalized
  }
  if (strict) {
    throw new Error(`Unsupported LLM API format: ${String(value)}. Expected one of: ${LLM_API_FORMATS.join(', ')}`)
  }
  return fallback
}

function cloneValue(value) {
  if (value === null || typeof value !== 'object') return value
  if (typeof structuredClone === 'function') {
    try { return structuredClone(value) } catch {}
  }
  return JSON.parse(JSON.stringify(value))
}

function asText(value) {
  if (typeof value === 'string') return value
  if (!Array.isArray(value)) return value == null ? '' : String(value)
  return value
    .map(part => (typeof part === 'string' ? part : (part?.text || part?.content || '')))
    .filter(Boolean)
    .join('')
}

function serializeToolArguments(rawArgs) {
  if (typeof rawArgs === 'string') return rawArgs
  if (rawArgs === undefined || rawArgs === null) return '{}'
  return JSON.stringify(rawArgs)
}

function normalizeToolCallEntry(tc) {
  const fnName = tc?.function?.name ?? tc?.name ?? ''
  const fnArgs = tc?.function?.arguments ?? tc?.arguments
  return {
    id: String(tc?.id || tc?.call_id || ''),
    type: 'function',
    function: {
      name: String(fnName),
      arguments: serializeToolArguments(fnArgs),
    },
  }
}

/**
 * Convert ArkBrain internal messages and tool loop entries into OpenAI Chat
 * Completions `messages` payloads.
 */
export function toChatCompletionsMessages(messages = []) {
  const result = []
  for (const original of Array.isArray(messages) ? messages : []) {
    if (!original || typeof original !== 'object') continue

    if (original.role === 'tool') {
      if (!original.tool_call_id) {
        throw new Error('Chat Completions tool message is missing tool_call_id')
      }
      const toolMsg = {
        role: 'tool',
        tool_call_id: String(original.tool_call_id),
        content: asText(original.content),
      }
      if (original.name) toolMsg.name = original.name
      result.push(toolMsg)
      continue
    }

    if (original.type === 'function_call_output') {
      if (!original.call_id) {
        throw new Error('Chat Completions tool output is missing call_id')
      }
      result.push({
        role: 'tool',
        tool_call_id: String(original.call_id),
        content: String(original.output ?? ''),
      })
      continue
    }

    if (original.type === 'function_call') {
      const tc = {
        id: String(original.call_id || original.id || ''),
        type: 'function',
        function: {
          name: String(original.name || ''),
          arguments: serializeToolArguments(original.arguments),
        },
      }
      const prev = result[result.length - 1]
      if (prev && prev.role === 'assistant') {
        if (!Array.isArray(prev.tool_calls)) prev.tool_calls = []
        prev.tool_calls.push(tc)
      } else {
        result.push({
          role: 'assistant',
          content: null,
          tool_calls: [tc],
        })
      }
      continue
    }

    if (original.type === 'reasoning') {
      continue
    }

    if (original.type === 'message') {
      if (!['system', 'developer', 'user', 'assistant'].includes(original.role)) continue
      result.push({
        role: original.role,
        content: asText(original.content),
      })
      continue
    }

    if (!['system', 'developer', 'user', 'assistant'].includes(original.role)) continue

    if (original.role === 'assistant' && Array.isArray(original.tool_calls) && original.tool_calls.length > 0) {
      const message = {
        role: 'assistant',
        content: (original.content === undefined || original.content === null || original.content === '')
          ? null
          : cloneValue(original.content),
        tool_calls: original.tool_calls.map(normalizeToolCallEntry),
      }
      if (original.name) message.name = original.name
      if (typeof original.reasoning_content === 'string') {
        message.reasoning_content = original.reasoning_content
      }
      result.push(message)
      continue
    }

    const message = {
      role: original.role,
      content: original.content === undefined ? '' : cloneValue(original.content),
    }
    if (original.name) message.name = original.name
    if (original.role === 'assistant' && typeof original.reasoning_content === 'string') {
      message.reasoning_content = original.reasoning_content
    }
    result.push(message)
  }
  return result
}

/**
 * Filter and clone OpenAI function tool schemas for Chat Completions requests.
 */
export function toChatCompletionsTools(toolSchemas = []) {
  return (Array.isArray(toolSchemas) ? toolSchemas : [])
    .filter(schema => schema?.type === 'function' && schema.function?.name)
    .map(schema => cloneValue(schema))
}

/**
 * Map ArkBrain tool execution results `{ id, result }` to Chat Completions `role: 'tool'` messages.
 */
export function buildToolResultMessages(toolResults = []) {
  return (Array.isArray(toolResults) ? toolResults : []).map(tr => ({
    role: 'tool',
    tool_call_id: String(tr.id),
    content: String(tr.result),
  }))
}

/**
 * Build an OpenAI Chat Completions API request payload.
 * Accepts `thinking` for signature parity with `buildResponsesRequest` without
 * emitting nonstandard gateway-specific fields.
 */
export function buildChatCompletionsRequest({
  provider = '',
  model,
  messages = [],
  toolSchemas = [],
  temperature,
  topP,
  maxTokens,
  thinking: _thinking = true,
  omitSampling = false,
  stream = true,
} = {}) {
  const request = {
    model,
    messages: toChatCompletionsMessages(messages),
    stream,
  }

  const isOpenAI = String(provider || '').toLowerCase() === 'openai'
  if (!omitSampling && typeof temperature === 'number') request.temperature = temperature
  if (!omitSampling && typeof topP === 'number' && topP > 0) request.top_p = topP
  if (Number.isFinite(maxTokens) && maxTokens > 0) {
    request[isOpenAI ? 'max_completion_tokens' : 'max_tokens'] = maxTokens
  }
  if (isOpenAI) {
    request.store = false
    if (stream) request.stream_options = { include_usage: true }
  }

  const tools = toChatCompletionsTools(toolSchemas)
  if (tools.length > 0) {
    request.tools = tools
    request.tool_choice = 'auto'
  }
  return request
}

function normalizeUsage(usage = {}) {
  const inputTokens = Number(usage.prompt_tokens) || 0
  const outputTokens = Number(usage.completion_tokens) || 0
  return {
    totalTokens: Number(usage.total_tokens) || inputTokens + outputTokens,
    inputTokens,
    outputTokens,
    cachedTokens: Number(usage.prompt_tokens_details?.cached_tokens ?? usage.prompt_cache_hit_tokens) || 0,
    reasoningTokens: Number(usage.completion_tokens_details?.reasoning_tokens) || 0,
  }
}

/**
 * Build replayable assistant history entries from an accumulated Chat Completions turn.
 */
export function buildChatCompletionsOutputItems({
  content = '',
  toolCalls = [],
  reasoningContent = '',
  hasReasoningContent = false,
} = {}) {
  const calls = Array.isArray(toolCalls) ? toolCalls : []
  if (!content && calls.length === 0 && !hasReasoningContent) return []
  const entry = {
    role: 'assistant',
    content: content || (calls.length > 0 ? null : ''),
  }
  if (calls.length > 0) {
    entry.tool_calls = calls.map(call => ({
      id: call.id,
      type: 'function',
      function: {
        name: call.name,
        arguments: call.arguments,
      },
    }))
  }
  if (hasReasoningContent) {
    entry.reasoning_content = reasoningContent
  }
  return [entry]
}

/**
 * Create a streaming delta accumulator for OpenAI Chat Completions SSE chunks.
 */
export function createChatCompletionsAccumulator({
  onTextDelta,
  onReasoningDelta,
  onFunctionCallStarted,
  onFunctionArgumentsDelta,
} = {}) {
  let content = ''
  let reasoningContent = ''
  let hasReasoningContent = false
  let finishReason = null
  let streamError = null
  let usage = {}
  const calls = new Map()
  const startedCalls = new Set()

  const consume = (chunk = {}) => {
    if (chunk?.usage) usage = cloneValue(chunk.usage)
    if (chunk?.error) {
      streamError = cloneValue(chunk.error)
      return
    }

    const choice = Array.isArray(chunk?.choices)
      ? (chunk.choices.find(c => (c?.index ?? 0) === 0) || null)
      : null
    if (!choice) return

    const delta = choice.delta || {}
    for (const text of [delta.content, delta.refusal]) {
      if (typeof text === 'string' && text) {
        content += text
        onTextDelta?.(text, chunk)
      }
    }

    const reasoningDelta = typeof delta.reasoning_content === 'string'
      ? delta.reasoning_content
      : (typeof delta.reasoning === 'string' ? delta.reasoning : undefined)
    if (reasoningDelta !== undefined) {
      hasReasoningContent = true
      if (reasoningDelta) {
        reasoningContent += reasoningDelta
        onReasoningDelta?.(reasoningDelta, chunk)
      }
    }

    for (const fragment of Array.isArray(delta.tool_calls) ? delta.tool_calls : []) {
      const index = fragment?.index
      if (!Number.isInteger(index) || index < 0) {
        streamError = { message: 'Tool call delta is missing a valid index' }
        continue
      }
      if (fragment.type && fragment.type !== 'function') {
        streamError = { message: `Unsupported tool call type: ${fragment.type}` }
        continue
      }
      const call = calls.get(index) || {
        id: '',
        itemId: `chat_tool_${index}`,
        name: '',
        arguments: '',
        outputIndex: index,
      }
      if (typeof fragment.id === 'string') call.id += fragment.id
      if (typeof fragment.function?.name === 'string') call.name += fragment.function.name
      const argDelta = typeof fragment.function?.arguments === 'string' ? fragment.function.arguments : ''
      call.arguments += argDelta
      calls.set(index, call)

      if (call.name && !startedCalls.has(index)) {
        startedCalls.add(index)
        onFunctionCallStarted?.({ ...call }, chunk)
      }
      if (argDelta) {
        onFunctionArgumentsDelta?.({ ...call }, argDelta, chunk)
      }
    }

    if (choice.finish_reason != null && choice.finish_reason !== '') {
      finishReason = choice.finish_reason
    }
  }

  const result = () => {
    const toolCalls = [...calls.values()]
      .sort((a, b) => a.outputIndex - b.outputIndex)
      .map(call => ({ ...call }))

    let status = 'pending'
    let error = streamError

    if (finishReason === 'length' || finishReason === 'content_filter') {
      status = 'incomplete'
    } else if (finishReason === 'stop' || finishReason === 'tool_calls') {
      status = 'completed'
    } else if (finishReason != null) {
      error ||= { message: `Unsupported finish_reason: ${finishReason}` }
    }

    if (status === 'completed' && (
      toolCalls.some(call => !call.id || !call.name)
      || new Set(toolCalls.map(call => call.id)).size !== toolCalls.length
      || (finishReason === 'tool_calls' && toolCalls.length === 0)
    )) {
      error ||= { message: 'Chat Completions returned incomplete or invalid tool call metadata' }
    }

    if (status === 'completed' && !error) {
      for (const call of toolCalls) {
        // Never allow malformed JSON arguments to silently fall back to `{}`
        // and execute an unintended default tool invocation.
        let parsedArgs
        try { parsedArgs = JSON.parse(call.arguments) } catch {}
        if (!parsedArgs || typeof parsedArgs !== 'object' || Array.isArray(parsedArgs)) {
          error = { message: `Tool call ${call.id} arguments must be a valid JSON object` }
          break
        }
      }
    }

    if (error) status = 'failed'

    const outputItems = buildChatCompletionsOutputItems({
      content,
      toolCalls,
      reasoningContent,
      hasReasoningContent,
    })

    const terminalType = status === 'completed'
      ? 'chat.completed'
      : (status === 'incomplete' ? 'chat.incomplete' : (status === 'failed' ? 'chat.failed' : ''))

    return {
      content,
      commentaryContent: '',
      reasoningContent,
      toolCalls,
      outputItems,
      status,
      finishReason,
      terminalType,
      error,
      usage: normalizeUsage(usage),
    }
  }

  return { consume, result }
}

/**
 * Convert a parsed Chat Completions stream result into an Error when incomplete,
 * failed, or missing a terminal `finish_reason`. Returns null when completed.
 */
export function chatCompletionsStreamError(parsed) {
  if (parsed?.status === 'completed') return null
  const hadContent = Boolean(parsed?.content || parsed?.reasoningContent || parsed?.toolCalls?.length)
  if (parsed?.status === 'incomplete') {
    const reason = parsed.finishReason || 'unknown reason'
    const error = new Error(`Chat Completions output incomplete: ${reason}`)
    error.code = 'ECHATCOMPLETIONSINCOMPLETE'
    error.finishReason = parsed.finishReason || ''
    error.hadContent = hadContent
    return error
  }
  if (parsed?.status === 'failed') {
    const detail = parsed.error
    const message = detail?.message || detail?.code || 'unknown provider failure'
    const error = new Error(`Chat Completions failed: ${message}`)
    error.code = detail?.code || 'ECHATCOMPLETIONSFAILED'
    if (typeof detail?.status === 'number') error.status = detail.status
    error.hadContent = hadContent
    return error
  }
  const error = new Error('Chat Completions stream ended without a terminal finish_reason')
  error.code = 'ECHATCOMPLETIONSSTREAM'
  error.hadContent = hadContent
  return error
}

/**
 * Classify transient errors (5xx, 408, network faults, Chat Completions incomplete/dropped streams)
 * with semantics aligned to `src/llm.js`.
 */
export function isTransientError(err) {
  if (!err) return false
  const status = err.status ?? err.response?.status
  if (status && status >= 500 && status < 600) return true
  if (status === 408) return true
  const code = err.code || err.cause?.code
  if (code === 'ERESPONSESTREAM' && !err.aborted) return true
  if (code === 'ERESPONSEINCOMPLETE' && !err.aborted) return true
  if (code === 'ECHATCOMPLETIONSSTREAM' && !err.aborted) return true
  if (code === 'ECHATCOMPLETIONSINCOMPLETE' && !err.aborted && err.finishReason !== 'content_filter') return true
  if (code && ['ECONNRESET', 'ECONNREFUSED', 'ETIMEDOUT', 'EAI_AGAIN', 'ENOTFOUND', 'EPIPE'].includes(code)) return true
  const msg = err.message || ''
  if (!err.hadContent && /stream ended without a terminal (response event|finish_reason)/i.test(msg)) return true
  return /timeout|timed out|socket hang up|fetch failed|network error|upstream/i.test(msg)
}

/**
 * Classify authentication errors (401 / invalid key) aligned with `src/llm.js`.
 */
export function isAuthenticationError(err) {
  if (!err) return false
  const status = err.status ?? err.response?.status
  const msg = err.message || ''
  return status === 401 || /unauthoriz|invalid.*api.*key|authentication/i.test(msg)
}
