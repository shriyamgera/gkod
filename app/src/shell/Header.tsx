import type { MouseEvent } from 'react';
import { PROMPT_ID } from '../engine-ui/PromptBox';
import { links, type Route, type Section } from '../router';

export const GITHUB = 'https://github.com/shriyamgera/gkod';

const making = (route: Route) => route.page === 'make' || route.page === 'figurine' || route.page === 'figurineJob';

export function Header({ route }: { route: Route }) {
  // On the maker the link is already "here", so it moves focus to the prompt instead.
  function onMake(event: MouseEvent) {
    if (route.page !== 'make') return;
    event.preventDefault();
    window.scrollTo(0, 0);
    document.getElementById(PROMPT_ID)?.focus();
  }

  return (
    <header className="site-header">
      <a className="wordmark" href={links.home} aria-label="GKod, home">
        GKOD
      </a>
      <nav className="site-nav" aria-label="Main">
        <a
          href={links.section('built')}
          onClick={(event) => sameSection(event, 'built')}
          aria-current={route.page === 'home' && route.section === 'built' ? 'location' : undefined}
        >
          How it works
        </a>
        <a className="site-nav-wide" href={GITHUB}>
          GitHub
        </a>
        <a href={links.make} onClick={onMake} aria-current={making(route) ? 'page' : undefined}>
          Make a part
        </a>
      </nav>
    </header>
  );
}

// A link to the section the address already names makes no hashchange, so it scrolls there itself.
export function sameSection(event: MouseEvent, section: Section) {
  if (window.location.hash !== links.section(section)) return;
  event.preventDefault();
  showSection(section);
}

/** Scrolls a home page section into view, opened if it was closed, and moves focus to its heading. */
export function showSection(section: Section) {
  const heading = document.getElementById(`${section}-heading`);
  if (!heading) return;
  const closed = heading.closest('details');
  if (closed) closed.open = true;
  heading.scrollIntoView({ block: 'start' });
  heading.focus({ preventScroll: true });
}

let examplesAsked = false;

/** Opens the maker at its list of examples (or scrolls there when it is already open). */
export function goToExamples(event: MouseEvent) {
  event.preventDefault();
  if (window.location.hash === links.make) {
    focusExamples();
    return;
  }
  examplesAsked = true;
  window.location.hash = links.make;
}

// Called by the maker once it is on the page.
export function showExamplesIfAsked() {
  if (!examplesAsked) return;
  examplesAsked = false;
  // runs after the app has focused the new screen's heading
  queueMicrotask(focusExamples);
}

function focusExamples() {
  const heading = document.getElementById('examples');
  if (!heading) return;
  heading.scrollIntoView({ block: 'start' });
  heading.focus({ preventScroll: true });
}
