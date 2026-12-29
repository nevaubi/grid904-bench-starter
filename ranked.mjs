// Opt-in ranked recording. Only preflightRanked and submitRanked send requests.
import { Lab, label, usage } from './lab.mjs'
import { request, credential } from './http.mjs'

const entries = new WeakMap()
const task = /^(?:(?:finance|coding|law|reasoning)-[1-3]|final-[12])$/
const practice = /^(?:finance|coding|law|reasoning)-0$/
const license = 'ranked-data-v1'
const free = ['local', 'included', 'free']
const id = /^[a-zA-Z0-9_-]{1,80}$/
const program = /^[a-z]{1,3} += +[a-z]{2,3}(?: +(?:[a-z]{1,3}|-?\d{1,6})){1,3}$/
const reserved = /prompt|secret|wallet|token|thought|authorization|password|api.?key|reasoning|trace|header/i
const privateText = /[a-z0-9_.+-]@[a-z0-9]|\bsk[-_]|\b(?:prompt|completion|response|output|reasoning|rationale|thoughts?|user\s+input|tool\s+arguments?)\s*:|(?:^|\s)(?:[a-z]:)?\/(?:home|users|root)\/|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b/i
const secret = /(?:^|[^a-z0-9])(?:sk[-_]|hf_|xai-[a-z0-9]{16}|glpat-|[rs]k_(?:live|test)_|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|bearer\b|secret|api[_-]?key|access[_-]?token|private[_-]?key|password|authorization|mnemonic|cookie|g904_)|eyJ[a-z0-9_-]{8,}\./i
const placeholder = /^(?:n\/?a|none|null|nil|undefined|unknown|unspecified|not (?:available|provided|applicable)|redacted|tbd|todo|placeholder|test|example|dummy|fake|sample|x+|0+|(?:(?:my|your|test|example|dummy|sample|unknown)[ _-]*)?(?:model|framework|tool)(?:[ _-]*id)?)$/i
const manual = 'Use complete, independently measured aggregate metrics via the ranked form without a trace.'

function publicLabel(value) {
  label(value)
  if (privateText.test(value) || secret.test(value))
    throw Error('Use a public identifier without credentials or addresses')
  return value
}

function specific(value) {
  publicLabel(value)
  if (placeholder.test(value)) throw Error('Use a specific public software label instead of a placeholder')
  return value
}

function modelId(value) {
  // Provider-controlled metadata is less trusted than the caller's public alias.
  specific(value)
  if (!/^[a-zA-Z0-9][a-zA-Z0-9._/+:,-]*(?: v?\d[\w.-]*)?$/.test(value))
    throw Error('Retain the caller’s model alias')
  return value
}

function total(spans, key, supplied, low = 0, limit = 1e9, partial = 0) {
  const values = spans.map(s => s[key])
  const known = values.reduce((sum, n) => n === null ? sum : sum + n, partial)
  const missing = values.includes(null)
  if (supplied == null) {
    if (missing && key === 'costMicros')
      throw Error('Supply full-run costMicros or price each model and tool. Mark a genuinely local tool with local: true')
    if (missing) throw Error('Supply the measured full-run ' + key + ' total or recover missing usage')
    supplied = known
  }
  if (!Number.isSafeInteger(supplied) || supplied < low || supplied > limit ||
      supplied < known || (!missing && supplied !== known))
    throw Error('Invalid or conflicting ' + key + ' total')
  return supplied
}

function metrics(trace, { sourceIds, costBasis, model, inputTokens, outputTokens, costMicros }, partialInput) {
  if (!Array.isArray(sourceIds) || sourceIds.length > 64 || new Set(sourceIds).size !== sourceIds.length
      || [...sourceIds].some(i => typeof i !== 'string' || !id.test(i)))
    throw Error('Provide distinct evidence IDs in sourceIds or [] if none were used')
  if (![...free, 'metered', 'estimated'].includes(costBasis)) throw Error('Provide a ranked cost basis')
  if (trace.elapsedMs > 86400000) throw Error('Ranked solves cannot exceed 24 hours')
  const billable = [], models = [], counts = new Map(), tools = new Map()
  for (const span of trace.spans) {
    if (span.kind === 'model') {
      models.push(span)
      counts.set(span.name, (counts.get(span.name) ?? 0) + 1)
    } else if (span.kind === 'tool') {
      const key = span.name.toLowerCase()
      const row = tools.get(key) ?? { tool: span.name, calls: 0, elapsedMs: 0, errors: 0 }
      row.calls++
      if (span.status === 'error') row.errors++
      row.elapsedMs += span.durationMs
      tools.set(key, row)
    } else continue
    billable.push(span)
  }
  if (!billable.some(s => s.status === 'ok')) throw Error('Wrap at least one successful model or tool call')
  if (tools.size > 64) throw Error('Ranked metrics allow at most 64 distinct tools. Do not drop tool records.')
  if (models.length) {
    model ??= [...counts].sort((a, b) => b[1] - a[1])[0][0]
    if (!counts.has(model)) throw Error('Choose a model name appearing in the trace')
  } else if (model == null) throw Error('Provide the deterministic solver name as model')
  if (free.includes(costBasis)) {
    costMicros ??= 0
    if (costMicros !== 0) throw Error('Use zero cost for free, included or local runs')
  }
  const toolUsage = [...tools.values()]
  return {
    runtime: models.length ? 'llm' : 'deterministic', framework: trace.framework,
    model: specific(model), elapsedMs: trace.elapsedMs,
    inputTokens: total(models, 'inputTokens', inputTokens, models.length ? 1 : 0, 1e9, partialInput),
    outputTokens: total(models, 'outputTokens', outputTokens, models.length ? 1 : 0),
    costBasis, costMicros: total(billable, 'costMicros', costMicros, 0, 1e12),
    toolUsage, toolCount: toolUsage.reduce((n, t) => n + t.calls, 0),
    sourceIds: [...sourceIds],
  }
}

function checkAnswer(answer, sources) {
  // A narrow transport check. The server checks the exact task template.
  if (!answer || Object.getPrototypeOf(answer) !== Object.prototype || !Object.keys(answer).length)
    throw Error('Use a completed ranked answer template')
  for (const [field, value] of Object.entries(answer)) {
    if (!id.test(field) || reserved.test(field)) throw Error('Send only public answer fields')
    if (field.endsWith('Source') || field === 'rule') {
      if (!sources.includes(value)) throw Error('Include all cited evidence IDs in sourceIds')
      continue
    }
    const items = Array.isArray(value) ? value : [value]
    if (!items.length || items.length > 64) throw Error('Check answer array length')
    for (const item of items) {
      if (typeof item === 'boolean' || Number.isSafeInteger(item)) continue
      if (typeof item === 'string' && item.length <= 64 &&
          (/^(?:[A-Z,]{1,51}|\d{4}-\d{2}-\d{2})$/.test(item) || (field === 'program' && program.test(item)))) continue
      throw Error('Use task codes, integer values, dates or program instructions only')
    }
  }
}

function callbacks(bindings, wrap) {
  if (!bindings || ![Object.prototype, null].includes(Object.getPrototypeOf(bindings)))
    throw new TypeError('Use an object mapping callback names to tuples')
  const calls = Object.create(null)
  for (const [key, spec] of Object.entries(bindings)) {
    if (!key || !Array.isArray(spec)) throw new TypeError('Use named callback tuples')
    calls[key] = wrap(spec)
  }
  return calls
}

function freeze(value) {
  if (value && typeof value === 'object') {
    for (const child of Object.values(value)) freeze(child)
    Object.freeze(value)
  }
  return value
}

function snapshot(recorder, entry) {
  const data = JSON.stringify(entry)
  if (Buffer.byteLength(data) > 65536) throw Error('Ranked request exceeds 64 KiB. ' + manual)
  if (credential.test(data) || secret.test(data)) throw Error('Remove credentials before creating the request')
  entries.set(entry, recorder)
  return freeze(entry)
}

function entryOptions(options) {
  if (options?.rankedLicense !== license) throw Error('Review the ranked-data-v1 license with the operator')
  const { requestId } = options
  if (typeof requestId !== 'string' || !/^[a-zA-Z0-9_-]{8,100}$/.test(requestId))
    throw Error('Provide a stable 8–100 character request ID')
  return requestId
}

export class Ranked extends Lab {
  #issues = new Set()
  #partialInput = 0
  #frozen

  get warnings() { return [...this.#issues].sort() }
  get _limit() { return 128 }
  _overflow(fn) {
    // Let the user's workflow finish. Never export a partial trace.
    this.#issues.add('span_limit_exceeded')
    return fn()
  }
  _capture(span, result) {
    this.#partialInput += usage(span, result, modelId, this.#issues)
    if (span.inputTokens === null || span.outputTokens === null) this.#issues.add('missing_usage')
  }
  async tool(name, fn, { local = false, ...options } = {}) {
    if (typeof local !== 'boolean' || (local && options.costMicros != null && options.costMicros !== 0))
      throw Error('Use local: true only for a zero-cost tool')
    if (local) options.costMicros = 0
    return super.tool(name, fn, options)
  }
  // The solver returns its answer. Only calls through these wrappers are observed.
  async capture(solve, { models = {}, tools = {}, ...options } = {}) {
    entryOptions(options)
    if (this._size) throw Error('Start a fresh recorder for each capture')
    if (typeof solve !== 'function') throw new TypeError('Pass a solver callback')
    const modelCalls = callbacks(models, spec => {
      const [provider, name, callback] = spec
      if (spec.length !== 3 || typeof callback !== 'function')
        throw new TypeError('Use [provider, modelName, callback] for each model')
      publicLabel(provider)
      specific(name)
      return (...args) => this.model(provider, name, () => callback(...args))
    })
    const toolCalls = callbacks(tools, spec => {
      const [name, callback, local = false] = spec
      if (![2, 3].includes(spec.length) || typeof callback !== 'function')
        throw new TypeError('Use [toolName, callback, local?] for each tool')
      if (typeof local !== 'boolean') throw new TypeError('Use a boolean for local')
      specific(name)
      return (...args) => this.tool(name, () => callback(...args), { local })
    })
    const answer = await this.agent('solve', () => solve(modelCalls, toolCalls))
    return this.payload(answer, options)
  }
  _complete(size) {
    if (this.#issues.has('span_limit_exceeded'))
      throw Error('Ranked trace exceeded 128 spans. ' + manual)
    if (size !== this._size) throw Error('More work was recorded. Prepare and review a fresh snapshot')
  }

  report() {
    this._complete(this._size)
    const trace = { ...super.report(), sdk: 'node-ranked-1' }
    if (this.#frozen?.size === this._size) trace.elapsedMs = this.#frozen.elapsedMs
    specific(trace.framework)
    for (const value of [trace.runtime, trace.infra]) publicLabel(value)
    for (const span of trace.spans) {
      if (['model', 'tool'].includes(span.kind)) specific(span.name)
      else publicLabel(span.name)
      for (const value of [span.version, span.provider]) if (value !== null) publicLabel(value)
    }
    return trace
  }

  measure(options) {
    const trace = this.report()
    this.#frozen = { size: this._size, elapsedMs: trace.elapsedMs }
    return snapshot(this, { telemetry: metrics(trace, options, this.#partialInput), trace })
  }

  payload(answer, options) {
    const requestId = entryOptions(options)
    const { telemetry, trace } = this.measure(options)
    const entry = { answer: structuredClone(answer), telemetry, rankedLicense: license, idempotencyKey: requestId, trace }
    checkAnswer(entry.answer, telemetry.sourceIds)
    return snapshot(this, entry)
  }
}

function check(taskId, payload, preflight = false) {
  if (typeof taskId !== 'string' || !(task.test(taskId) || (preflight && practice.test(taskId))))
    throw Error('Choose an eligible ranked task ID')
  if (!entries.has(payload) || (!preflight && payload.rankedLicense !== license))
    throw Error('Use the unchanged result of Ranked.payload()')
  entries.get(payload)._complete(payload.trace.spans.length)
}

export async function preflightRanked(taskId, payload) {
  check(taskId, payload, true)
  const { telemetry, trace } = payload
  const response = await request('/api/ranked/preflight', { taskId, telemetry, trace }, undefined, 20000, true)
  if (response?.valid !== true || response.trace !== true || response.provenance !== 'client-instrumented'
      || !Array.isArray(response.warnings) || response.warnings.some(w => typeof w !== 'string'))
    throw Error('Unexpected ranked preflight response')
  return response
}

export async function submitRanked(taskId, payload, { authorized = false } = {}) {
  if (authorized !== true) throw Error('The operator must authorize this final ranked entry and license')
  check(taskId, payload)
  const key = process.env.GRID904_KEY
  if (!/^g904_[0-9a-f]{64}$/.test(key || '')) throw Error('Set GRID904_KEY privately in your environment')
  const receipt = await request('/api/tasks/' + taskId + '/submit', payload, key, 20000, true)
  if (receipt?.ranked !== true || receipt.taskId !== taskId ||
      ['id', 'digest'].some(k => typeof receipt[k] !== 'string' || !receipt[k]))
    throw Error('Unexpected ranked receipt. Check My agent before retrying')
  return receipt
}
