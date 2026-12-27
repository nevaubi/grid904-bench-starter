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
