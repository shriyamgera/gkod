import { useEffect, useState } from 'react';

// The parts of the home page a link can open on.
export const SECTIONS = ['results', 'try', 'built'] as const;
export type Section = (typeof SECTIONS)[number];

export type Route =
  | { page: 'home'; section: Section | null }
  | { page: 'make' }
  | { page: 'part'; exampleId: string }
  | { page: 'model'; modelId: string }
  | { page: 'figurine' }
  | { page: 'figurineJob'; jobId: string }
  | { page: 'notices' }
  | { page: 'compare' }
  | { page: 'notFound' };

// GitHub Pages has no rewrites, so the route lives in the hash: "#/" (the home page: one request before and after
// training, a box to try the model, how it works), "#/results", "#/try" and "#/built" (the home page, at that section),
// "#/make" (the maker: a prompt, the engine and the examples), "#/part/<id>", "#/model/<id>", "#/notices", "#/compare"
// (the untrained model and ours on one request, side by side, or their saved answers), and for figurines "#/figurine"
// (the picture and its settings) and "#/figurine/<job id>" (making it, then the result).
export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, '').replace(/\/+$/, '');
  if (path === '') return { page: 'home', section: null };
  const section = SECTIONS.find((name) => path === `/${name}`);
  if (section) return { page: 'home', section };
  if (path === '/make') return { page: 'make' };
  if (path === '/notices') return { page: 'notices' };
  if (path === '/figurine') return { page: 'figurine' };
  if (path === '/compare') return { page: 'compare' };
  const job = /^\/figurine\/([0-9a-f]{32})$/.exec(path);
  if (job?.[1]) return { page: 'figurineJob', jobId: job[1] };
  const match = /^\/(part|model)\/([^/]+)$/.exec(path);
  if (!match?.[2]) return { page: 'notFound' };
  let id: string;
  try {
    id = decodeURIComponent(match[2]);
  } catch {
    return { page: 'notFound' };
  }
  return match[1] === 'part' ? { page: 'part', exampleId: id } : { page: 'model', modelId: id };
}

export const links = {
  home: '#/',
  section: (section: Section) => `#/${section}`,
  make: '#/make',
  notices: '#/notices',
  figurine: '#/figurine',
  compare: '#/compare',
  figurineJob: (jobId: string) => `#/figurine/${jobId}`,
  part: (exampleId: string) => `#/part/${encodeURIComponent(exampleId)}`,
  model: (modelId: string) => `#/model/${encodeURIComponent(modelId)}`,
};

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      setRoute(parseRoute(window.location.hash));
      window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}
