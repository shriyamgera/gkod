import { describe, expect, it } from 'vitest';
import { createGkodModel, GKOD_MESSAGES } from './gkodModel';
import { createModelStatus, fetchModelHealth } from './modelServer';
import { SYSTEM_INSTRUCTION, userText } from './prompts';

const CODE = 'size = 20; // [10:1:40]\ncube(size);';
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function fakeFetch(answer: () => Response | Promise<Response>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const send = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return answer();
  }) as unknown as typeof fetch;
  return { send, calls };
}

describe('our model engine', () => {
  it('sends the site words to the API and returns the code', async () => {
    const { send, calls } = fakeFetch(() => json(200, { text: '```openscad\n' + CODE + '\n```', model: 'run1-insurance-s0000699', ms: 900 }));
    const engine = createGkodModel({ fetch: send, base: 'http://api', now: (() => { let t = 0; return () => (t += 500); })() });
    const req = { kind: 'create' as const, prompt: 'a 20 mm cube' };
    const answer = await engine.run(req);
    expect(answer).toEqual({ ok: true, code: CODE + '\n', model: 'run1-insurance-s0000699', ms: 500 });
    expect(calls[0]!.url).toBe('http://api/make');
    expect(calls[0]!.init.method).toBe('POST');
    expect(JSON.parse(String(calls[0]!.init.body))).toEqual({ system: SYSTEM_INSTRUCTION, user: userText(req) });
  });

  it('reads words only', async () => {
    const { send, calls } = fakeFetch(() => json(200, {}));
    const engine = createGkodModel({ fetch: send });
    const image = { mimeType: 'image/png' as const, base64: 'x', width: 1, height: 1 };
    expect(await engine.run({ kind: 'create', prompt: 'a cup', image })).toEqual({ ok: false, problem: 'other', message: GKOD_MESSAGES.picture });
    expect(calls).toHaveLength(0);
  });

  it.each([
    [503, { error: 'Our model is not running on this machine.' }, 'no-server', 'Our model is not running on this machine.'],
    [429, { error: 'busy' }, 'busy', GKOD_MESSAGES.busy],
    [504, { error: 'slow' }, 'other', GKOD_MESSAGES.timeout],
    [502, { error: "Our model's server answered 500." }, 'other', "Our model's server answered 500."],
  ])('turns API status %i into a plain problem', async (status, body, problem, message) => {
    const { send } = fakeFetch(() => json(status, body));
    expect(await createGkodModel({ fetch: send }).run({ kind: 'create', prompt: 'x' })).toEqual({ ok: false, problem, message });
  });

  it('says so when nothing answers, when there is no code, and when stopped', async () => {
    const down = fakeFetch(() => Promise.reject(new TypeError('Failed to fetch')));
    expect(await createGkodModel({ fetch: down.send }).run({ kind: 'create', prompt: 'x' })).toEqual({ ok: false, problem: 'no-server', message: GKOD_MESSAGES.noServer });
    const words = fakeFetch(() => json(200, { text: 'I cannot help with that.', model: 'm' }));
    expect(await createGkodModel({ fetch: words.send }).run({ kind: 'create', prompt: 'x' })).toEqual({ ok: false, problem: 'no-code', message: GKOD_MESSAGES.noCode, model: 'm' });
    const stopped = new AbortController();
    stopped.abort();
    expect(await createGkodModel({ fetch: words.send }).run({ kind: 'create', prompt: 'x' }, { signal: stopped.signal })).toEqual({ ok: false, problem: 'cancelled', message: GKOD_MESSAGES.cancelled });
  });

  it('gives up after its own time limit', async () => {
    const hang = ((_url: string, init: RequestInit) =>
      new Promise((_, reject) => init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))) as unknown as typeof fetch;
    expect(await createGkodModel({ fetch: hang, timeoutMs: 20 }).run({ kind: 'create', prompt: 'x' })).toEqual({ ok: false, problem: 'other', message: GKOD_MESSAGES.timeout });
  });
});

describe('the GKod API status', () => {
  it('reads GET /make and remembers that it was found', async () => {
    const { send, calls } = fakeFetch(() => json(200, { model: 'run1-s699', on: true, ready: true, busy: false }));
    expect(await fetchModelHealth(send, 'http://api')).toEqual({ model: 'run1-s699', on: true, ready: true, busy: false });
    expect(calls[0]!.url).toBe('http://api/make');
    const store = new Map<string, string>();
    const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
    const status = createModelStatus({ fetch: send, getStorage: () => storage, isLocalPage: () => false, ownerAsked: () => false });
    expect(status.mayOffer()).toBe(false);
    expect((await status.check()).status).toBe('found');
    expect(status.mayLookOnItsOwn()).toBe(true);
  });

  it('counts a wrong answer or no answer as absent', async () => {
    expect(await fetchModelHealth(fakeFetch(() => json(200, { ok: true })).send)).toBeNull();
    expect(await fetchModelHealth(fakeFetch(() => json(404, {})).send)).toBeNull();
    expect(await fetchModelHealth(fakeFetch(() => Promise.reject(new TypeError('down'))).send)).toBeNull();
    const status = createModelStatus({ fetch: fakeFetch(() => json(500, {})).send, isLocalPage: () => true });
    expect(status.mayOffer()).toBe(true);
    expect((await status.check()).status).toBe('absent');
  });
});
