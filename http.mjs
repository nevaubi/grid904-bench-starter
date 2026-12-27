// Internal fixed-origin, single-attempt transport.
export const base = 'https://bench.grid904.com';
export const credential = /g904_|Bearer\s+|\bsk-[\w-]{12,}|PRIVATE KEY|0x[a-f\d]{64}/i;

export async function request(path, body, key, timeout = 20000, ranked = false) {
  const headers = {Accept: 'application/json', 'User-Agent': ranked ? 'Grid904-Ranked-Node/1' : 'Grid904-Practice-Node/1'};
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
    if (ranked) Object.assign(hints, {
      400: 'Check the ranked metrics, trace and task fields',
      409: 'Check your wallet, prior receipt and request ID', 423: 'Check the event schedule',
    });
    throw Error('Bench HTTP ' + response.status + '. ' + (hints[response.status] || 'Check the request'));
  }
  try { return await response.json(); } catch { throw Error('Expected a JSON response'); }
}
