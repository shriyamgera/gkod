import { type ElementType, useEffect, useRef } from 'react';
import { BROWSER_MODEL, browserModelStatus, sizeText, useBrowserModel } from '../engine';

type Props = {
  title?: string;
  titleAs?: ElementType;
  // called once the model is downloaded and ready, or found in the cache (once per panel)
  onReady?: () => void;
  onCancel?: () => void;
  autoFocus?: boolean;
};

const README = 'https://github.com/shriyamgera/gkod/blob/main/ml/README.md#our-model-in-the-browser';

// Our model in this browser: download it once, watch it arrive, then it is ready; or take it out again.
export function BrowserModelPanel({ title = 'Download our model once', titleAs: Title = 'h3', onReady, onCancel, autoFocus = false }: Props) {
  const state = useBrowserModel(browserModelStatus);
  const size = sizeText(BROWSER_MODEL.bytes);
  const told = useRef(false);
  const main = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (state.status === 'checking') void browserModelStatus.check();
  }, [state.status]);

  useEffect(() => {
    if (autoFocus) main.current?.focus();
  }, [autoFocus]);

  useEffect(() => {
    if (onReady && !told.current && (state.status === 'ready' || state.status === 'cached')) {
      told.current = true;
      onReady();
    }
  }, [state.status, onReady]);

  function download() {
    browserModelStatus.load().catch(() => undefined);
  }

  if (state.status === 'off' || state.status === 'unsupported') {
    return (
      <div className="key-panel browser-panel">
        <p className="key-message">Our model runs in browsers with WebGPU (recent Chrome, Edge and Safari). This browser has none, so open GKod in one of those. The examples work in any browser.</p>
      </div>
    );
  }

  if (state.status === 'downloading') {
    const done = state.total ? Math.round((100 * state.loaded) / state.total) : null;
    return (
      <div className="key-panel browser-panel">
        <div className="browser-progress-line mono">
          <span id="browser-download-label">Downloading our model</span>
          <span>
            {sizeText(state.loaded)} of {state.total ? sizeText(state.total) : size}
          </span>
        </div>
        <progress className="browser-progress" aria-labelledby="browser-download-label" max={100} value={done ?? undefined} />
        <p className="muted">You can close this; the download keeps going while this tab is open.</p>
        <div className="key-actions">
          <button type="button" className="eu-quiet" onClick={() => browserModelStatus.stopDownload()}>
            Stop the download
          </button>
        </div>
      </div>
    );
  }

  if (state.status === 'starting') {
    return (
      <div className="key-panel browser-panel">
        <p role="status" className="muted">
          Starting our model on this computer’s graphics chip…
        </p>
      </div>
    );
  }

  if (state.status === 'ready' || state.status === 'cached') {
    return (
      <div className="key-panel browser-panel">
        <p role="status" className="browser-ready">
          {state.status === 'ready'
            ? `Our model is ready on this computer (${state.gpu}). Type a part and it writes the code here, offline.`
            : 'Our model is downloaded. It starts on this computer’s graphics chip when you make a part.'}
        </p>
        <div className="key-actions">
          <button type="button" className="eu-quiet" onClick={() => browserModelStatus.forget()}>
            Remove it from this browser ({size})
          </button>
          {onCancel && (
            <button type="button" className="eu-quiet" onClick={onCancel}>
              Close
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="key-panel browser-panel">
      <Title className="key-title">{title}</Title>
      {state.status === 'error' && (
        <p role="alert" className="key-message">
          The download or start failed: {state.message}
        </p>
      )}
      <p>
        About {size}. Your browser keeps it, so the next visit starts at once. A part takes about 15 s on a recent laptop.
        Nothing you type leaves this computer.
      </p>
      <div className="key-actions">
        <button ref={main} type="button" className="eu-main" aria-disabled={state.status === 'checking' ? true : undefined} onClick={state.status === 'checking' ? undefined : download}>
          {state.status === 'error' ? 'Try again' : `Download our model (${size})`}
        </button>
        {onCancel && (
          <button type="button" className="eu-quiet" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
      <p className="muted browser-note">
        An 8-bit copy of the model we tested, made for the browser. On 50 practice requests it made the same 9 exact parts
        and 50 ready to print, as the tested model did; details in the{' '}
        <a href={README} target="_blank" rel="noreferrer">
          model notes
          <span className="visually-hidden"> (opens in a new tab)</span>
        </a>
        .
      </p>
    </div>
  );
}
