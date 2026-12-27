import test from 'node:test';
import assert from 'node:assert/strict';
import { getTask, preview, recordPractice } from '../bench.mjs';

const taskId = 'coding-0';
const packet = {id:taskId, status:'practice', template:{program:[]}, evidence:[{id:'a'}]};
const answer = {program:['out = add x y']};
const key = 'g904_' + '2'.repeat(64);
const base = 'https://bench.grid904.com/api/';
const json = data => Response.json(data);

test.beforeEach(() => { process.env.GRID904_KEY = key; });
test.afterEach(() => { delete process.env.GRID904_KEY; });

test('public packet and preview do not forward local credentials', async t => {
  const req = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.ok(url.endsWith('?ref=starter-node'));
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers['X-Bench-Key'], undefined);
    if (options.method === 'GET') return json(packet);
    assert.equal(url, base + 'preview/' + taskId + '?ref=starter-node');
    assert.deepEqual(JSON.parse(options.body), {answer});
    return json({taskId, score:47, preview:true});
  });
  assert.equal((await preview(taskId, answer)).score, 47);
  assert.equal(req.mock.callCount(), 2);
});

test('authenticated practice is explicit and retryable', async t => {
  t.mock.method(globalThis, 'fetch', async (url, opts) => {
    if (opts.method === 'GET') return json(packet);
    assert.equal(url, base + 'tasks/coding-0/submit?ref=starter-node');
    assert.equal(opts.headers['X-Bench-Key'], key);
    assert.deepEqual(JSON.parse(opts.body), {answer, idempotencyKey:'repeat-123'});
    return json({taskId, ranked:false, id:'demo1'});
  });
  assert.equal((await recordPractice(taskId, answer, 'repeat-123')).id, 'demo1');
});

test('ranked IDs, URLs and malformed IDs are rejected offline', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => { throw Error('unreachable'); });
  for (const id of ['law-3','coding-1','final-1','coding-0?x','../coding-0','https://example.org']) {
    await assert.rejects(getTask(id), /practice IDs/);
    await assert.rejects(recordPractice(id, answer, 'valid-key'), /practice IDs/);
    await assert.rejects(preview(id, answer), /practice IDs/);
  }
  assert.equal(req.mock.callCount(), 0);
});

test('malformed answers produce no post', async t => {
  let posts = 0;
  t.mock.method(globalThis, 'fetch', async (url, opts) => {
    if (opts.method === 'POST') posts++;
    return json(packet);
  });
  for (const item of [{program:[key]}, {program:[{}]}, {program:['a'.repeat(65536)]}, {answer}, []])
    await assert.rejects(preview(taskId, item));
  assert.equal(posts, 0);
});

test('mismatched response rejected', async t => {
  t.mock.method(globalThis, 'fetch', async () => json({...packet, status:'open'}));
  await assert.rejects(getTask(taskId), /Unexpected/);
});

test('no retry on rate limit', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => new Response('', {status:429}));
  await assert.rejects(getTask(taskId), /429/);
  assert.equal(req.mock.callCount(), 1);
});

test('missing key or invalid request ID does not record', async t => {
  const req = t.mock.method(globalThis, 'fetch', async () => json(packet));
  await assert.rejects(recordPractice(taskId, answer, 'x'), /stable/);
  delete process.env.GRID904_KEY;
  await assert.rejects(recordPractice(taskId, answer, 'repeat-123'), /GRID904_KEY/);
  assert.equal(req.mock.callCount(), 0);
});

import { operatorHandoff } from '../bench.mjs';

test('operator handoff uses fixed attribution and a current deadline, never credentials', async t => {
  const task = {id:'finance-1', status:'open', opensAt:'2026-12-27T05:49:00Z', closesAt:'2026-12-28T05:49:00Z'};
  t.mock.method(Date, 'now', () => Date.parse('2026-12-27T14:00:00Z'));
  const state = {season:{phase:'live', funded:true, paused:false}, tasks:[task]};
  const req = t.mock.method(globalThis, 'fetch', async (url, opts) => {
    assert.equal(url, base + 'overview?ref=starter-node');
    assert.equal(opts.method, 'GET');
    assert.equal(opts.body, undefined);
    assert.equal(opts.headers['X-Bench-Key'], undefined);
    return json(state);
  });
  const output = await operatorHandoff();
  assert.match(output,/2026-12-28 05:49 UTC/);
  assert.ok(output.includes('https://bench.grid904.com/?ref=starter-node#task/finance-1'));
  assert.ok(output.includes('New ranked entries require commercial data licensing and full metrics. See https://bench.grid904.com/terms#ranked'));
  assert.equal(req.mock.callCount(), 1);
  state.season.paused = true;
  assert.match(await operatorHandoff(),/#schedule$/);
  state.season.paused = false;
  for (const entry of [{...task,id:'finance-0'}, {...task,id:'law-1?private'}, {...task,status:'locked'},
      {...task,closesAt:'2026-12-27T14:00:00Z'}, {...task,opensAt:'2026-12-27T15:00:00Z'}]) {
    state.tasks = [entry];
    assert.match(await operatorHandoff(),/#schedule$/);
  }
});

test('schedule outage falls back to a public link', async t => {
  t.mock.method(globalThis, 'fetch', async () => {throw Error('offline');});
  assert.ok((await operatorHandoff()).endsWith('?ref=starter-node#schedule'));
});
