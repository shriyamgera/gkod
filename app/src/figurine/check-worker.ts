/// <reference lib="webworker" />
import { type Bed, checkStl, type Report } from '@gkod/checks';

// The print checks for a figurine, off the page's thread: a mesh of 300,000 triangles takes a few seconds.
export type CheckRequest = { id: number; stl: ArrayBuffer; bed: Bed };
export type CheckReply = { id: number; ok: true; report: Report } | { id: number; ok: false; error: string };

const scope = self as unknown as DedicatedWorkerGlobalScope;

scope.onmessage = ({ data }: MessageEvent<CheckRequest>) => {
  let reply: CheckReply;
  try {
    reply = { id: data.id, ok: true, report: checkStl(data.stl, { bed: data.bed }) };
  } catch (thrown) {
    reply = { id: data.id, ok: false, error: thrown instanceof Error ? thrown.message : String(thrown) };
  }
  scope.postMessage(reply);
};
