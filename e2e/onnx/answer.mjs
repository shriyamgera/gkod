// Answers the practice prompts with the browser copy of our model, in Google Chrome on WebGPU, through the same
// runner the site uses (app/src/engine/browserModel), and writes a replay file that `gkod_bench run --engine replay`
// scores like any other row. Before each answer it checks that the page builds the very prompt text and token ids
// the Python side did, so a difference in the answers is the model copy's, not the prompt's.
//
//   node e2e/onnx/answer.mjs --model ml/models/gkod-run1-s699-onnx-webgpu \
//       --prompts results/onnx/practice-50.jsonl --out results/onnx/answers-webgpu.jsonl
//
// The model folder is served from a local server with CORS, as a Hugging Face repo would serve it. Resumes: prompts
// already in the out file are skipped.
import { createHash } from 'node:crypto';
import { createReadStream, existsSync, readFileSync, statSync, writeFileSync, appendFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { chromium } from '@playwright/test';
import { createServer as createVite } from 'vite';

const ROOT = resolve(import.meta.dirname, '../..');
const APP_PORT = 4321;
const FILES_PORT = 4322;
const MAX_TOKENS = 1024;

const { values: args } = parseArgs({
  options: { model: { type: 'string' }, prompts: { type: 'string' }, out: { type: 'string' }, limit: { type: 'string' }, headed: { type: 'boolean' } },
});
if (!args.model || !args.prompts || !args.out) throw new Error('Give --model, --prompts and --out.');
const modelDir = resolve(ROOT, args.model);
const outPath = resolve(ROOT, args.out);

const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function waitForServer(url, ms = 60_000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {}
    await pause(300);
  }
  throw new Error(`No answer at ${url}`);
}

function sha256(path) {
  const h = createHash('sha256');
  h.update(readFileSync(path));
  return h.digest('hex');
}

// the model folder, read-only, with the CORS header a Hugging Face repo sends
function serveFolder(dir, port) {
  const server = createServer((req, res) => {
    const name = decodeURIComponent(new URL(req.url, 'http://x').pathname).replace(/^\/+/, '');
    const path = join(dir, name);
    if (name.includes('..') || !existsSync(path) || !statSync(path).isFile()) {
      res.writeHead(404, { 'Access-Control-Allow-Origin': '*' }).end();
      return;
    }
    res.writeHead(200, { 'Access-Control-Allow-Origin': '*', 'Content-Length': statSync(path).size });
    createReadStream(path).pipe(res);
  });
  return new Promise((done) => server.listen(port, '127.0.0.1', () => done(server)));
}

const prompts = readFileSync(resolve(ROOT, args.prompts), 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l));
const todo = args.limit ? prompts.slice(0, Number(args.limit)) : prompts;
const done = new Set(existsSync(outPath) ? readFileSync(outPath, 'utf8').split('\n').filter(Boolean).slice(1).map((l) => JSON.parse(l).key) : []);

const files = await serveFolder(modelDir, FILES_PORT);
// the app's own dev server, with file watching and hot reload off: an edit to the app during a long run must not
// reload the page under it
const app = await createVite({
  root: join(ROOT, 'app'),
  configFile: join(ROOT, 'app/vite.config.ts'),
  logLevel: 'error',
  server: { port: APP_PORT, strictPort: true, host: '127.0.0.1', hmr: false, watch: null },
});
await app.listen();
const browser = await chromium.launch({ channel: 'chrome', headless: !args.headed, args: ['--enable-unsafe-webgpu'] });
try {
  const harness = `http://127.0.0.1:${APP_PORT}/gkod/harness/onnx.html`;
  await waitForServer(harness);
  const page = await browser.newPage();
  page.on('pageerror', (e) => console.error('page error:', e.message));
  await page.goto(harness);
  await page.waitForSelector('body[data-ready="1"]', { timeout: 60_000 });
  const load = await page.evaluate((base) => window.gkodHarness.load(base), `http://127.0.0.1:${FILES_PORT}/`);
  console.log(`loaded in ${(load.ms / 1000).toFixed(1)} s on ${load.gpu}`);
  if (!done.size) {
    const header = {
      model: args.model,
      model_sha256: sha256(join(modelDir, 'model.onnx.data')),
      graph_sha256: sha256(join(modelDir, 'model.onnx')),
      runtime: `onnxruntime-web ${JSON.parse(readFileSync(join(ROOT, 'node_modules/onnxruntime-web/package.json'), 'utf8')).version}, WebGPU, Chrome ${browser.version()}, ${load.gpu}`,
      decoding: `greedy, up to ${MAX_TOKENS} new tokens, one prompt at a time`,
    };
    writeFileSync(outPath, `${JSON.stringify({ header })}\n`);
  }
  let n = 0;
  for (const p of todo) {
    n += 1;
    if (done.has(p.key)) continue;
    const [system, user] = p.chat;
    const check = await page.evaluate(
      ({ system, user, text }) => ({ same: window.gkodHarness.promptText(system, user) === text, ids: window.gkodHarness.encode(text) }),
      { system: system.content, user: user.content, text: p.text },
    );
    if (!check.same) throw new Error(`${p.id}: the page builds a different prompt text`);
    if (JSON.stringify(check.ids) !== JSON.stringify(p.ids)) throw new Error(`${p.id}: the page's token ids differ from the Python tokenizer's`);
    const g = await page.evaluate(({ text, max }) => window.gkodHarness.generate(text, max), { text: p.text, max: MAX_TOKENS });
    appendFileSync(outPath, `${JSON.stringify({ key: p.key, id: p.id, text: g.text, seconds: g.ms / 1000, meta: { tokens: g.tokens, finish: g.finish } })}\n`);
    console.log(`${n}/${todo.length} ${p.id} ${g.tokens} tokens ${(g.ms / 1000).toFixed(1)} s ${g.finish}`);
  }
} finally {
  await browser.close();
  files.close();
  await app.close();
}
