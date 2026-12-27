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

function usage(span, response) {
  const model = read(response, 'model')
  if (model != null) {
    try { span.name = label(model) } catch { /* Keep the original public name. */ }
  }
  const metrics = read(response, 'usage')
  const [input, output] = read(metrics, 'prompt_tokens') != null
    ? ['prompt_tokens', 'completion_tokens'] : ['input_tokens', 'output_tokens']
  span.inputTokens = count(read(metrics, input))
  span.outputTokens = count(read(metrics, output))
  span.reasoningTokens = count(read(read(metrics, output + '_details'), 'reasoning_tokens'))
  span.cachedTokens = count(read(read(metrics, input + '_details'), 'cached_tokens'))
  const hit = read(metrics, 'cache_read_input_tokens')
  const write = read(metrics, 'cache_creation_input_tokens')
  if (hit != null || write != null || span.provider.toLowerCase() === 'anthropic') {
    // Anthropic excludes both cache reads and writes from input_tokens.
    span.cachedTokens = count(hit)
    const parts = [span.inputTokens, count(hit), count(write)]
    span.inputTokens = parts.includes(null) ? null : count(parts.reduce((a, b) => a + b))
  }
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

  async #call(kind, provider, name, fn, options = {}) {
    if (typeof fn !== 'function') throw new TypeError('Pass a callback')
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
    if (this.#spans.length >= 64) throw new RangeError('A run can contain at most 64 spans')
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
      if (kind === 'model') usage(span, result)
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
