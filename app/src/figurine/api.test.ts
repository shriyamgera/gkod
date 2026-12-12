import { describe, expect, it, vi } from 'vitest';
import { createFigurineClient, FIGURINE_MESSAGES, looksLikeBinaryStl, readStatus, startBody } from './api';
import { DEFAULT_SETTINGS } from './engines';

const JOB = '9f1c0d6e2b8a4f37a1d5c3e7b9f20a64';
const picture = { base64: 'AAAA', mimeType: 'image/png' as const };

function stl(triangles: number): ArrayBuffer {
  const buf = new ArrayBuffer(84 + 50 * triangles);
  new DataView(buf).setUint32(80, triangles, true);
  return buf;
}

type Call = { url: string; init: RequestInit };

function bridge(answer: (call: Call) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const send = vi.fn(async (url: string, init: RequestInit = {}) => {
    const call = { url, init };
    calls.push(call);
    return answer(call);
  }) as unknown as typeof fetch;
  return { calls, client: createFigurineClient({ fetch: send, getCode: () => 'ABCD-EFGH-JKMN', base: 'http://bridge.test' }) };
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe('what a figurine job sends', () => {
  it('sends the picture as base64 STL job, with views in left, back, right order', () => {
    const body = startBody({
      picture,
      views: { right: { base64: 'RR', mimeType: 'image/jpeg' }, left: { base64: 'LL', mimeType: 'image/png' } },
      settings: DEFAULT_SETTINGS,
      sendSettings: false,
    });
    expect(body).toEqual({
      image: 'AAAA',
      format: 'stl',
      views: [
        { label: 'left', image: 'LL' },
        { label: 'right', image: 'RR' },
      ],
    });
  });

  it('adds the engine, the pose and the carving only for a bridge that takes them', () => {
    const body = startBody({ picture, views: {}, settings: { ...DEFAULT_SETTINGS, engine: 'hunyuan', mode: 'flat', carve: true, height: 120 }, sendSettings: true });
    expect(body).toEqual({ image: 'AAAA', format: 'stl', engine: 'hunyuan', mode: 'flat', ink: 'engrave' });
    // a parts job's height is chosen before making
    expect(startBody({ picture, views: {}, settings: { ...DEFAULT_SETTINGS, mode: 'parts', height: 120 }, sendSettings: true })).toEqual({
      image: 'AAAA',
      format: 'stl',
      engine: 'trellis',
      mode: 'parts',
      ink: 'off',
      height: 120,
    });
    expect(startBody({ picture, views: {}, settings: DEFAULT_SETTINGS, sendSettings: true })).toMatchObject({ ink: 'off', mode: 'plinth' });
  });
});

describe('reading a job status', () => {
  it('reads the steps, the progress and the result', () => {
    const status = readStatus({
      job_id: JOB,
      state: 'running',
      step: 'shape',
      pct: 37,
      steps: [
        { name: 'cutout', label: 'Cutting out the picture', pct: 100 },
        { name: 'shape', label: 'Making the 3D shape', pct: 50 },
        { name: 'nonsense', pct: 70 },
      ],
      ms: 81234,
      result: null,
      error: null,
    });
    expect(status).toEqual({
      jobId: JOB,
      state: 'running',
      step: 'shape',
      pct: 37,
      steps: { cutout: 100, shape: 50, surface: 0, cleanup: 0, check: 0 },
      ms: 81234,
      bytes: null,
      error: null,
      parts: null,
    });
  });

  it('keeps numbers in range and turns away answers that are not a status', () => {
    expect(readStatus({ job_id: JOB, state: 'done', pct: 140, ms: -4, result: { format: 'stl', bytes: 900 } })).toMatchObject({
      pct: 100,
      ms: 0,
      bytes: 900,
      step: null,
    });
    expect(readStatus({ job_id: JOB, state: 'sleeping' })).toBeNull();
    expect(readStatus({ state: 'done' })).toBeNull();
    expect(readStatus('done')).toBeNull();
    expect(readStatus({ job_id: JOB, state: 'failed', error: { problem: 'timeout' } })?.error).toEqual({
      problem: 'timeout',
      message: FIGURINE_MESSAGES.other,
    });
  });
});

describe("a parts job's summary", () => {
  it('reads the pieces, the joints and what still sags', () => {
    const status = readStatus({
      job_id: JOB,
      state: 'done',
      pct: 100,
      result: { format: 'stl', bytes: 900 },
      parts: {
        all_pass: true,
        plates: 1,
        pieces: [
          { name: 'part1-bottom', kind: 'slab', pose: 'upright on its base', size_mm: [40, 30, 20], passes: true, sag_area_mm2: 0, plate: 1 },
          { name: 'dowel1', kind: 'dowel', pose: null, size_mm: [3, 3, 7.8], passes: true, sag_area_mm2: null, plate: 1 },
          { kind: 'slab' },
        ],
        joints: [
          { cut: 1, kind: 'peg', pieces: ['part1-bottom', 'part2-top'], carrier: 'part1-bottom', peg_mm: 4, key: true },
          { cut: 2, kind: 'dowels', pieces: ['a', 'b'], count: 2, dowel_mm: 3 },
          { cut: 3, kind: 'glue', pieces: ['a', 7] },
          { cut: 4, kind: 'staple' },
        ],
        still_sagging: [{ name: 'part2-top', sag_area_mm2: 4.5 }, {}],
      },
    });
    expect(status?.parts).toEqual({
      allPass: true,
      plates: 1,
      pieces: [
        { name: 'part1-bottom', kind: 'slab', pose: 'upright on its base', sizeMm: [40, 30, 20], passes: true, sagMm2: 0, plate: 1 },
        { name: 'dowel1', kind: 'dowel', pose: null, sizeMm: [3, 3, 7.8], passes: true, sagMm2: null, plate: 1 },
      ],
      joints: [
        { cut: 1, kind: 'peg', pieces: ['part1-bottom', 'part2-top'], carrier: 'part1-bottom', pegMm: 4, key: true },
        { cut: 2, kind: 'dowels', pieces: ['a', 'b'], count: 2, dowelMm: 3 },
        { cut: 3, kind: 'glue', pieces: ['a'] },
      ],
      stillSagging: [{ name: 'part2-top', sagMm2: 4.5 }],
    });
    expect(readStatus({ job_id: JOB, state: 'done' })?.parts).toBeNull();
  });

  it("fetches a parts job's views by name", async () => {
    const { calls, client } = bridge(() => new Response(stl(2)));
    expect((await client.result(JOB, 'assembled')).ok).toBe(true);
    expect(calls[0]!.url).toBe(`http://bridge.test/figurine/${JOB}/result/assembled`);
  });
});

describe('the figurine client', () => {
  it('starts a job with the pairing code and returns its id', async () => {
    const { calls, client } = bridge(() => json({ job_id: JOB, state: 'running' }, 202));
    const started = await client.start({ picture, views: {}, settings: DEFAULT_SETTINGS, sendSettings: true });
    expect(started).toEqual({ ok: true, jobId: JOB });
    expect(calls[0]!.url).toBe('http://bridge.test/figurine');
    expect(calls[0]!.init.method).toBe('POST');
    expect((calls[0]!.init.headers as Record<string, string>)['x-gkod-pairing']).toBe('ABCD-EFGH-JKMN');
    expect(JSON.parse(String(calls[0]!.init.body))).toMatchObject({ image: 'AAAA', engine: 'trellis' });
  });

  it('asks for the pairing code before sending anything', async () => {
    const send = vi.fn() as unknown as typeof fetch;
    const client = createFigurineClient({ fetch: send, getCode: () => null });
    expect(await client.status(JOB)).toMatchObject({ ok: false, problem: 'no-pairing' });
    expect(send).not.toHaveBeenCalled();
  });

  it("says plainly what the bridge's answers mean", async () => {
    const cases: [Response, string][] = [
      [json({ error: 'pairing' }, 401), 'bad-pairing'],
      [json({ error: 'busy', message: 'x' }, 409), 'busy'],
      [json({ error: 'not-ready', message: 'The figurine is not done.' }, 409), 'not-ready'],
      [json({ error: 'not-configured', message: 'No figurine engine is set up on this Mac.' }, 503), 'not-configured'],
      [json({ error: 'no-views', message: 'One picture only.' }, 503), 'no-views'],
      [json({ error: 'bad-request', message: 'The picture is too small.' }, 400), 'bad-request'],
      [json({ error: 'no-job' }, 404), 'no-job'],
      [json({}, 500), 'other'],
    ];
    for (const [response, problem] of cases) {
      const { client } = bridge(() => response);
      expect(await client.start({ picture, views: {}, settings: DEFAULT_SETTINGS, sendSettings: false })).toMatchObject({ ok: false, problem });
    }
    const { client } = bridge(() => json({ error: 'bad-request', message: 'The picture is too small.' }, 400));
    expect(await client.start({ picture, views: {}, settings: DEFAULT_SETTINGS, sendSettings: false })).toMatchObject({
      message: 'The picture is too small.',
    });
  });

  it('counts no answer at all as no bridge', async () => {
    const { client } = bridge(() => {
      throw new TypeError('Failed to fetch');
    });
    expect(await client.status(JOB)).toEqual({ ok: false, problem: 'no-bridge', message: FIGURINE_MESSAGES.noBridge });
  });

  it('polls the status and fetches only a real binary STL', async () => {
    const mesh = stl(3);
    const { calls, client } = bridge(({ url }) =>
      url.endsWith('/result') ? new Response(mesh) : json({ job_id: JOB, state: 'done', pct: 100, ms: 5000, result: { bytes: 234 } }),
    );
    expect(await client.status(JOB)).toMatchObject({ ok: true, status: { state: 'done', bytes: 234 } });
    const got = await client.result(JOB);
    expect(got.ok && got.stl.byteLength).toBe(mesh.byteLength);
    expect(calls.map((call) => call.url)).toEqual([`http://bridge.test/figurine/${JOB}`, `http://bridge.test/figurine/${JOB}/result`]);

    const { client: odd } = bridge(() => new Response('solid ascii\nendsolid'));
    expect(await odd.result(JOB)).toMatchObject({ ok: false, message: FIGURINE_MESSAGES.badMesh });
  });

  it('stops a job', async () => {
    const { calls, client } = bridge(() => json({ cancelled: true }));
    expect(await client.cancel(JOB)).toEqual({ ok: true, cancelled: true });
    expect(calls[0]!.url).toBe(`http://bridge.test/figurine/${JOB}/cancel`);
    expect(calls[0]!.init.method).toBe('POST');
  });
});

describe('looksLikeBinaryStl', () => {
  it('needs a triangle count that matches the size', () => {
    expect(looksLikeBinaryStl(stl(2))).toBe(true);
    expect(looksLikeBinaryStl(stl(0))).toBe(false);
    expect(looksLikeBinaryStl(stl(2).slice(0, 120))).toBe(false);
    expect(looksLikeBinaryStl(new ArrayBuffer(10))).toBe(false);
  });
});
