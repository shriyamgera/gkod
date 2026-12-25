import { useEffect, useState } from 'react';
import { CheckIcon, CrossIcon } from '../checks-ui/icons';
import { links, type Section } from '../router';
import { GITHUB, sameSection, showSection } from '../shell/Header';
import { BROWSER_COPIES, LOCKED_TEST, percent } from './numbers';
import { type Pair, pairs, statusOf } from './pairs';
import { TryLive } from './TryLive';
import './home.css';

// The home page, for someone with a few seconds: one saved request answered before and after training, the locked
// test's two numbers, a box to try the model, and everything else (data, training, scoring, tools) closed at the end.

const HF = 'https://huggingface.co/shriyamgera';
const METHOD = `${GITHUB}#the-fine-tuned-model`;

export function HomePage({ section }: { section: Section | null }) {
  // a link to a part of the page (#/results, #/try, #/built) opens it there, with its heading focused
  useEffect(() => {
    if (section) showSection(section);
  }, [section]);

  return (
    <div className="home">
      <div className="home-hero home-wrap">
        <h1 className="display" tabIndex={-1}>
          I trained a small model to design <em>printable</em> 3D parts
        </h1>
        <p className="home-lede">Type a part and it writes the 3D model. Here is one request, before and after training.</p>
        <Comparison />
        <div className="home-foot">
          <Stats />
          <a className="home-btn home-btn-primary" href={links.section('try')} onClick={(event) => sameSection(event, 'try')}>
            Try it yourself <span aria-hidden="true">↓</span>
          </a>
        </div>
      </div>
      <section className="home-block home-wrap" aria-labelledby="try-heading">
        <h2 id="try-heading" className="display" tabIndex={-1}>
          Try it yourself
        </h2>
        <TryLive />
      </section>
      <HowItWorks />
    </div>
  );
}

// One saved request with both answers, and chips for the other five.
function Comparison() {
  const [id, setId] = useState(pairs[0]!.id);
  const pair = pairs.find((p) => p.id === id) ?? pairs[0]!;

  return (
    <section className="home-compare" aria-labelledby="results-heading">
      <h2 id="results-heading" className="visually-hidden" tabIndex={-1}>
        Before and after training
      </h2>
      <p className="home-request" aria-live="polite">
        “{pair.request}”
      </p>
      <div className="home-pair">
        <Card pair={pair} which="base" />
        <Card pair={pair} which="trained" />
      </div>
      <div className="chips home-chips" role="group" aria-labelledby="pair-chips">
        <span className="muted" id="pair-chips">
          Picked examples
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

function Card({ pair, which }: { pair: Pair; which: 'base' | 'trained' }) {
  const side = pair[which];
  const status = statusOf(side);
  return (
    <article className={`home-card home-card-${which}`} aria-labelledby={`card-${which}`}>
      <h3 id={`card-${which}`} className="display">
        {which === 'base' ? 'Before training' : 'After training'}
      </h3>
      <div className="home-well">{side.picture ? <img src={side.picture} alt={side.alt} /> : <span className="muted">No part</span>}</div>
      <div className={status.ok ? 'home-verdict home-verdict-ok' : 'home-verdict home-verdict-no'}>
        {status.ok ? <CheckIcon size={18} /> : <CrossIcon size={18} />}
        <p>
          <strong>{status.title}</strong> <span>{status.detail}</span>
        </p>
      </div>
    </article>
  );
}

function Stats() {
  const stats = [
    { label: 'Ready to print', ...LOCKED_TEST.ready },
    { label: 'Exactly the right part', ...LOCKED_TEST.exact },
  ];
  return (
    <div className="home-stats" role="group" aria-labelledby="stats-note">
      {stats.map((stat) => (
        <p className="home-stat" key={stat.label}>
          <span className="home-stat-label">{stat.label}</span>
          <span className="home-stat-nums">
            <span className="visually-hidden">before training </span>
            <span className="home-from">{percent(stat.before)}</span>
            <span className="home-arrow" aria-hidden="true">
              →
            </span>
            <span className="visually-hidden">, after training </span>
            <span className="home-to">{percent(stat.after)}</span>
          </span>
        </p>
      ))}
      <p className="home-stat-note muted" id="stats-note">
        Before and after training, on {LOCKED_TEST.requests} locked test prompts
      </p>
    </div>
  );
}

const STEPS = [
  {
    title: 'Data',
    text: 'My own code generator wrote the training parts and their requests. Every part compiles and passes the print checks. No example was written by a model.',
  },
  {
    title: 'Training',
    text: 'Qwen2.5-Coder-1.5B-Instruct with a LoRA adapter, trained on one MacBook (M4, 16 GB).',
  },
  {
    title: 'Test',
    text: `${LOCKED_TEST.requests} prompts, locked away during training and scored once, by code. Ready to print: closed, fits the bed, sits flat, nothing that would sag. Exactly right: also every size correct and the same shape as the reference part.`,
  },
  {
    title: 'In your browser',
    text: `8-bit copies of both models run on your graphics chip. On ${BROWSER_COPIES.requests} practice requests, before and after training: ${BROWSER_COPIES.rows
      .map((row) => `${row.label} ${row.before} → ${row.after}`)
      .join(', ')}.`,
  },
];

// Closed until asked for: the summary, or the header's "How it works" (showSection opens it).
function HowItWorks() {
  return (
    <section className="home-block home-wrap" aria-labelledby="built-heading">
      <details className="home-how">
        <summary>
          <h2 id="built-heading" className="display" tabIndex={-1}>
            How it works
          </h2>
        </summary>
        <dl>
          {STEPS.map((step) => (
            <div key={step.title}>
              <dt>{step.title}</dt>
              <dd>{step.text}</dd>
            </div>
          ))}
          <div>
            <dt>Built with</dt>
            <dd>
              TypeScript, React, Vite, Three.js, OpenSCAD, ONNX Runtime Web, WebGPU, Kiri:Moto, MLX, FastAPI, PostgreSQL with
              pgvector, Docker, MCP and GitHub Actions.
            </dd>
          </div>
        </dl>
        <p className="home-links">
          <a href={GITHUB}>Code</a>
          <a href={METHOD}>Full results and method</a>
          <a href={`${HF}/gkod-1.5b-browser-int8`}>Trained model</a>
          <a href={`${HF}/qwen2.5-coder-1.5b-instruct-browser-int8`}>Untrained model</a>
          <a href={links.compare}>Check the saved answers</a>
        </p>
      </details>
    </section>
  );
}
