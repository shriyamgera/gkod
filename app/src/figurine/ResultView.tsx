import type { Report } from '@gkod/checks';
import { useEffect, useMemo, useState } from 'react';
import { CheckList } from '../checks-ui/CheckList';
import { usePrinterReport } from '../checks-ui/printerReport';
import { StatusBox } from '../checks-ui/StatusBox';
import { viewerMark } from '../checks-ui/wording';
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
import { clampHeight, MAX_HEIGHT, MIN_HEIGHT, scaleStl, stlBounds, tallestThatFits } from './mesh';
import { HowMade, MadeFrom, slug } from './resultBits';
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
  const fileName = `${slug(saved.title) || 'figurine'}_${scaledHeight}mm.stl`;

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
          <MadeFrom saved={saved} known={known} tookMs={tookMs} />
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
            <HowMade saved={saved} known={known} />
          </div>
        </aside>
      </div>
    </div>
  );
}
