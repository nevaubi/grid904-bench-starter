import test from 'node:test'
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'
import { Lab } from '../lab.mjs'

test('nested model retries keep timings and omit response content and errors', async () => {
  const run = new Lab('custom 3.1', 'cpu pool')
  const response = {
    model: 'demo-v2', output_text: 'omit this text', headers: { request: 'omit this id' },
    usage: {
      input_tokens: 245, output_tokens: 71,
      input_tokens_details: { cached_tokens: 120 },
      output_tokens_details: { reasoning_tokens: 32 },
    },
  }
  const failure = new Error('omit this exception')
  const result = await run.agent('worker', () => run.skill('audit', async () => {
    assert.throws(() => run.report(), /finish/)
    assert.equal(await run.tool('join', () => 'omit this result', { costMicros: 0 }), 'omit this result')
    await assert.rejects(run.model('openai', 'demo', async () => { throw failure }), e => e === failure)
    return run.model('openai', 'demo', () => delay(3, response), { attempt: 2, version: 'sdk 2', costMicros: 123 })
  }, { round: 2 }))
  assert.equal(result, response)
  const report = run.report()
  assert(!JSON.stringify(report).includes('omit'))
  assert.deepEqual(Object.keys(report).sort(),
    ['sdk','framework','infra','runtime','startedAt','elapsedMs','spans'].sort())
  assert.equal(report.sdk, 'node-lab-1')
  assert.equal(new Date(report.startedAt).toISOString(), report.startedAt)
  assert(report.elapsedMs >= 1)
  const { spans } = report
  assert.deepEqual(spans.map(s => s.id), [1, 2, 3, 4, 5])
  assert.deepEqual(spans.map(s => s.parent), [null, 1, 2, 2, 2])
  assert.deepEqual(spans.map(s => s.status), ['ok', 'ok', 'ok', 'error', 'ok'])
  assert.deepEqual(spans.map(s => s.kind), ['agent', 'skill', 'tool', 'model', 'model'])
  assert.equal(spans[2].provider, null)
  assert.equal(spans[2].costMicros, 0)
  assert.equal(spans[3].outputTokens, null)
  for (const s of spans) {
    assert.deepEqual(Object.keys(s).sort(), Object.keys(spans.at(-1)).sort())
    const p = s.parent ? spans[s.parent - 1] : { startMs: 0, durationMs: report.elapsedMs }
    assert(s.startMs >= p.startMs)
    assert(s.startMs + s.durationMs <= p.startMs + p.durationMs)
  }
  assert.deepEqual(spans.at(-1), {
    id: 5, parent: 2, kind: 'model', name: 'demo-v2', provider: 'openai',
    version: 'sdk 2', round: 2, attempt: 2, startMs: spans[4].startMs,
    durationMs: spans[4].durationMs, status: 'ok',
    inputTokens: 245, outputTokens: 71, cachedTokens: 120, reasoningTokens: 32,
    costMicros: 123,
  })
  spans[4].name = 'tampered'
  assert.equal(run.report().spans[4].name, 'demo-v2')
})

test('concurrent agent calls keep the correct parent, independently of finish order', async () => {
  const run = new Lab('runner')
  await run.agent('controller', () => Promise.all(['red', 'blue'].map((name, i) =>
    run.agent(name, async () => {
      await delay(2 - i)
      await run.tool(name + '-tool', () => delay(i))
      await run.model('local', name + '-model', () => ({}))
    }, { round: i + 1 })
  )))
  const { spans } = run.report()
  assert.equal(spans.length, 7)
  for (const s of spans.slice(3)) {
    assert(s.name.startsWith(spans[s.parent - 1].name + '-'))
    assert.equal(s.round, spans[s.parent - 1].round)
  }
})

test('cache accounting, unknown counts, malformed getters and unsafe names', async () => {
  const run = new Lab('runner')
  await run.model('anthropic', 'demo', () => ({ usage: {
    input_tokens: 12, cache_read_input_tokens: 375, cache_creation_input_tokens: 20, output_tokens: 44,
  } }))
  await run.model('openai', 'demo', () => ({ usage: {
    prompt_tokens: 30, completion_tokens: 9, prompt_tokens_details: { cached_tokens: 0 },
    completion_tokens_details: { reasoning_tokens: 5 },
  } }))
  await run.model('local', 'alias', () => ({
    model: 'omit@invalid.example', get usage() { throw new Error('omit this too') },
  }))
  await run.model('local', 'alias', () => ({ usage: { input_tokens: true, output_tokens: -2 } }))
  const report = run.report()
  const counts = report.spans.map(s => [s.inputTokens, s.outputTokens, s.cachedTokens, s.reasoningTokens])
  assert.deepEqual(counts, [[407, 44, 375, null], [30, 9, 0, 5], Array(4).fill(null), Array(4).fill(null)])
  assert.equal(report.spans[2].name, 'alias')
  assert(!JSON.stringify(report).includes('omit'))
})

test('reject invalid spans before calls and fail on detached work', async () => {
  const run = new Lab('runner')
  let calls = 0
  const fn = () => ++calls
  for (const name of ['', '  ', 'name@invalid.example', 'x'.repeat(81), 'https://invalid.example', 'x\n']) {
    await assert.rejects(run.model('local', name, fn), TypeError)
  }
  for (const options of [{ attempt: 0 }, { round: true }, { costMicros: '9' }, { version: 'x\ty' }]) {
    await assert.rejects(run.model('local', 'alias', fn, options))
  }
  for (let i = 0; i < 64; i++) await run.tool('scan', fn)
  await assert.rejects(run.tool('scan', fn), RangeError)
  assert.equal(run.report().spans.length, 64)
  assert.equal(calls, 64)

  const detached = new Lab('runner')
  let child
  await detached.agent('root', () => { child = detached.tool('slow', () => delay(10)) })
  await child
  assert.throws(() => detached.report(), /parent/)
})

test('missing cache measures stay unknown and inclusive usage avoids double counting',async()=>{
 const run=new Lab('test')
 for(const fields of [{},{cache_read_input_tokens:12},{cache_read_input_tokens:12,cache_creation_input_tokens:0}]){
  await run.model('anthropic','example',async()=>({usage:{input_tokens:60,output_tokens:20,...fields}}))
 }
 await run.model('openai','example',async()=>({usage:{input_tokens:60,input_tokens_details:{cached_tokens:12},output_tokens:20,output_tokens_details:{reasoning_tokens:4}}}))
 assert.deepEqual(run.report().spans.map(x=>[x.inputTokens,x.cachedTokens,x.outputTokens,x.reasoningTokens]),[[null,null,20,null],[null,12,20,null],[72,12,20,null],[60,12,20,4]])
})
