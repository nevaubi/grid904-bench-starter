import test from 'node:test'
import assert from 'node:assert/strict'
import { Ranked, preflightRanked, submitRanked } from '../ranked.mjs'

const answer = { program: ['out = mov 0'] }
const task = 'coding-1'
const opts = { sourceIds: ['ops'], requestId: 'review-123', costBasis: 'included', rankedLicense: 'ranked-data-v1' }
const key = 'g904_' + '1'.repeat(64)
const receipt = { taskId: task, ranked: true, id: 'receipt', digest: 'digest', blind: true, score: null }
const probe = { valid: true, trace: true, provenance: 'client-instrumented', warnings: ['fast_run'] }
const model = () => ({ model: 'alpha-2', text: 'omit response',
  usage: { input_tokens: 9, output_tokens: 4, output_tokens_details: { reasoning_tokens: 2 } } })
const other = () => ({ usage: { prompt_tokens: 7, completion_tokens: 3 } })
const fail = () => { throw Error('omit exception') }
const auth = { authorized: true }
const entry = async () => {
  const run = new Ranked('runner 2')
  await run.model('first', 'alpha', model)
  return run.payload(answer, opts)
}

test.beforeEach(() => { process.env.GRID904_KEY = key })
test.afterEach(() => { delete process.env.GRID904_KEY })

test('nested retries, concurrent models and mixed teams keep metadata only', async () => {
  const run = new Ranked('runner 2', 'worker pool')
  await run.agent('lead', () => run.skill('solve', async () => {
    await assert.rejects(run.tool('Lookup', fail, { costMicros: 0 }))
    await run.tool('lookup', () => 'omit private result', { attempt: 2, costMicros: 2 })
    await Promise.all([run.model('first', 'alpha', model, { costMicros: 8 }),
      run.model('second', 'beta', other, { costMicros: 5 })])
  }), { round: 3 })
  const options = { ...opts, costBasis: 'metered' }
  const body = run.payload(answer, options)
  assert.deepEqual(Object.keys(body).sort(), ['answer', 'idempotencyKey', 'rankedLicense', 'telemetry', 'trace'])
  assert.doesNotMatch(JSON.stringify(body), /omit/)
  const { trace } = body
  assert.deepEqual(Object.keys(trace).sort(), ['elapsedMs', 'framework', 'infra', 'runtime', 'sdk', 'spans', 'startedAt'])
  assert.equal(trace.sdk, 'node-ranked-1')
  const { spans } = trace
  assert.deepEqual(spans.map(s => s.parent), [null, 1, 2, 2, 2, 2])
  assert.deepEqual([spans[3].attempt, spans[3].round, spans[4].reasoningTokens], [2, 3, 2])
  assert.deepEqual(body.telemetry, { framework:'runner 2', runtime:'llm', model:'alpha-2',
    elapsedMs:trace.elapsedMs, inputTokens:16, outputTokens:7, costBasis:'metered', costMicros:15,
    sourceIds:['ops'], toolCount:2, toolUsage:[{ tool:'Lookup', calls:2, errors:1,
      elapsedMs:spans[2].durationMs + spans[3].durationMs }] })
  assert.equal(run.payload(answer, { ...options, model: 'beta' }).telemetry.model, 'beta')
  assert.throws(() => run.payload(answer, { ...options, model: 'other' }))
  await run.model('second', 'beta', other, { costMicros: 2 })
  assert.equal(run.payload(answer, options).telemetry.model, 'beta')
  assert.equal(body.trace.spans.length, 6)
})

test('failed requests keep unknowns, aggregate overrides cannot contradict measurements', async () => {
  const run = new Ranked('runner 2')
  await assert.rejects(run.model('first', 'alpha', fail))
  await run.model('first', 'alpha', model, { attempt: 2, costMicros: 7 })
  const pack = fields => run.payload(answer, { ...opts, costBasis: 'metered', ...fields })
  for (const fields of [{}, { inputTokens:9 }, { outputTokens:4 }, { inputTokens:8, outputTokens:4 },
    { inputTokens:9, outputTokens:4, costMicros:6 }, { inputTokens:9, outputTokens:4, costMicros:true }])
    assert.throws(() => pack(fields))
  const body = pack({ inputTokens:11, outputTokens:4, costMicros:7 })
  assert.equal(body.telemetry.inputTokens, 11)
  assert.equal(body.trace.spans[0].inputTokens, null)
  assert.equal(body.trace.spans[0].costMicros, null)
  assert.equal(body.trace.spans[1].cachedTokens, null)
})

test('deterministic runs require a solver name and successful wrapped work', async () => {
  const run = new Ranked('runner 2')
  const options = { ...opts, costBasis: 'local', model: 'solver 1' }
  assert.throws(() => run.payload(answer, options))
  await run.tool('enumerate', () => 42)
  assert.throws(() => run.payload(answer, opts))
  const t = run.payload(answer, options).telemetry
  assert.deepEqual([t.runtime, t.inputTokens, t.outputTokens, t.costMicros], ['deterministic', 0, 0, 0])
  assert.throws(() => run.payload(answer, { ...options, inputTokens: 1 }))
})

test('reject missing license, counter conflicts, invalid references and private answers', async () => {
  for (const infra of ['/home/operator', 'prompt: omitted', '192.168.0.1', 'c:/Users/demo']) {
    const unsafe = new Ranked('runner 2', infra)
    await unsafe.model('first', 'alpha', model)
    assert.throws(() => unsafe.report())
  }
  const run = new Ranked('runner 2')
  await run.model('first', 'alpha', model, { costMicros:0 })
  for (const fields of [{ rankedLicense:true }, { inputTokens:10 }, { outputTokens:5 },
    { costMicros:1 }, { sourceIds:['ops','ops'] }, { requestId:'bad' },
    { sourceIds:[key] }, { costBasis:'unknown' }, { sourceIds:['private@example.org'] }])
    assert.throws(() => run.payload(answer, { ...opts, ...fields }))
  for (const bad of [{ rule:'R1' }, { prompt:1 }, { program:[key] }, { output:'omit text' },
    { result:{ nested:0 } }, { result:null }, {}]) assert.throws(() => run.payload(bad, opts))
})

test('practice preflight accepts measurements without a license, submission cannot', async t => {
  const run = new Ranked('runner 2')
  await run.model('first', 'alpha', model)
  const measures = run.measure({ sourceIds: [], costBasis: 'included' })
  assert.deepEqual(Object.keys(measures).sort(), ['telemetry', 'trace'])
  const req = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.headers['X-Bench-Key'], undefined)
    assert.deepEqual(JSON.parse(options.body), { taskId:'coding-0', ...measures })
    return Response.json(probe)
  })
  assert.deepEqual(await preflightRanked('coding-0', measures), probe)
  await assert.rejects(submitRanked(task, measures, auth))
  assert.equal(req.mock.callCount(), 1)
})

test('anonymous preflight excludes answer and key, authorized retry preserves bytes', async t => {
  const req = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.redirect, 'error')
    assert.equal(options.method, 'POST')
    if (url === 'https://bench.grid904.com/api/ranked/preflight?ref=starter-node') {
      assert.equal(options.headers['X-Bench-Key'], undefined)
      assert.deepEqual(JSON.parse(options.body), { taskId:task, telemetry:body.telemetry, trace:body.trace })
      return Response.json(probe)
    }
    assert.equal(url, 'https://bench.grid904.com/api/tasks/coding-1/submit?ref=starter-node')
    assert.equal(options.headers['X-Bench-Key'], key)
    assert.equal(options.body, JSON.stringify(body))
    return Response.json(receipt)
  })
  const body = await entry()
  assert.equal(req.mock.callCount(), 0)
  assert.deepEqual(await preflightRanked(task, body), probe)
  for (let i = 0; i < 2; i++) assert.deepEqual(await submitRanked(task, body, auth), receipt)
  assert.equal(req.mock.callCount(), 3)
})

test('no authority, unsafe ID or changed payload blocks network access', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => { throw Error('unreachable') })
  const body = await entry()
  for (const authorized of [1, undefined, false, 'true']) await assert.rejects(submitRanked(task, body, { authorized }))
  for (const id of ['coding-0', 'final-3', '../coding-1', 'coding-1?x']) await assert.rejects(submitRanked(id, body, auth))
  assert.throws(() => { body.trace.spans[0].prompt = 'omit' })
  await assert.rejects(submitRanked(task, { ...body }, auth))
  await assert.rejects(preflightRanked(task, { ...body }))
  delete process.env.GRID904_KEY
  await assert.rejects(submitRanked(task, body, auth))
  assert.equal(req.mock.callCount(), 0)
})

test('unexpected responses and rate limits never trigger an automatic retry', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => Response.json({}))
  const body = await entry()
  await assert.rejects(preflightRanked(task, body), /preflight/)
  await assert.rejects(submitRanked(task, body, auth), /receipt/)
  req.mock.mockImplementation(async () => new Response('', { status: 429 }))
  await assert.rejects(submitRanked(task, body, auth), /429/)
  assert.equal(req.mock.callCount(), 3)
})

test('128 spans fit, later calls still execute and block incomplete exports', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => { throw Error('unreachable') })
  const run = new Ranked('runner 2')
  for (let i = 0; i < 128; i++) await run.tool('lookup', () => i, { local:true })
  const body = run.payload(answer, { ...opts, model:'enumerator 1' })
  assert.equal(body.telemetry.toolCount, 128)
  assert.equal(body.trace.spans.at(-1).id, 128)
  assert.deepEqual(await run.model('first', 'alpha', async () => model()), model())
  await assert.rejects(run.tool('lookup', fail), /omit exception/)
  assert.deepEqual(run.warnings, ['span_limit_exceeded'])
  assert.throws(() => run.report(), /128 spans.*aggregate/)
  assert.throws(() => run.payload(answer, opts), /128 spans/)
  await assert.rejects(preflightRanked(task, body), /128 spans/)
  await assert.rejects(submitRanked(task, body, auth), /128 spans/)
  assert.equal(req.mock.callCount(), 0)
})

test('large bodies and too many distinct tools never get silently shortened', async () => {
  const run = new Ranked('runner 2')
  for (let i = 0; i < 128; i++) {
    await run.model('p'.repeat(80), 'm'.repeat(80), () => ({ usage:{ input_tokens:1, output_tokens:1 } }),
      { version:'v'.repeat(80) })
  }
  const sourceIds = Array.from({ length:64 }, (_, i) => 'source' + i + 's'.repeat(70))
  assert.throws(() => run.payload(answer, { ...opts, sourceIds }), /64 KiB/)
  const other = new Ranked('runner 2')
  for (let i = 0; i < 65; i++) await other.tool('lookup-' + i, () => 1)
  assert.throws(() => other.payload(answer, { ...opts, model:'enumerator 1' }), /64 distinct/)
})

test('elapsed time freezes across review until new work invalidates the prior snapshot', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => { throw Error('unreachable') })
  const run = new Ranked('runner 2')
  await run.model('first', 'alpha', model)
  const brief = run.measure(opts)
  await new Promise(resolve => setTimeout(resolve, 15))
  const body = run.payload(answer, opts)
  assert.deepEqual(body.trace, brief.trace)
  assert.deepEqual(body.telemetry, brief.telemetry)
  await run.tool('lookup', () => 42)
  assert.ok(run.payload(answer, opts).telemetry.elapsedMs > body.telemetry.elapsedMs)
  await assert.rejects(preflightRanked(task, body), /More work/)
  assert.equal(req.mock.callCount(), 0)
})

test('partial Anthropic cache counts retain null and enforce known lower bounds', async () => {
  for (const raw of [{}, { cache_read_input_tokens:3 }, { cache_creation_input_tokens:4 }]) {
    const run = new Ranked('runner 2')
    await run.model('anthropic', 'alpha', () => ({ usage:{ input_tokens:9, output_tokens:4, ...raw } }))
    await run.model('first', 'alpha', model)
    assert.ok(run.warnings.includes('anthropic_input_incomplete'))
    assert.throws(() => run.payload(answer, opts), /inputTokens/)
    const inputTokens = 17 + (Object.values(raw)[0] ?? 0)
    assert.throws(() => run.payload(answer, { ...opts, inputTokens }), /inputTokens/)
    const body = run.payload(answer, { ...opts, inputTokens:35 })
    assert.equal(body.telemetry.inputTokens, 35)
    assert.equal(body.trace.spans[0].inputTokens, null)
    assert.equal(body.trace.warnings, undefined)
  }
})

test('inclusive usage, known local tool cost and unpriced tool overrides', async () => {
  const run = new Ranked('runner 2')
  await run.model('anthropic', 'alpha', () => ({ usage:{ inputTokens:12, outputTokens:5,
    inputTokenDetails:{ cacheReadTokens:7 }, outputTokenDetails:{ reasoningTokens:3 } } }), { costMicros:30 })
  await run.model('anthropic', 'alpha', () => ({ usage_metadata:{ input_tokens:16, output_tokens:8,
    input_token_details:{ cache_read:2 }, output_token_details:{ reasoning:4 } } }), { costMicros:4 })
  await run.tool('normalize', () => 2, { local:true })
  const options = { ...opts, costBasis:'metered' }
  const first = run.payload(answer, options)
  const { inputTokens, outputTokens, costMicros } = first.telemetry
  assert.deepEqual([inputTokens, outputTokens, costMicros], [28, 13, 34])
  assert.deepEqual(first.trace.spans.slice(0, 2).map(s => [s.cachedTokens, s.reasoningTokens]), [[7, 3], [2, 4]])
  await assert.rejects(run.tool('bad', () => 1, { local:true, costMicros:1 }))
  await run.tool('remote', () => 9)
  assert.throws(() => run.payload(answer, options), /local: true/)
  const second = run.payload(answer, { ...options, costMicros:42 })
  assert.equal(second.trace.spans.at(-1).costMicros, null)
  assert.equal(second.telemetry.costMicros, 42)
})

test('untrusted provider labels retain alias and sensitive input labels fail', async () => {
  const run = new Ranked('runner 2')
  for (const unsafe of ['my-model', 'unknown', 'prompt: omitted', '/home/operator', 'hf_' + 'z'.repeat(20),
    'xai-' + 'a'.repeat(20), 'private account details', 'sk-abc']) {
    await run.model('first', 'alpha', () => ({ ...model(), model:unsafe }))
  }
  assert.deepEqual(run.report().spans.map(s => s.name), Array(8).fill('alpha'))
  assert.ok(run.warnings.includes('model_alias_retained'))
  for (const framework of ['your framework', 'unknown', 'hf_' + 'z'.repeat(20)])
    assert.throws(() => new Ranked(framework).report())
  assert.throws(() => run.payload(answer, { ...opts, requestId:'ghp_' + 'b'.repeat(20) }))
})
