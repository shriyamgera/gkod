import { type ChangeEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { type FigurinePicture, prepareFigurinePicture } from './picture';

export const ACCEPT = 'image/png,image/jpeg,image/webp';

/** A hidden file field, the reading state and any problem, for every place a figurine picture is chosen. */
export function usePicturePicker(onPicked: (picture: FigurinePicture) => void) {
  const input = useRef<HTMLInputElement>(null);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState('');

  async function choose(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    // cleared so picking the same file again still fires a change
    event.target.value = '';
    if (!file) return;
    setReading(true);
    setError(null);
    setSaid('Reading the picture');
    try {
      const picture = await prepareFigurinePicture(file);
      onPicked(picture);
      setSaid('Picture added');
    } catch (problem) {
      const message = problem instanceof Error ? problem.message : 'Could not read this picture.';
      setError(message);
      setSaid(message);
    } finally {
      setReading(false);
    }
  }

  const field = <input ref={input} type="file" accept={ACCEPT} hidden onChange={(event) => void choose(event)} />;
  return { field, open: () => input.current?.click(), reading, error, said, setSaid };
}

export function CameraIcon() {
  return (
    <svg width="22" height="18" viewBox="0 0 22 18" aria-hidden="true">
      <path d="M1 4h5l2-3h6l2 3h5v13H1z" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <circle cx="11" cy="10" r="4" fill="none" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  );
}

type Props = { picture: FigurinePicture | null; onChange: (picture: FigurinePicture | null) => void };

/** The picture button in the start screen's prompt bar, in figurine mode. */
export function FigurinePhotoButton({ picture, onChange }: Props) {
  const moveFocus = useRef(false);
  const picker = usePicturePicker((chosen) => {
    moveFocus.current = true;
    onChange(chosen);
  });
  const addButton = useRef<HTMLButtonElement>(null);
  const removeButton = useRef<HTMLButtonElement>(null);
  const id = useId();

  // the button that was pressed goes away, so focus moves to the one that takes its place
  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    (picture ? removeButton : addButton).current?.focus();
  }, [picture]);

  let content: ReactNode;
  if (picture) {
    const side = 48;
    const scale = side / Math.max(picture.width, picture.height, 1);
    content = (
      <div className="photo-chosen">
        <img src={picture.url} alt="Your picture" width={Math.round(picture.width * scale)} height={Math.round(picture.height * scale)} />
        <button
          ref={removeButton}
          type="button"
          className="eu-quiet photo-remove"
          onClick={() => {
            moveFocus.current = true;
            onChange(null);
            picker.setSaid('Picture removed');
          }}
        >
          Remove
          <span className="visually-hidden"> the picture</span>
        </button>
      </div>
    );
  } else {
    content = (
      <button
        ref={addButton}
        type="button"
        className="photo-add"
        onClick={picker.reading ? undefined : picker.open}
        aria-disabled={picker.reading ? true : undefined}
        aria-describedby={picker.error ? `${id}-error` : undefined}
      >
        <CameraIcon />
        {picker.reading ? 'Reading the picture…' : 'Add a picture'}
      </button>
    );
  }

  return (
    <div className="photo">
      {picker.field}
      {content}
      {picker.error && (
        <p id={`${id}-error`} className="photo-error">
          {picker.error}
        </p>
      )}
      <p role="status" className="visually-hidden">
        {picker.said}
      </p>
    </div>
  );
}
