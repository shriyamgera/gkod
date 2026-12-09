// The browser copy of our model the site downloads: picked by the rule logged in ml/PICK_RULE.md (9 Dec) from the
// exports of ml/scripts/export-onnx.sh. The address comes from the build (VITE_GKOD_BROWSER_MODEL, a Hugging Face
// repo's resolve/main/ URL); with none, the engine is not offered.
export const BROWSER_MODEL = {
  id: 'gkod-browser',
  label: 'GKod 1.5B (browser copy)',
  base: (import.meta.env.VITE_GKOD_BROWSER_MODEL as string | undefined) ?? '',
  // a new copy gets a new name, so a browser never mixes the files of two copies
  cacheName: 'gkod-model-run1-s699-kqmixed',
  bytes: 1_150_000_000,
} as const;

export function sizeText(bytes: number): string {
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`;
}
