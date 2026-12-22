import type { EngineId } from '../engine';
import { BrowserModelPanel } from './BrowserModelPanel';
import { PairingPanel } from './PairingPanel';

type Props = {
  engine: EngineId;
  message?: string;
  onSet: () => void;
  onCancel: () => void;
  className?: string;
};

// What an engine needs before it can run: our model's download for the browser, or the pairing code of the bridge
// on this Mac. Our model on this Mac needs nothing.
export function CredentialPanel({ engine, message, onSet, onCancel, className = 'key-inline' }: Props) {
  if (engine === 'claude-code') {
    return (
      <section className={className} aria-label="Pairing code">
        <PairingPanel title="Pair with the bridge on this Mac" message={message} autoFocus onCodeSet={onSet} onCancel={onCancel} />
      </section>
    );
  }
  return (
    <section className={className} aria-label="Our model">
      <BrowserModelPanel autoFocus onReady={onSet} onCancel={onCancel} />
    </section>
  );
}
