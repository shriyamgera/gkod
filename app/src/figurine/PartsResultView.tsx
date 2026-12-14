import type { Report } from '@gkod/checks';
import { useEffect, useId, useMemo, useState } from 'react';
import { CheckList } from '../checks-ui/CheckList';
import { CheckIcon } from '../checks-ui/icons';
import { usePrinterReport } from '../checks-ui/printerReport';
import { StatusBox } from '../checks-ui/StatusBox';
import { onlyOverhang, overhangMark, problems } from '../checks-ui/wording';
import { Disclosure } from '../part/Disclosure';
import { downloadFile } from '../part/download';
import { WarningIcon } from '../part/LiveStatus';
import '../part/part.css';
import { checksAllowSlicing, pageBlock } from '../print-ui/format';
import { PrintPanel } from '../print-ui/PrintPanel';
import { links } from '../router';
import { slice } from '../slicer/client';
import { useChosenPrinter } from '../slicer/printerChoice';
import { printers } from '../slicer/printers';
import { Viewer } from '../viewer/Viewer';
import { figurineClient, type PartsSummary, type PartsView } from './api';
import { assemblyGuide, listOf, saggingPieces } from './assembly';
import { figurineChecker } from './checks';
import { HowMade, MadeFrom, slug } from './resultBits';
import { makeMode, meshes, type SavedJob } from './store';
import './figurine.css';

type View = PartsView | 'plate';

const VIEWS: { id: View; label: string }[] = [
  { id: 'assembled', label: 'Put together' },
  { id: 'exploded', label: 'Pieces apart' },
  { id: 'plate', label: 'Print plate' },
];

type Props = { saved: SavedJob; known: boolean; plate: ArrayBuffer; parts: PartsSummary; tookMs: number };

/** A figurine in pieces that print with no supports: the figure put together, pulled apart and on its plate, the
 * site's own checks on the plate, the slicer for the plate, and how to put it together. */
export function PartsResultView({ saved, known, plate, parts, tookMs }: Props) {
  const [view, setView] = useState<View>('assembled');
  const [views, setViews] = useState<Partial<Record<View, ArrayBuffer>>>(() => ({
    plate,
    ...(meshes.has(`${saved.jobId}:assembled`) ? { assembled: meshes.get(`${saved.jobId}:assembled`) } : {}),
    ...(meshes.has(`${saved.jobId}:exploded`) ? { exploded: meshes.get(`${saved.jobId}:exploded`) } : {}),
  }));
  const [viewProblem, setViewProblem] = useState<string | null>(null);
  const [checked, setChecked] = useState<{ report: Report | null } | null>(null);
  // every piece is made to print with no supports
  const [supports, setSupports] = useState(false);
  const printer = useChosenPrinter();
  const report = usePrinterReport(checked?.report ?? null, printer);
  const checking = checked === null;
  const steps = useMemo(() => assemblyGuide(parts), [parts]);
  const groupId = useId();

  // a view is fetched from the bridge the first time it is asked for
  useEffect(() => {
    if (views[view]) return;
    let alive = true;
    setViewProblem(null);
    void figurineClient.result(saved.jobId, view as PartsView).then((got) => {
      if (!alive) return;
      if (got.ok) {
        meshes.set(`${saved.jobId}:${view}`, got.stl);
        setViews((now) => ({ ...now, [view]: got.stl }));
      } else {
        setViewProblem(got.message);
      }
    });
    return () => {
      alive = false;
    };
  }, [view, views, saved.jobId]);

  useEffect(() => {
    let alive = true;
    void figurineChecker.check(plate.slice(0), printer.printable).then((result) => {
      if (alive) setChecked({ report: result });
    });
    return () => {
      alive = false;
    };
    // the printer only changes the fits-bed check, which usePrinterReport redoes without a new check
  }, [plate]);

  useEffect(() => () => figurineChecker.stop(), []);

  const pieces = parts.pieces.length;
  const height = known ? saved.settings.height : null;
  const fileName = `${slug(saved.title) || 'figurine'}${height ? `_${height}mm` : ''}_parts_plate.stl`;
  const shown = views[view] ?? null;
  const viewNote = viewProblem ?? (view === 'exploded' ? 'Fetching the pieces apart from the bridge' : 'Fetching the figure from the bridge');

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
            <span className="mono muted">Figurine in {pieces} pieces</span>
          </div>
        </div>
        <button type="button" className="button-main" onClick={() => downloadFile(plate, fileName)}>
          Download STL
          <svg width="16" height="18" viewBox="0 0 16 18" aria-hidden="true">
            <path d="M8 0v13M2 7l6 6 6-6M0 17h16" fill="none" stroke="currentColor" strokeWidth="2.2" />
          </svg>
        </button>
      </div>

      <div className="part-columns">
        <section className="part-view fig-parts-view" aria-label="Your figurine">
          <div className="view-pick" role="group" aria-labelledby={groupId}>
            <span id={groupId} className="visually-hidden">
              View
            </span>
            {VIEWS.map((item) => (
              <button key={item.id} type="button" aria-pressed={view === item.id} onClick={() => setView(item.id)}>
                {item.label}
              </button>
            ))}
          </div>
          <Viewer
            stl={shown}
            busy={view === 'plate' && checking}
            busyText="Checking"
            note={shown ? undefined : viewNote}
            // the checks' marks are on the plate, so only the plate shows them
            mark={view === 'plate' ? overhangMark(report) : null}
            outline={false}
          />
          <MadeFrom saved={saved} known={known} tookMs={tookMs} />
        </section>

        <aside className="part-side" aria-label="Print status, print options, assembly and notes">
          {checked && !checked.report && (
            <div className="part-problem" role="alert">
              <h2>The print checks could not run</h2>
              <p>This plate could not be checked here, so it cannot be sliced. Download the STL and check it in your own slicer.</p>
            </div>
          )}
          <PartsStatus report={report} busy={checking} parts={parts} />

          <section className="print fig-size" aria-label="Size">
            <div>
              <h2>Size</h2>
              <p className="print-help">
                {height ? `${height} mm tall when put together, chosen before making. ` : ''}The pieces are not rescaled
                here: their pegs and sockets fit to 0.2 mm. <a href={links.figurine}>Make it again at another height</a>
              </p>
            </div>
            {parts.plates !== null && parts.plates > 1 && (
              <p className="print-help fig-too-big">
                It needs {parts.plates} plates; only the first is here. Make it again smaller, so every piece fits one plate.
              </p>
            )}
          </section>

          <PrintPanel
            stl={plate}
            blocked={pageBlock(report, false)}
            title={`${saved.title} plate`}
            supports={supports}
            onSupportsChange={setSupports}
            checksOk={checking ? null : checksAllowSlicing(report, supports)}
            slice={slice}
            printers={printers}
          />

          <div className="part-details">
            <Disclosure title="Put it together" defaultOpen>
              {steps.length > 0 ? (
                <ol className="fig-guide">
                  {steps.map((step, k) => (
                    <li key={k}>{step.text}</li>
                  ))}
                </ol>
              ) : (
                <p className="muted">The engine said nothing about how the pieces join.</p>
              )}
              <p className="muted fig-small">Cuts are numbered from the bottom. Try each fit dry before you glue.</p>
            </Disclosure>
            <CheckList report={report} defaultOpen />
            <HowMade saved={saved} known={known} parts />
          </div>
        </aside>
      </div>
    </div>
  );
}

/** "Prints with no supports" when every piece passes; otherwise which piece still sags, in plain words. */
function PartsStatus({ report, busy, parts }: { report: Report | null; busy: boolean; parts: PartsSummary }) {
  if (!report) {
    return busy ? (
      <p className="status-checking">
        <span className="status-dot" aria-hidden="true" />
        Checking the pieces
      </p>
    ) : null;
  }
  const found = problems(report);
  if (found.length === 0) {
    return (
      <section className="status-box status-ok" aria-label="Print status">
        <div className="status-head">
          <h2 tabIndex={-1}>
            <CheckIcon size={20} />
            Prints with no supports
          </h2>
        </div>
        <p>
          {parts.pieces.length === 2 ? 'Both pieces are' : `All ${parts.pieces.length} pieces are`} solid, fit your
          printer, sit flat and need no supports. Print the plate, then put them together.
        </p>
        <p className="visually-hidden" aria-live="polite">
          Prints with no supports
        </p>
      </section>
    );
  }
  if (onlyOverhang(report)) {
    const names = saggingPieces(parts);
    const title =
      names.length === 0 ? 'A piece still sags' : names.length === 1 ? `${names[0]} still sags` : `${listOf(names)} still sag`;
    return (
      <section className="status-box status-fix" aria-label="Print status">
        <div className="status-head">
          <h2 tabIndex={-1}>
            <WarningIcon />
            {title}
          </h2>
        </div>
        <p>{found[0]!.detail}</p>
        <p>The other pieces need no supports. Turn on Print with supports below for this one, or make it again.</p>
        <p className="visually-hidden" aria-live="polite">
          {title}
        </p>
      </section>
    );
  }
  return <StatusBox report={report} busy={busy} canFix={false} noFix />;
}
