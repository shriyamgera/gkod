import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { BridgeHealth, BridgeState, BrowserModelState, ModelState } from '../engine';
import { engineSettings } from '../engine';
import { EnginePicker } from './EnginePicker';

// What the three engines look like on this computer, set by each test.
const seen: { browser: BrowserModelState; bridge: BridgeState; model: ModelState } = {
  browser: { status: 'absent' },
  bridge: { status: 'unknown' },
  model: { status: 'unknown' },
};

vi.mock('../engine', async (original) => ({
  ...(await original<typeof import('../engine')>()),
  useBrowserModel: () => seen.browser,
  useBridgeStatus: () => seen.bridge,
  useModelStatus: () => seen.model,
}));

// the figurine part of the answer plays no part here
const bridgeHealth = { claudeFound: true, claudeVersion: '2.1.276', loggedIn: true, toolsFound: true, busy: false } as BridgeHealth;
const modelHealth = { model: 'run1-s699', on: true, ready: true, busy: false };

const render = (busy = false) => renderToStaticMarkup(<EnginePicker busy={busy} />);
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
const radios = (html: string) => [...html.matchAll(/<input type="radio"[^>]*>/g)].map((match) => match[0]);

afterEach(() => {
  seen.browser = { status: 'absent' };
  seen.bridge = { status: 'unknown' };
  seen.model = { status: 'unknown' };
  engineSettings.setEngine('browser');
});

describe('EnginePicker', () => {
  it('shows our model in this browser as a single line when it is the only engine', () => {
    const html = render();
    expect(radios(html)).toHaveLength(0);
    expect(text(html)).toContain('Engine: GKod model, fine-tuned, runs in this browser');
    expect(text(html)).toContain('Downloads once');
    expect(text(html)).not.toMatch(/Gemini|key/i);
  });

  it('says plainly when this browser has no WebGPU', () => {
    seen.browser = { status: 'unsupported' };
    expect(text(render())).toContain('Our model needs WebGPU');
  });

  it('offers to remove a downloaded model', () => {
    seen.browser = { status: 'cached' };
    const html = render();
    expect(text(html)).toContain('Downloaded.');
    expect(html).toMatch(/<button[^>]*>Remove it \(/);
  });

  it('becomes a choice in a fieldset once an engine on this Mac answers, with ours chosen', () => {
    seen.model = { status: 'found', health: modelHealth };
    seen.bridge = { status: 'found', health: bridgeHealth };
    const html = render();
    expect(html).toMatch(/<fieldset[^>]*><legend[^>]*>Engine<\/legend>/);
    expect(text(html)).toContain('GKod model (in this browser) GKod model (on this Mac) Claude Code (on this Mac)');
    const all = radios(html);
    expect(all).toHaveLength(3);
    expect(all[0]).toContain('value="browser"');
    expect(all[0]).toContain('checked');
    expect(all.slice(1).some((radio) => radio.includes('checked'))).toBe(false);
  });

  it('turns the choice off while a part is being made', () => {
    seen.model = { status: 'found', health: modelHealth };
    expect(radios(render(true)).every((radio) => radio.includes('disabled'))).toBe(true);
  });

  it('keeps the engine in use on the list, even when it is not found', () => {
    engineSettings.setEngine('gkod');
    const html = render();
    expect(text(html)).toContain('GKod model (in this browser) GKod model (on this Mac)');
    expect(radios(html).find((radio) => radio.includes('value="gkod"'))).toContain('checked');
  });

  it('says what is known about our model on this Mac', () => {
    engineSettings.setEngine('gkod');
    seen.browser = { status: 'unsupported' };
    seen.model = { status: 'found', health: modelHealth };
    const html = render();
    expect(text(html)).toContain('Engine: GKod model, fine-tuned, on this Mac');
    expect(text(html)).toContain('GKod model found: run1-s699.');
  });

  it('gives Claude Code its model menu and the bridge line', () => {
    engineSettings.setEngine('claude-code');
    seen.bridge = { status: 'found', health: bridgeHealth };
    const html = render();
    expect(text(html)).toContain('Bridge found: Claude Code 2.1.276. Make a part to pair.');
    expect(html).toMatch(/<label for="[^"]+">Model<\/label><select/);
    expect(text(html)).toContain('Sonnet (faster)');
  });

  it('shows no look-for buttons to a visitor of the public site', () => {
    expect(render()).not.toContain('Look for');
  });
});
