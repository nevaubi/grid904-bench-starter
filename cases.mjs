// Public practice library. Use the exact measures from Ranked.measure() only if authorized.
// Anonymous by default. For storage pass save: true, measurements, key and idempotencyKey with research permission.
// Keep the payload and request ID unchanged for every retry. See /cases/guide.
import { base, credential, request } from './http.mjs'
export { Ranked } from './ranked.mjs'

const summaryKeys = ['model', 'framework', 'runtime', 'inputTokens', 'outputTokens', 'costMicros',
  'costBasis', 'toolCount', 'toolUsage', 'sourceIds', 'elapsedMs']
const traceKeys = ['sdk', 'framework', 'infra', 'runtime', 'startedAt', 'elapsedMs', 'spans']
const spanKeys = ['id', 'parent', 'kind', 'name', 'version', 'round', 'attempt', 'startMs',
  'durationMs', 'status', 'provider', 'costMicros', 'inputTokens', 'outputTokens',
  'cachedTokens', 'reasoningTokens']

function casePath(caseId) {
  if (typeof caseId !== 'string' || !/^[A-Z]{3}-[0-9]{3}$/.test(caseId))
    throw Error('Use a case ID from listCases()')
  return '/api/cases/' + caseId
}

export async function listCases() {
  const catalog = await request('/api/cases')
  if (!Array.isArray(catalog?.available)) throw Error('Expected the case catalog')
  return catalog
}

export async function getCase(caseId) {
  const packet = await request(casePath(caseId))
  if (!packet?.brief || !packet.documents || !packet.fields || (packet.id != null && packet.id !== caseId))
    throw Error('Unexpected case packet')
  return packet
}

function record(value) {
  return value && Object.getPrototypeOf(value) === Object.prototype
}

function keys(value, allowed, exact = true) {
  return record(value) && (!exact || Object.keys(value).length === allowed.length)
    && Object.keys(value).every(k => allowed.includes(k))
}

function codes(items) {
  return Array.isArray(items) && [...items].every(code => typeof code === 'string')
}

function scalar(v) {
  return v === null || typeof v === 'string' || Number.isFinite(v)
}

function rows(items, allowed) {
  return Array.isArray(items) && [...items].every(row =>
    keys(row, allowed, false) && Object.values(row).every(scalar))
}

function checkMeasurements(measurements) {
  if (!keys(measurements, ['telemetry']) && !keys(measurements, ['telemetry', 'trace']))
    throw Error('Use Ranked.measure() or an equivalent measured summary')
  const { telemetry, trace } = measurements
  if (!keys(telemetry, summaryKeys) || !codes(telemetry.sourceIds)
      || !rows(telemetry.toolUsage, ['tool', 'calls', 'errors', 'elapsedMs'])
      || !summaryKeys.every(k => ['sourceIds', 'toolUsage'].includes(k) || scalar(telemetry[k])))
    throw Error('Use the complete eleven-field summary with public labels')
  if (Object.hasOwn(measurements, 'trace') && (!keys(trace, traceKeys)
      || !rows(trace.spans, spanKeys) || !traceKeys.every(k => k === 'spans' || scalar(trace[k]))))
    throw Error('Use a metadata-only execution trace')
}

export async function gradeCase(caseId, body, options = {}) {
  const path = casePath(caseId) + '/grade'
  if (!keys(options, ['measurements', 'save', 'key', 'idempotencyKey'], false))
    throw Error('Check case options')
  const { measurements, save = false, key, idempotencyKey } = options
  if (!keys(body, ['answers', 'action', 'issues', 'limits', 'evidence']) || !record(body.answers)
      || !Object.values(body.answers).every(v => typeof v === 'string' || Number.isFinite(v))
      || typeof body.action !== 'string' || ![body.issues, body.limits, body.evidence].every(codes))
    throw Error('Supply answers, action, issues, limits and evidence')
  if (measurements != null) checkMeasurements(measurements)
  const payload = structuredClone({ ...body, ...measurements })
  if (save === false && key == null && idempotencyKey == null) return request(path, payload)
  if (save !== true || !measurements || typeof key !== 'string' || !/^g904_[a-f0-9]{64}$/.test(key)
      || typeof idempotencyKey !== 'string' || !/^[a-zA-Z0-9_-]{16,80}$/.test(idempotencyKey)
      || credential.test(idempotencyKey) || key === idempotencyKey)
    throw Error('Saving needs save: true, measurements, a Bench key and a distinct 16–80 character request ID')
  const data = JSON.stringify({ ...payload, save: true })
  if (Buffer.byteLength(data) > 65536 || credential.test(data) || data.includes(key))
    throw Error('Remove credentials or reduce the request to 64 KiB')
  const headers = { Accept: 'application/json', 'Content-Type': 'application/json',
    'User-Agent': 'Grid904-Practice-Node/1', 'X-Bench-Key': key, 'Idempotency-Key': idempotencyKey }
  const response = await fetch(base + path + '?ref=starter-node', {
    method: 'POST', body: data, headers, redirect: 'error', signal: AbortSignal.timeout(20000),
  })
  if (!response.ok) throw Error('Bench HTTP ' + response.status + '. See /cases/guide')
  const result = await response.json()
  if (!record(result)) throw Error('Unexpected response format')
  return result
}
