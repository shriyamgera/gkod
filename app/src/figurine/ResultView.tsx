import type { Report } from '@gkod/checks';
import { useEffect, useMemo, useState } from 'react';
import { CheckList } from '../checks-ui/CheckList';
import { usePrinterReport } from '../checks-ui/printerReport';
import { StatusBox } from '../checks-ui/StatusBox';
import { viewerMark } from '../checks-ui/wording';
import { Disclosure } from '../part/Disclosure';
import { downloadFile } from '../part/download';
import { SizeControl } from '../part/SizeControl';
import '../part/part.css';
import { checksAllowSlicing, pageBlock } from '../print-ui/format';
import { PrintPanel } from '../print-ui/PrintPanel';
import { links } from '../router';
import { slice } from '../slicer/client';
import { useChosenPrinter } from '../slicer/printerChoice';
import { printers } from '../slicer/printers';
import { Viewer } from '../viewer/Viewer';
import { figurineChecker } from './checks';
import { FIGURINE_ENGINES, modelName } from './engines';
import { clampHeight, MAX_HEIGHT, MIN_HEIGHT, scaleStl, stlBounds, tallestThatFits } from './mesh';
import { formatDuration } from './progress';
import { jobPictures } from './startJob';
import { makeMode, type SavedJob } from './store';
import './figurine.css';

// a dragged height is scaled and checked again once it has rested this long
const SETTLE_MS = 350;

// known: false for a job this browser did not start, whose engine and settings the page cannot tell
type Props = { saved: SavedJob; known: boolean; stl: ArrayBuffer; tookMs: number };

/** The finished figurine: the site's own viewer, print checks and slicer on the mesh the bridge sent. */
export function ResultView({ saved, known, stl, tookMs }: Props) {
  const bounds = useMemo(() => stlBounds(stl), [stl]);
  const madeHeight = Math.round(bounds.size[2]);
  const [height, setHeight] = useState(() => clampHeight(madeHeight) ?? madeHeight);
  // the mesh is scaled once a dragged height rests: a real figurine has some 300,000 triangles
  const [scaledHeight, setScaledHeight] = useState(height);
  const scaled = useMemo(() => scaleStl(stl, scaledHeight / bounds.size[2], bounds), [stl, bounds, scaledHeight]);
  const [checked, setChecked] = useState<{ report: Report | null; height: number } | null>(null);
  // a figurine almost always has overhangs, so it is sliced with supports unless the visitor says otherwise
  const [supports, setSupports] = useState(true);
  const [said, setSaid] = useState('');
  const printer = useChosenPrinter();
  const checking = checked?.height !== height;
  const report = usePrinterReport(checked?.report ?? null, printer);

  useEffect(() => {
    if (height === scaledHeight) return;
    const timer = setTimeout(() => setScaledHeight(height), SETTLE_MS);
    return () => clearTimeout(timer);
  }, [height, scaledHeight]);

  useEffect(() => {
    let alive = true;
    void figurineChecker.check(scaled.slice(0), printer.printable).then((result) => {
      if (alive) setChecked({ report: result, height: scaledHeight });
    });
    return () => {
      alive = false;
    };
    // the printer only changes the fits-bed check, which usePrinterReport redoes without a new check
  }, [scaled]);

  useEffect(() => () => figurineChecker.stop(), []);

  const k = height / bounds.size[2];
  const footprint = `${Math.round(bounds.size[0] * k)} × ${Math.round(bounds.size[1] * k)} mm`;
  const tallest = tallestThatFits(bounds.size, printer.printable);
  const fits = height <= tallest;
  const engine = FIGURINE_ENGINES[saved.settings.engine];
  const model = modelName(saved.settings.engine, saved.views.length);
  const picture = jobPictures.get(saved.jobId) ?? saved.thumb;
  const fileName = `${slug(saved.title) || 'figurine'}_${scaledHeight}mm.stl`;
  const views = saved.views.length;

  function changeHeight(next: number) {
    const value = clampHeight(next);
    if (value === null || value === height) return;
    setHeight(value);
    setSaid(`Height ${value} mm.`);
  }

  function download() {
    downloadFile(scaled, fileName);
  }

  return (
    <div className="part">
      <div className="part-head">
        <div className="part-heading">
          <a className="back-link" href={links.start} onClick={() => makeMode.set('figurine')}>
            ← New figurine
          </a>
          <div className="part-title">
            <h1 className="display" tabIndex={-1}>
              {saved.title}
            </h1>
            <span className="mono muted">Figurine · Version 1</span>
          </div>
        </div>
        <button type="button" className="button-main" onClick={download}>
          Download STL
          <svg width="16" height="18" viewBox="0 0 16 18" aria-hidden="true">
            <path d="M8 0v13M2 7l6 6 6-6M0 17h16" fill="none" stroke="currentColor" strokeWidth="2.2" />
          </svg>
        </button>
      </div>

      <div className="part-columns">
        <section className="part-view" aria-label="Your figurine">
          <Viewer stl={scaled} busy={checking} busyText="Checking" mark={viewerMark(report, supports)} outline={false} />
          <div className="made-from">
            {picture && <img src={picture} alt="" />}
            <p>
              <strong>{picture ? 'Made from this picture' : 'Made from your picture'}</strong>
              <br />
              <span className="muted">
                {known ? (
                  <>
                    {saved.fromPicture || !saved.pictureName ? 'Your picture' : `Your picture (${saved.pictureName})`}
                    {views > 0 ? ` and ${views} extra view${views > 1 ? 's' : ''}` : ''}, then {model} on the owner's Mac in{' '}
                    {formatDuration(tookMs / 1000)}
                  </>
                ) : (
                  `On the owner's Mac in ${formatDuration(tookMs / 1000)}. It was started in another browser, so how it was made is not known here.`
                )}
              </span>
            </p>
            <a className="eu-quiet" href={links.figurine}>
              Try another picture
            </a>
          </div>
        </section>

        <aside className="part-side" aria-label="Print status, size, print options and notes">
          {checked && !checked.report && !checking && (
            <div className="part-problem" role="alert">
              <h2>The print checks could not run</h2>
              <p>This mesh could not be checked here, so it cannot be sliced. Download the STL and check it in your own slicer.</p>
            </div>
          )}
          <StatusBox
            report={report}
            busy={checking}
            canFix={false}
            noFix
            supportsChosen={supports}
            onSupports={() => setSupports(!supports)}
          />

          <section className="print fig-size" aria-label="Size">
            <div>
              <h2>Size</h2>
              <p className="print-help">GKod's own step, on top of the open model's shape. Every change is checked again.</p>
            </div>
            <SizeControl
              param={{ name: 'height', value: height, min: MIN_HEIGHT, max: MAX_HEIGHT, step: 1, caption: 'Plinth included (mm)' }}
              value={height}
              onChange={changeHeight}
            />
            <p className={fits ? 'print-help' : 'print-help fig-too-big'}>
              Footprint {footprint}. Up to {tallest} mm tall fits the {printer.printable.x} × {printer.printable.y} mm bed. A new
              height scales it here and runs the checks again.
            </p>
            <p className="visually-hidden" aria-live="polite">
              {said}
            </p>
          </section>

          <PrintPanel
            stl={scaled}
            blocked={pageBlock(report, false)}
            title={saved.title}
            supports={supports}
            onSupportsChange={setSupports}
            checksOk={checking ? null : checksAllowSlicing(report, supports)}
            slice={slice}
            printers={printers}
          />

          <div className="part-details">
            <CheckList report={report} defaultOpen />
            <Disclosure title="How this was made" defaultOpen>
              <ul className="notes">
                <li>
                  <b>Made by open models, not by GKod's own model.</b> Picture: your own. Cut-out: rembg with U2-Net (MIT,
                  Apache-2.0). 3D shape:{' '}
                  {!known
                    ? "the engine on the owner's Mac: TRELLIS.2 by Microsoft (MIT), or Hunyuan3D-2 by Tencent for the owner's own prints"
                    : saved.settings.engine === 'trellis'
                    ? "TRELLIS.2 by Microsoft (MIT), with Meta's DINOv3 image model (its licence bans military use)"
                    : `${model} by Tencent, for the owner's own prints only`}
                  . Clean-up
                  {known ? `, ${saved.settings.mode === 'flat' ? 'the pose' : 'plinth'}${saved.settings.carve ? ', the carved lines' : ''}` : ''}{' '}
                  and checks: GKod's own code.
                </li>
                <li>
                  <b>Runs on the owner's Mac.</b> The 3D step needs it switched on, so figurines are sometimes not
                  available. Parts never need it.
                </li>
                <li>
                  {!known ? (
                    <>
                      <b>Licence.</b> It depends on the engine that made it: see the <a href={links.notices}>notices</a>.
                      Your pictures and figurines are never used to train GKod's models.
                    </>
                  ) : engine.ownerOnly ? (
                    <>
                      <b>Licence.</b> Hunyuan's licence covers the owner's own prints only, so this choice never appears on
                      the public site. Its figurines never train any model.
                    </>
                  ) : (
                    <>
                      <b>Licence.</b> The file is free for you to print and share. If the picture shows someone else's
                      character, their rights still apply. Your pictures and figurines are never used to train GKod's
                      models.
                    </>
                  )}
                </li>
              </ul>
            </Disclosure>
          </div>
        </aside>
      </div>
    </div>
  );
}

function slug(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .slice(0, 40)
    .replace(/^_+|_+$/g, '');
}
