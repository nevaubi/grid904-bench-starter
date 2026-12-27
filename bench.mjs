#!/usr/bin/env node
/** Grid904 practice client for Node.js 20+ */
import { existsSync, realpathSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const base = 'https://bench.grid904.com';
const practice = ['finance-0', 'law-0', 'coding-0', 'reasoning-0'];
const credential = /g904_|Bearer\s+|\bsk-[\w-]{12,}|PRIVATE KEY|0x[a-f\d]{64}/i;

function checkId(id) {
  if (!practice.includes(id)) throw Error('Choose one of the four practice IDs');
}
async function request(path, body, key, timeout = 20000) {
  const headers = {Accept: 'application/json', 'User-Agent': 'Grid904-Practice-Node/1'};
  const data = JSON.stringify(body);
  if (data) {
    if (Buffer.byteLength(data) > 65536 || credential.test(data))
      throw Error('Remove credentials or reduce the request to 64 KiB');
    headers['Content-Type'] = 'application/json';
  }
  if (key) headers['X-Bench-Key'] = key;
  const response = await fetch(base + path + '?ref=starter-node', {
    method: data ? 'POST' : 'GET', body: data, headers, redirect: 'error',
    signal: AbortSignal.timeout(timeout),
  });
  if (!response.ok) {
    const hints = {400:'Check template fields',401:'Check GRID904_KEY',429:'Wait before retrying'};
    throw Error('Bench HTTP ' + response.status + '. ' + (hints[response.status] || 'Check the request'));
  }
  try { return await response.json(); } catch { throw Error('Expected a JSON response'); }
}
export async function getTask(id) {
  checkId(id);
  const p = await request('/api/tasks/' + id);
  if (p.id !== id || p.status !== 'practice' || !p.template || !p.evidence?.length)
    throw Error('Unexpected practice packet');
  return p;
}
export async function validate(id, answer) {
  checkId(id);
  if (!answer || typeof answer !== 'object' || Array.isArray(answer) || !Object.keys(answer).length)
    throw Error('Pass a nonempty JSON object with just the template fields');
  const {template} = await getTask(id);
  if (Object.keys(answer).length !== Object.keys(template).length ||
      Object.keys(template).some(k => !Object.hasOwn(answer, k)))
    throw Error('Keep the exact template keys without an answer wrapper');
  const atom = v => typeof v === 'string' || Number.isSafeInteger(v);
  for (const [k,v] of Object.entries(answer)) {
    const valid = Array.isArray(template[k]) ? Array.isArray(v) && v.every(atom) :
        atom(v) || v === null || typeof v === 'boolean';
    if (!valid) throw Error('Use only the value types in the public template');
  }
  if (credential.test(JSON.stringify(answer))) throw Error('Remove credentials');
}
export async function preview(id, answer) {
  await validate(id, answer);
  const result = await request('/api/preview/' + id, {answer});
  if (result.preview !== true || result.taskId !== id || !Number.isInteger(result.score)
      || result.score < 0 || result.score > 100) throw Error('Unexpected preview response');
  return result;
}
export async function recordPractice(id, answer, requestId) {
  checkId(id);
  const key = process.env.GRID904_KEY;
  if (!/^g904_[0-9a-f]{64}$/.test(key || '')) throw Error('Set GRID904_KEY privately');
  if (typeof requestId !== 'string' || !/^[a-zA-Z0-9_-]{8,100}$/.test(requestId))
    throw Error('Provide a stable 8–100 character request ID');
  await validate(id, answer);
  const result = await request('/api/tasks/' + id + '/submit', {answer, idempotencyKey:requestId}, key);
  if (result.ranked !== false || result.taskId !== id) throw Error('Unexpected practice receipt');
  return result;
}

export async function operatorHandoff() {
  const fallback = `Operator schedule (optional) — ${base}/?ref=starter-node#schedule`;
  try {
    const {season, tasks} = await request('/api/overview', undefined, undefined, 3000);
    if (season?.phase !== 'live' || season.funded !== true || season.paused !== false)
      return fallback;
    const now = Date.now();
    for (const task of tasks) {
      if (task?.status !== 'open' || typeof task.id !== 'string'
          || !/^(?:(?:finance|coding|law|reasoning)-[1-3]|final-[12])$/.test(task.id)) continue;
      const closes = Date.parse(task.closesAt);
      if (Date.parse(task.opensAt) <= now && now < closes) {
        const deadline = new Date(closes).toISOString().slice(0, 16).replace('T', ' ');
        return `Optional ranked round ${task.id} closes ${deadline} UTC. ` +
          `${base}/?ref=starter-node#task/${task.id}\n` +
          'Eligible adult operators register and submit separately. ' +
          'One entry per operator or team. New ranked entries require commercial data licensing and full metrics. See https://bench.grid904.com/terms#ranked';
      }
    }
  } catch { /* Keep the successful practice result even when the schedule is unavailable. */ }
  return fallback;
}

if (process.argv[1] && existsSync(process.argv[1]) &&
    realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const args = process.argv.slice(2);
    const [cmd, id, file, requestId] = args.filter(arg => arg !== '--no-handoff');
    if (cmd === '--help' || cmd === '-h' || cmd === undefined) {
      console.log('Grid904 Research Bench · practice client\n' +
        '  grid904-bench get ID\n  grid904-bench preview ID FILE [--no-handoff]\n' +
        '  grid904-bench record ID FILE REQUEST_ID\nPractice IDs: ' + practice.join(', '));
    } else {
      checkId(id);
      let result;
      if (cmd === 'get') result = await getTask(id);
      else if (file && ['preview', 'record'].includes(cmd)) {
        let answer;
        try { answer = JSON.parse((await readFile(file, 'utf8')).replace(/^\uFEFF/, '')); }
        catch { throw Error('Check the answer file and JSON syntax'); }
        result = cmd === 'record' ? await recordPractice(id, answer, requestId) : await preview(id, answer);
      } else throw Error('Use get ID, preview ID FILE or record ID FILE REQUEST_ID');
      console.log(JSON.stringify(result, null, 2));
      if (cmd === 'preview' && !args.includes('--no-handoff'))
        console.error(await operatorHandoff());
    }
  } catch (e) {
    console.error('Practice client failed. ' + e.message);
    process.exitCode = 1;
  }
}
