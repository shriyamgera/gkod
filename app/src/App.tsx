import { useEffect, useRef } from 'react';
import { findExample } from './examples';
import { modelStore } from './models/store';
import { jobMemory } from './figurine/store';
import { HomePage } from './home/HomePage';
import { ComparePage } from './pages/ComparePage';
import { FigurineJobPage, FigurinePage } from './pages/FigurinePage';
import { ModelPage } from './pages/ModelPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { NoticesPage } from './pages/NoticesPage';
import { PartPage } from './pages/PartPage';
import { MakePage } from './pages/MakePage';
import { useRoute, type Route } from './router';
import { Footer } from './shell/Footer';
import { Header } from './shell/Header';

function Page({ route }: { route: Route }) {
  switch (route.page) {
    case 'home':
      return <HomePage section={route.section} />;
    case 'make':
      return <MakePage />;
    case 'part':
      // a new key per part gives each one a fresh compile and a freshly framed view
      return <PartPage key={route.exampleId} exampleId={route.exampleId} />;
    case 'model':
      return <ModelPage key={route.modelId} modelId={route.modelId} />;
    case 'figurine':
      return <FigurinePage />;
    case 'figurineJob':
      return <FigurineJobPage key={route.jobId} jobId={route.jobId} />;
    case 'notices':
      return <NoticesPage />;
    case 'compare':
      return <ComparePage />;
    case 'notFound':
      return <NotFoundPage />;
  }
}

function pageTitle(route: Route): string {
  switch (route.page) {
    case 'home':
      return 'GKod: a small model, trained to design printable 3D parts';
    case 'make':
      return 'Make a part · GKod';
    case 'part':
      return `${findExample(route.exampleId)?.name ?? 'Page not found'} · GKod`;
    case 'model':
      return `${modelStore.get(route.modelId)?.title ?? 'Part not found'} · GKod`;
    case 'figurine':
      return 'Figurine · GKod';
    case 'figurineJob':
      return `${jobMemory.get(route.jobId)?.title ?? 'Figurine'} · GKod`;
    case 'notices':
      return 'Notices · GKod';
    case 'compare':
      return 'Before vs after training · GKod';
    case 'notFound':
      return 'Page not found · GKod';
  }
}

export function App() {
  const route = useRoute();
  const firstRoute = useRef(route);

  useEffect(() => {
    document.title = pageTitle(route);
    // after a screen change, focus goes to the new heading so screen readers announce it; a link to a part of the
    // home page focuses that part's heading instead (the home page does it)
    const toSection = route.page === 'home' && route.section !== null;
    if (route !== firstRoute.current && !toSection) document.querySelector<HTMLElement>('main h1')?.focus({ preventScroll: true });
  }, [route]);

  return (
    <div className="app">
      <a className="skip-link" href="#main" onClick={skipToMain}>
        Skip to content
      </a>
      <Header route={route} />
      <main id="main" tabIndex={-1}>
        <Page route={route} />
      </main>
      <Footer />
    </div>
  );
}

// A plain "#main" link would replace the hash route, so move focus by hand.
function skipToMain(event: React.MouseEvent) {
  event.preventDefault();
  document.getElementById('main')?.focus();
}
