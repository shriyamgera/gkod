import { describe, expect, it } from 'vitest';
import { links, parseRoute } from './router';

describe('parseRoute', () => {
  it('reads the home page from an empty or root hash', () => {
    expect(parseRoute('')).toEqual({ page: 'home', section: null });
    expect(parseRoute('#')).toEqual({ page: 'home', section: null });
    expect(parseRoute('#/')).toEqual({ page: 'home', section: null });
    expect(parseRoute(links.home)).toEqual({ page: 'home', section: null });
  });

  it('reads a part of the home page', () => {
    expect(parseRoute('#/results')).toEqual({ page: 'home', section: 'results' });
    expect(parseRoute('#/try/')).toEqual({ page: 'home', section: 'try' });
    expect(parseRoute(links.section('built'))).toEqual({ page: 'home', section: 'built' });
    expect(parseRoute('#/try/more')).toEqual({ page: 'notFound' });
  });

  it('reads the maker', () => {
    expect(parseRoute('#/make')).toEqual({ page: 'make' });
    expect(parseRoute('#/make/')).toEqual({ page: 'make' });
    expect(parseRoute(links.make)).toEqual({ page: 'make' });
    expect(parseRoute('#/make/x')).toEqual({ page: 'notFound' });
  });

  it('reads a part id', () => {
    expect(parseRoute('#/part/phone_stand')).toEqual({ page: 'part', exampleId: 'phone_stand' });
    expect(parseRoute('#/part/phone_stand/')).toEqual({ page: 'part', exampleId: 'phone_stand' });
  });

  it('reads a made part id', () => {
    expect(parseRoute('#/model/k3x9a1')).toEqual({ page: 'model', modelId: 'k3x9a1' });
    expect(parseRoute(links.model('a b'))).toEqual({ page: 'model', modelId: 'a b' });
    expect(parseRoute('#/model')).toEqual({ page: 'notFound' });
    expect(parseRoute('#/model/%E0%A4%A')).toEqual({ page: 'notFound' });
  });

  it('reads the notices page', () => {
    expect(parseRoute('#/notices')).toEqual({ page: 'notices' });
  });

  it('reads the before and after training screen', () => {
    expect(parseRoute('#/compare')).toEqual({ page: 'compare' });
    expect(parseRoute('#/compare/')).toEqual({ page: 'compare' });
    expect(parseRoute(links.compare)).toEqual({ page: 'compare' });
    expect(parseRoute('#/compare/abc')).toEqual({ page: 'notFound' });
  });

  it('reads the figurine screens: the picture, then a job by its bridge id', () => {
    const id = '9f1c0d6e2b8a4f37a1d5c3e7b9f20a64';
    expect(parseRoute('#/figurine')).toEqual({ page: 'figurine' });
    expect(parseRoute('#/figurine/')).toEqual({ page: 'figurine' });
    expect(parseRoute(links.figurineJob(id))).toEqual({ page: 'figurineJob', jobId: id });
    // the bridge's job ids are 32 hex characters; anything else is no job
    expect(parseRoute('#/figurine/abc')).toEqual({ page: 'notFound' });
    expect(parseRoute(`#/figurine/${id.toUpperCase()}`)).toEqual({ page: 'notFound' });
  });

  it('gives notFound for anything else', () => {
    expect(parseRoute('#/part')).toEqual({ page: 'notFound' });
    expect(parseRoute('#/part/a/b')).toEqual({ page: 'notFound' });
    expect(parseRoute('#/settings')).toEqual({ page: 'notFound' });
    expect(parseRoute('#/part/%E0%A4%A')).toEqual({ page: 'notFound' });
  });

  it('round-trips ids through links.part', () => {
    expect(parseRoute(links.part('wall hook'))).toEqual({ page: 'part', exampleId: 'wall hook' });
  });
});
