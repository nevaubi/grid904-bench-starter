import test from 'node:test'
import assert from 'node:assert/strict'
import { Ranked } from '../ranked.mjs'

const options = {
  requestId: 'capture-123', rankedLicense: 'ranked-data-v1', sourceIds: ['ops'], costBasis: 'included',
}

test('capture does not start the solve with incomplete entry options', async () => {
  const abort = () => assert.fail('solver should not run')
  await assert.rejects(new Ranked('Pipeline').capture(abort, {}), /license/)
  await assert.rejects(new Ranked('Pipeline').capture(abort, { ...options, requestId: '' }), /request ID/)
})

test('capture records only called dependencies and builds the same local payload', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => assert.fail('unexpected upload'))
  const run = new Ranked('Pipeline')
  const seen = []
  function chat(text, limit) {
    seen.push([text, limit])
    return { model: 'public-v2', usage: { input_tokens: 8, output_tokens: 3 }, content: 'private completion' }
  }
  const entry = await run.capture(async (models, tools) => {
    const result = await models['private alias'](await tools.lookup('private argument'), 4)
    assert.equal(result.content, 'private completion')
    return { count: seen.length }
  }, {
    ...options,
    models: { 'private alias': ['vendor', 'public-v1', chat] },
    tools: { lookup: ['index', text => text.toUpperCase(), true], unused: ['archive', assert.fail] },
  })
  assert.equal(fetch.mock.callCount(), 0)
  assert.deepEqual(seen, [['PRIVATE ARGUMENT', 4]])
  assert.doesNotMatch(JSON.stringify(entry), /private/i)
  assert.deepEqual(entry, run.payload({ count: 1 }, options))
  assert(Object.isFrozen(entry.trace.spans))
  assert.deepEqual(entry.trace.spans.map(s => [s.kind, s.name, s.parent]),
    [['agent', 'solve', null], ['tool', 'index', 1], ['model', 'public-v2', 1]])
  assert.equal(entry.trace.spans[1].costMicros, 0)
  assert.equal(entry.trace.spans[2].provider, 'vendor')
  assert.equal(entry.telemetry.inputTokens, 8)
  assert.equal(entry.telemetry.outputTokens, 3)
  assert.equal(entry.telemetry.toolCount, 1)
  await assert.rejects(run.capture(assert.fail, options), /fresh recorder/)
})

test('capture propagates nested errors without putting exception text in spans', async () => {
  const run = new Ranked('Pipeline')
  const failure = Error('private error detail')
  await assert.rejects(run.capture((models, tools) => tools.outer(tools.inner), {
    ...options,
    tools: { outer: ['batch', fn => fn()], inner: ['index', () => { throw failure }] },
  }), error => error === failure)
  const trace = run.report()
  assert.doesNotMatch(JSON.stringify(trace), /private/)
  assert.deepEqual(trace.spans.map(s => [s.parent, s.status]), [[null, 'error'], [1, 'error'], [2, 'error']])
})

test('parallel branches and caught failures stay under the right parent', async () => {
  const run = new Ranked('Pipeline')
  const entry = await run.capture(async (models, tools) => {
    async function branch(value) {
      await Promise.resolve()
      const response = await models.chat(value)
      return response.content
    }
    await assert.rejects(tools.divide(1, 0), /division/)
    const [a, b] = await Promise.all([tools.map(branch, 2), tools.map(branch, 3)])
    return { count: a + b }
  }, {
    ...options,
    models: { chat: ['vendor', 'chat-v1', async value => ({
      usage: { inputTokens: value, outputTokens: 1 }, content: value,
    })] },
    tools: {
      map: ['mapper', (fn, n) => fn(n), true],
      divide: ['divide', (a, b) => { if (!b) throw Error('division'); return a / b }, true],
    },
  })
  assert.equal(entry.answer.count, 5)
  assert.equal(entry.telemetry.inputTokens, 5)
  assert.equal(entry.telemetry.toolUsage[0].errors, 1)
  assert.deepEqual(entry.trace.spans.map(s => s.parent), [null, 1, 1, 1, 3, 4])
  assert.deepEqual(entry.trace.spans.map(s => s.status), ['ok', 'error', 'ok', 'ok', 'ok', 'ok'])
})

test('capture preserves measurement and registration guards', async () => {
  const capture = (solve, fields) => new Ranked('Pipeline').capture(solve, { ...options, ...fields })
  await assert.rejects(capture(() => ({ count: 1 })), /successful/)
  await assert.rejects(capture(m => m.chat(), { models: { chat: ['vendor', 'chat-v1', () => ({})] } }),
    /inputTokens/)
  await assert.rejects(capture(async (m, t) => ({ count: await t.count('abc') }), {
    tools: { count: ['counter', value => value.length] }, model: 'Parser', costBasis: 'metered',
  }), /costMicros/)
  for (const fields of [{ tools: { a: ['index', String, 1] } }, { models: { a: ['vendor', 'chat-v1', null] } },
    { tools: [] }]) {
    await assert.rejects(capture(() => assert.fail('invalid binding ran solver'), fields), TypeError)
  }
})

test('a tool-only capture awaits synchronous callbacks and supports arbitrary local aliases', async () => {
  const entry = await new Ranked('Pipeline').capture(async (models, tools) => {
    assert.deepEqual(Object.keys(models), [])
    return { count: await tools.__proto__('abc') }
  }, { ...options, tools: { ['__proto__']: ['counter', text => text.length, true] }, model: 'Parser' })
  assert.equal(entry.telemetry.runtime, 'deterministic')
  assert.equal(entry.answer.count, 3)
})
