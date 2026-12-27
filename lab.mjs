// Local Node telemetry for a single Grid904 research task. See lab.md.
import { AsyncLocalStorage } from 'node:async_hooks'
import { performance } from 'node:perf_hooks'
import { arch, type } from 'node:os'

const sensitive = /(?:@[a-z0-9.-]+\.[a-z]{2,}\b|:\/\/|www\.|g904_|\b(?:bearer|password|mnemonic|secret|authorization|api[ _-]?key|private[ _-]?key|chain[ _-]?of[ _-]?thought|raw[ _-]?thoughts?)\b|(?:sk[-_](?:proj-|ant-|live_|test_|[a-z0-9_-]{12})|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza)|[a-f0-9]{32,}|eyJ[a-z0-9_-]{8,}\.[a-z0-9_-]+\.)/i

export function label(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9.:/_()@+, -]{1,80}$/.test(value)
      || !/[A-Za-z0-9]/.test(value) || value.trim() !== value || sensitive.test(value)) {
    throw new TypeError('Use a short, public technical label')
  }
  return value
}

function count(value, limit = 1_000_000_000) {
  return Number.isSafeInteger(value) && value >= 0 && value <= limit ? value : null
}

function read(source, field) {
  // Only known usage fields. A malformed optional getter must not trigger a retry.
  try { return source?.[field] } catch { return undefined }
}

export function usage(span, response, modelLabel = label, warnings) {
  const model = read(response, 'model')
  if (model != null) {
    try { span.name = modelLabel(model) } catch { warnings?.add('model_alias_retained') }
  }
  const metrics = read(response, 'usage')
  // Ranked integrations may expose already-normalized totals. Read only
  // explicit counters from one representation. Preserve unknowns as null.
  if (warnings) {
    if (metrics == null) {
      const metadata = read(response, 'usage_metadata')
      if (metadata != null) {
        span.inputTokens = count(read(metadata, 'input_tokens'))
        span.outputTokens = count(read(metadata, 'output_tokens'))
        span.cachedTokens = count(read(read(metadata, 'input_token_details'), 'cache_read'))
        span.reasoningTokens = count(read(read(metadata, 'output_token_details'), 'reasoning'))
        return 0
      }
    } else if (read(metrics, 'inputTokens') != null || read(metrics, 'outputTokens') != null) {
      span.inputTokens = count(read(metrics, 'inputTokens'))
      span.outputTokens = count(read(metrics, 'outputTokens'))
      span.cachedTokens = count(read(metrics, 'cachedInputTokens') ??
        read(read(metrics, 'inputTokenDetails'), 'cacheReadTokens'))
      span.reasoningTokens = count(read(metrics, 'reasoningTokens') ??
        read(read(metrics, 'outputTokenDetails'), 'reasoningTokens'))
      return 0
    }
  }
  const [input, output] = read(metrics, 'prompt_tokens') != null
    ? ['prompt_tokens', 'completion_tokens'] : ['input_tokens', 'output_tokens']
  span.inputTokens = count(read(metrics, input))
  span.outputTokens = count(read(metrics, output))
  span.reasoningTokens = count(read(read(metrics, output + '_details'), 'reasoning_tokens'))
  span.cachedTokens = count(read(read(metrics, input + '_details'), 'cached_tokens'))
  const hit = read(metrics, 'cache_read_input_tokens')
  const write = read(metrics, 'cache_creation_input_tokens')
  if (hit != null || write != null || (span.provider.toLowerCase() === 'anthropic' && !(warnings && input === 'prompt_tokens'))) {
    // Anthropic excludes both cache reads and writes from input_tokens.
    span.cachedTokens = count(hit)
    const parts = [span.inputTokens, count(hit), count(write)]
    span.inputTokens = parts.includes(null) ? null : count(parts.reduce((a, b) => a + b))
    if (span.inputTokens === null && warnings) {
      warnings.add('anthropic_input_incomplete')
      return parts.reduce((sum, n) => n === null ? sum : sum + n, 0)
    }
  }
  return 0
}

const active = new AsyncLocalStorage()

export class Lab {
  #framework
  #infra
  #runtime
  #started
  #origin
  #spans = []
  #orphan = false

  constructor(framework, infra = [type(), arch()].join(' ')) {
    this.#framework = label(framework)
    this.#infra = label(infra)
    this.#runtime = label('Node ' + process.versions.node)
    this.#started = new Date().toISOString()
    this.#origin = performance.now()
  }

  #ms() {
    return Math.floor(performance.now() - this.#origin)
  }

  get _limit() { return 64 }
  get _size() { return this.#spans.length }
  _overflow() { throw new RangeError('A run can contain at most 64 spans') }
  _capture(span, result) { usage(span, result) }

  async #call(kind, provider, name, fn, options = {}) {
    if (typeof fn !== 'function') throw new TypeError('Pass a callback')
    if (this.#spans.length >= this._limit) return this._overflow(fn)
    const context = active.getStore()
    const parent = context?.lab === this ? context.span : null
    if (parent && parent.status !== null) throw new Error('Parent span already closed')
    const { version = 'unspecified', round = parent?.round ?? 1, attempt = 1, costMicros = null } = options
    if (!count(round, 64) || !count(attempt, 64)) {
      throw new RangeError('round and attempt must be integers from 1 to 64')
    }
    if (costMicros !== null && (count(costMicros, 1_000_000_000_000) === null || !['model', 'tool'].includes(kind))) {
      throw new RangeError('Invalid cost in microdollars for this span')
    }
    const span = {
      id: this.#spans.length + 1, parent: parent?.id ?? null, kind,
      name: label(name), version: label(version), round, attempt,
      startMs: this.#ms(), durationMs: 0, status: null,
      provider: kind === 'model' ? label(provider) : null,
      inputTokens: null, outputTokens: null, cachedTokens: null, reasoningTokens: null, costMicros,
    }
    this.#spans.push(span)
    try {
      const result = await active.run({ lab: this, span }, fn)
      if (kind === 'model') this._capture(span, result)
      span.status = 'ok'
      return result
    } finally {
      span.durationMs = this.#ms() - span.startMs
      span.status ??= 'error'
      if (parent && parent.status !== null) this.#orphan = true
    }
  }

  model(provider, name, fn, options) {
    return this.#call('model', provider, name, fn, options)
  }

  tool(name, fn, options) {
    return this.#call('tool', null, name, fn, options)
  }

  skill(name, fn, options) {
    return this.#call('skill', null, name, fn, options)
  }

  agent(name, fn, options) {
    return this.#call('agent', null, name, fn, options)
  }

  report() {
    if (this.#orphan) throw new Error('A child ran past its parent. Await all calls within their parent')
    if (this.#spans.some(s => s.status === null)) throw new Error('Wait for every span to finish')
    return {
      sdk: 'node-lab-1', framework: this.#framework, infra: this.#infra, runtime: this.#runtime,
      startedAt: this.#started, elapsedMs: Math.max(1, this.#ms()),
      spans: this.#spans.map(s => ({ ...s })),
    }
  }
}
