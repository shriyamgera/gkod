import { useEffect, useState } from 'react';

export type Route =
  | { page: 'start' }
  | { page: 'part'; exampleId: string }
  | { page: 'model'; modelId: string }
  | { page: 'figurine' }
  | { page: 'figurineJob'; jobId: string }
  | { page: 'notices' }
  | { page: 'compare' }
  | { page: 'notFound' };

// GitHub Pages has no rewrites, so the route lives in the hash: "#/", "#/part/<id>", "#/model/<id>", "#/notices",
// "#/compare" (the untrained model and ours on one request, side by side), and for figurines "#/figurine" (the picture
// and its settings) and "#/figurine/<job id>" (making it, then the result).
export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, '').replace(/\/+$/, '');
  if (path === '') return { page: 'start' };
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
  start: '#/',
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
