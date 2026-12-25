import { useState } from 'react';
import type { Param } from '../scad/types';
import type { Sizes } from './liveCompile';
import { SizeControl } from './SizeControl';

type Props = {
  params: Param[] | null;
  values: Sizes;
  // the part's own code failed, rather than the compiler failing to load or run
  codeFailed: boolean;
  onChange: (name: string, value: number) => void;
  onReset: () => void;
};

// A part with many sizes shows its first few; the rest are one press away.
const FIRST = 4;

export function SizesPanel({ params, values, codeFailed, onChange, onReset }: Props) {
  const [all, setAll] = useState(false);
  if (!params) {
    return (
      <p className="muted sizes-note">
        {codeFailed
          ? 'There are no sizes to change, because the code did not compile.'
          : 'The sizes appear once the model is made.'}
      </p>
    );
  }
  if (params.length === 0) return <p className="muted sizes-note">This part has no sizes to change.</p>;

  const long = params.length > FIRST + 1;
  return (
    <div className="sizes">
      {(long && !all ? params.slice(0, FIRST) : params).map((param) => (
        <SizeControl
          key={param.name}
          param={param}
          value={values[param.name] ?? param.value}
          onChange={(value) => onChange(param.name, value)}
        />
      ))}
      <div className="sizes-actions">
        {long && (
          <button type="button" className="button-quiet" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? 'Show fewer sizes' : `Show all ${params.length} sizes`}
          </button>
        )}
        <button type="button" className="button-quiet" onClick={onReset}>
          Reset sizes
        </button>
      </div>
    </div>
  );
}
