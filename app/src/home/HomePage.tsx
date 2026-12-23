import { useEffect, useState } from 'react';
import { CheckIcon, CrossIcon } from '../checks-ui/icons';
import { links, type Section } from '../router';
import { GITHUB, goToExamples, sameSection, showSection } from '../shell/Header';
import { BROWSER_COPIES, LIVE_KNOB, LOCKED_TEST, percent } from './numbers';
import { beforeCounts, codeExcerpt, type Pair, pairs, type Side, sizeText, statusOf } from './pairs';
import { TryLive } from './TryLive';
import './home.css';

// The home page, for someone who wants to see what the training did: the headline numbers and one request answered
// by both models first, then all six saved pairs and the scored results, the two models live in this browser, how
// it is built, and the way into the maker.

const HF_TRAINED = 'https://huggingface.co/shriyamgera/gkod-1.5b-browser-int8';
const METHOD = `${GITHUB}#the-fine-tuned-model`;
const NUMBER_WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];
const words = (n: number) => NUMBER_WORDS[n] ?? String(n);
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export function HomePage({ section }: { section: Section | null }) {
  // a link to a part of the page (#/results, #/try, #/built) opens it there, with its heading focused
  useEffect(() => {
    if (section) showSection(section);
  }, [section]);

  return (
    <div className="home">
      <Hero />
      <Results />
      <section className="home-block home-wrap" aria-labelledby="try-heading">
        <SectionHead num="02 · Try it live" id="try-heading" title="Ask both models yourself">
          Type any part. Both models download into your browser and answer the same request, one after the other, on your
          own graphics chip. Then each answer is compiled and checked here, like the saved ones above.
        </SectionHead>
        <TryLive />
      </section>
      <Built />
      <MakeBand />
    </div>
  );
}

function SectionHead({ num, id, title, children }: { num: string; id: string; title: string; children: React.ReactNode }) {
  return (
    <div className="home-sec-head">
      <div>
        <span className="home-num">{num}</span>
        <h2 id={id} className="display" tabIndex={-1}>
          {title}
        </h2>
      </div>
      <p>{children}</p>
    </div>
  );
}

function Bars({ before, after, max = 100 }: { before: number; after: number; max?: number }) {
  return (
    <div className="home-bars" aria-hidden="true">
      <div className="home-bar home-bar-before">
        <i style={{ width: `${(before / max) * 100}%` }} />
      </div>
      <div className="home-bar home-bar-after">
        <i style={{ width: `${(after / max) * 100}%` }} />
      </div>
    </div>
  );
}

function Legend() {
  return (
    <div className="home-legend" aria-hidden="true">
      <span>
        <i className="home-key-before" />
        Untrained
      </span>
      <span>
        <i className="home-key-after" />
        Fine-tuned
      </span>
    </div>
  );
}

function Hero() {
  const stats = [
    { label: 'Ready to print', ...LOCKED_TEST.ready },
    { label: 'Exactly the right part', ...LOCKED_TEST.exact },
  ];
  return (
    <div className="home-hero home-wrap">
      <div>
        <span className="home-eyebrow">Fine-tuning project · open source</span>
        <h1 className="display" tabIndex={-1}>
          I trained a small model to design <em>printable</em> 3D parts
        </h1>
        <p className="home-lede">
          You type a part. Qwen2.5-Coder-1.5B, fine-tuned by me with LoRA, writes it as OpenSCAD code with sizes you can
          change. The site compiles it, checks it will print and slices it, all in your browser. Every training example
          came from my own code generator; none was written by a model.
        </p>

        <div className="home-stats" role="group" aria-label={`Results on the locked test of ${LOCKED_TEST.requests} requests`}>
          {stats.map((stat) => (
            <div className="home-stat" key={stat.label}>
              <div className="home-stat-label">{stat.label}</div>
              <div className="home-stat-nums">
                <span className="visually-hidden">untrained </span>
                <span className="home-from">{percent(stat.before)}</span>
                <span className="home-arrow" aria-hidden="true">
                  →
                </span>
                <span className="visually-hidden">, fine-tuned </span>
                <span className="home-to">{percent(stat.after)}</span>
              </div>
              <Bars before={stat.before} after={stat.after} />
            </div>
          ))}
          <Legend />
          <p className="home-stat-foot muted">
            {LOCKED_TEST.requests} test requests, locked away during training and scored once, by code.{' '}
            <a href={links.section('results')} onClick={(event) => sameSection(event, 'results')}>
              How it was scored
            </a>
          </p>
        </div>

        <div className="home-actions">
          <a className="home-btn home-btn-primary" href={links.section('try')} onClick={(event) => sameSection(event, 'try')}>
            Try both models live <span aria-hidden="true">↓</span>
          </a>
          <a className="home-btn" href={GITHUB}>
            Code on GitHub
          </a>
        </div>
      </div>
      <HeroPair />
    </div>
  );
}

// The big pair beside the headline: one saved request, the dial knob first, with chips for the other five.
function HeroPair() {
  const [id, setId] = useState<string>(LIVE_KNOB.id);
  const pair = pairs.find((p) => p.id === id) ?? pairs[0]!;
  const live = pair.id === LIVE_KNOB.id;

  return (
    <section className="home-pair-block" aria-labelledby="pair-heading">
      <div className="home-compare-head">
        <h2 id="pair-heading" className="home-tag">
          Before vs after training · same request
        </h2>
        <span className="mono muted">Saved answers · no download</span>
      </div>
      <p className="home-request" aria-live="polite">
        <span className="muted">Request: </span>“{pair.request}”
      </p>
      <div className="home-pair">
        <BigCard pair={pair} which="base" seconds={live ? LIVE_KNOB.baseSeconds : null} />
        <BigCard pair={pair} which="trained" seconds={live ? LIVE_KNOB.trainedSeconds : null} />
      </div>
      <div className="chips home-chips" role="group" aria-labelledby="pair-chips">
        <span className="muted" id="pair-chips">
          Other requests:
        </span>
        {pairs.map((p) => (
          <button key={p.id} type="button" className="chip" aria-pressed={p.id === pair.id} onClick={() => setId(p.id)}>
            {p.chip}
          </button>
        ))}
      </div>
    </section>
  );
}

function bigVerdict(side: Side): { ok: boolean; title: string; detail: string } {
  const m = side.measured;
  if (m.status === 'ready' && !side.wrong) return { ok: true, title: 'Ready to print', detail: `${m.checks!.total} of ${m.checks!.total} print checks pass` };
  if (m.status === 'ready') return { ok: false, title: 'Prints, but the wrong part', detail: `All ${m.checks!.total} checks pass. ${side.wrong}.` };
  if (m.status === 'fails-checks') {
    const status = statusOf(side);
    return { ok: false, title: 'Not ready to print', detail: `${m.checks!.passed} of ${m.checks!.total} checks pass: ${status.detail.split('; ')[1]}` };
  }
  const status = statusOf(side);
  return { ok: false, title: status.title, detail: status.detail };
}

function BigCard({ pair, which, seconds }: { pair: Pair; which: 'base' | 'trained'; seconds: number | null }) {
  const side = pair[which];
  const verdict = bigVerdict(side);
  const m = side.measured;
  const time = seconds === null ? '' : ` · ${seconds} s in Chrome`;
  const meta = (m.size ? sizeText(m.size) : 'No part') + (m.size && side.wrong ? ` · ${side.wrong}` : '') + time;
  const before = which === 'base';

  return (
    <article className={before ? 'home-card' : 'home-card home-card-after'} aria-labelledby={`card-${which}`}>
      <div className="home-card-head">
        <h3 id={`card-${which}`} className="display">
          {before ? 'Before training' : 'After training'}
        </h3>
        <p>{before ? 'Qwen2.5-Coder-1.5B-Instruct, as it comes' : 'The same model with my fine-tuning'}</p>
      </div>
      <div className="home-well">
        {side.picture ? (
          <img src={side.picture} alt={side.alt} />
        ) : before && pair.code ? (
          <pre className="home-code" aria-label={`The untrained model's code, around the problem${m.line ? ` on line ${m.line}` : ''}`} tabIndex={0}>
            {codeExcerpt(pair.code, m.line).map((row) => (
              <span key={row.n} className={row.bad ? 'home-code-bad' : undefined}>
                <i aria-hidden="true">{row.n}</i>
                <b>{row.text}</b>
              </span>
            ))}
          </pre>
        ) : (
          <span className="muted">No part to show</span>
        )}
      </div>
      <div className={verdict.ok ? 'home-verdict home-verdict-ok' : 'home-verdict home-verdict-no'}>
        <span className="home-verdict-icon">{verdict.ok ? <CheckIcon size={18} /> : <CrossIcon size={18} />}</span>
        <div>
          <strong>{verdict.title}</strong>
          <small>{verdict.detail}</small>
        </div>
      </div>
      <p className="home-meta mono muted">{meta}</p>
    </article>
  );
}

function Results() {
  const counts = beforeCounts();
  const after =
    counts.afterReady === counts.total ? `all ${words(counts.total)} are ready to print` : `${words(counts.afterReady)} of ${words(counts.total)} are ready to print`;
  return (
    <section className="home-block home-wrap" aria-labelledby="results-heading">
      <SectionHead num="01 · Results" id="results-heading" title={`${capital(words(counts.total))} requests, both models`}>
        Each request went to both models in Chrome, running on WebGPU. Each answer was compiled and put through the same
        four print checks: closed surface, fits the bed, sits flat, no overhang that would sag. Before training,{' '}
        {words(counts.noPart)} answers gave no part at all and {words(counts.wrong)} made the wrong part. After training, {after}.
      </SectionHead>

      <ul className="home-grid6">
        {pairs.map((pair) => (
          <li key={pair.id} className="home-mini" data-pair={pair.id}>
            <h3 className="home-q">{pair.request}</h3>
            <div className="home-duo">
              <MiniSide side={pair.base} label="Before" which="base" />
              <MiniSide side={pair.trained} label="After" which="trained" />
            </div>
          </li>
        ))}
      </ul>
      <p className="home-sample muted">
        These six practice requests were picked to show the range of what goes wrong, so they are not a random sample; the
        locked test below is the fair measure. <a href={links.compare}>Compile and check all six in your browser</a>
      </p>

      <div className="home-numbers">
        <div className="home-panel">
          <h3 className="display">The locked test</h3>
          <p className="home-sub">
            {LOCKED_TEST.requests} requests nothing was trained or tuned on, opened once at the end. Every answer scored by
            code.
          </p>
          <div className="home-rows">
            <Row label="Ready to print" value={`${percent(LOCKED_TEST.ready.before)} → ${percent(LOCKED_TEST.ready.after)}`} {...LOCKED_TEST.ready} />
            <Row
              label="Exactly the right part (compiles, passes checks, every size right, matches the reference)"
              value={`${percent(LOCKED_TEST.exact.before)} → ${percent(LOCKED_TEST.exact.after)}`}
              {...LOCKED_TEST.exact}
            />
          </div>
          <Legend />
        </div>
        <div className="home-panel">
          <h3 className="display">The browser copies</h3>
          <p className="home-sub">The 8-bit models this site downloads, on {BROWSER_COPIES.requests} practice requests in Chrome.</p>
          <div className="home-rows">
            {BROWSER_COPIES.rows.map((row) => (
              <Row
                key={row.label}
                label={row.label}
                value={`${row.before} → ${row.after} of ${BROWSER_COPIES.requests}`}
                before={row.before}
                after={row.after}
                max={BROWSER_COPIES.requests}
              />
            ))}
          </div>
          <Legend />
        </div>
      </div>
    </section>
  );
}

function Row({ label, value, before, after, max = 100 }: { label: string; value: string; before: number; after: number; max?: number }) {
  return (
    <div className="home-row">
      <div className="home-row-top">
        <span>{label}</span>
        <b>
          <span className="visually-hidden">untrained to fine-tuned: </span>
          {value}
        </b>
      </div>
      <Bars before={before} after={after} max={max} />
    </div>
  );
}

function MiniSide({ side, label, which }: { side: Side; label: string; which: 'base' | 'trained' }) {
  const status = statusOf(side);
  return (
    <div className={which === 'trained' ? 'home-side home-side-after' : 'home-side'}>
      <p className="home-side-label">{label}</p>
      <div className="home-w">{side.picture ? <img src={side.picture} alt={side.alt} loading="lazy" /> : <span className="home-none">no part</span>}</div>
      <div className={`home-st home-st-${status.tone}`} data-status={side.measured.status}>
        <b>
          <span aria-hidden="true">{status.tone === 'ok' ? '✓ ' : status.tone === 'warn' ? '⚠ ' : '✕ '}</span>
          {status.title}
        </b>
        {status.detail}
      </div>
    </div>
  );
}

const STEPS = [
  {
    title: 'Training data from code',
    text: 'A seeded generator picks features and sizes, writes the OpenSCAD and the request, then compiles and checks it. Every training row compiles and passes the print checks, and records its commit and seed.',
    tech: ['TypeScript', 'OpenSCAD'],
  },
  {
    title: 'LoRA fine-tune',
    text: 'Qwen2.5-Coder-1.5B-Instruct with a LoRA adapter, trained on the MacBook. The run to ship was picked by a rule written before training.',
    tech: ['LoRA', 'MLX', 'Qwen2.5-Coder'],
  },
  {
    title: 'Scored by code',
    text: 'Every answer is compiled, checked and measured against a reference part. A locked test set was opened once, at the end.',
    tech: ['eval harness', 'McNemar test'],
  },
  {
    title: 'Model in the browser',
    text: 'Both models exported to 8-bit ONNX and run on WebGPU in the visitor’s browser. No server answers a request.',
    tech: ['ONNX', 'onnxruntime-web', 'WebGPU'],
  },
  {
    title: 'Checks and slicer',
    text: 'OpenSCAD compiles in a Web Worker, four print checks run on the mesh, and the Kiri:Moto slicer makes G-code that is safety-checked before download.',
    tech: ['React', 'Vite', 'TypeScript', 'Three.js', 'WASM'],
  },
  {
    title: 'Backend and tools',
    text: 'A parts library in PostgreSQL with pgvector search, an API, an MCP server for the compile and check tools, and CI that tests and deploys every push.',
    tech: ['FastAPI', 'pgvector', 'Docker', 'MCP', 'GitHub Actions'],
  },
];

function Built() {
  return (
    <section className="home-block home-wrap" aria-labelledby="built-heading">
      <SectionHead num="03 · How it’s built" id="built-heading" title="From data to your browser">
        Trained on one MacBook (M4, 16 GB). Every step’s code is in the repo.
      </SectionHead>
      <ol className="home-steps">
        {STEPS.map((step, i) => (
          <li key={step.title} className="home-step">
            <span className="home-num">{i + 1}</span>
            <h3 className="display">{step.title}</h3>
            <p>{step.text}</p>
            <ul className="home-tech" aria-label="Tools">
              {step.tech.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
      <div className="home-links">
        <a className="home-btn" href={GITHUB}>
          Code on GitHub <span aria-hidden="true">→</span>
        </a>
        <a className="home-btn" href={HF_TRAINED}>
          Fine-tuned model on Hugging Face <span aria-hidden="true">→</span>
        </a>
        <a className="home-btn" href={METHOD}>
          Full results and method <span aria-hidden="true">→</span>
        </a>
      </div>
    </section>
  );
}

const EXAMPLE_CHIPS = [
  { id: 'phone_stand', label: 'Phone stand' },
  { id: 'wall_hook', label: 'Wall hook' },
  { id: 'cable_clip', label: 'Cable clip' },
  { id: 'test_cube', label: '20 mm test cube' },
];

function MakeBand() {
  return (
    <section className="home-block home-wrap" aria-labelledby="make-heading">
      <div className="home-maker">
        <div>
          <span className="home-num">04 · Make a part</span>
          <h2 id="make-heading" className="display">
            Just want to print something?
          </h2>
        </div>
        <div>
          <p>
            Open the maker: type a part, change its sizes with sliders, check it and slice it for your printer. The
            built-in examples open at once, with no download.
          </p>
          <div className="chips home-chips">
            <a className="home-btn home-btn-primary" href={links.make}>
              Open the maker <span aria-hidden="true">→</span>
            </a>
            {EXAMPLE_CHIPS.map((chip) => (
              <a key={chip.id} className="chip" href={links.part(chip.id)}>
                {chip.label}
              </a>
            ))}
            <a className="chip" href={links.make} onClick={goToExamples}>
              All examples
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
