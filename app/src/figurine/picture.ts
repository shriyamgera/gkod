import { bytesToBase64, fitSize } from '../engine/image';
import type { BridgePicture } from './api';

// A figurine's pictures go to the bridge on this Mac, which takes a JPEG or PNG of at most 4 MB, 64 to 4096 pixels a
// side. A PNG stays a PNG, so a picture already cut out keeps its clear background (the engine then skips the
// cut-out); anything else becomes a JPEG on white.

export const MAX_INPUT_BYTES = 25 * 1024 * 1024;
export const MAX_BRIDGE_BYTES = 4 * 1024 * 1024;
export const MIN_SIDE = 64;
// big enough for every engine (they work at 512 to 1024 pixels), small enough to send quickly
export const MAX_SIDE = 2048;
const JPEG_QUALITY = 0.9;
const THUMB_SIDE = 240;

export const PICTURE_MESSAGES = {
  notImage: 'That file is not a picture. Use a JPEG or PNG image.',
  tooBig: 'That picture is over 25 MB. Pick a smaller one.',
  tooSmall: `That picture is too small. Each side needs at least ${MIN_SIDE} pixels.`,
  unreadable: 'That picture could not be opened. Use a JPEG or PNG image.',
} as const;

export type FigurinePicture = BridgePicture & {
  width: number;
  height: number;
  name: string;
  // for showing it on the page
  url: string;
};

/** A plain message when the file cannot be a usable picture, before it is opened; else null. */
export function pictureFileProblem(file: { size: number; type: string }): string | null {
  if (file.type && !file.type.startsWith('image/')) return PICTURE_MESSAGES.notImage;
  if (file.size === 0) return PICTURE_MESSAGES.unreadable;
  if (file.size > MAX_INPUT_BYTES) return PICTURE_MESSAGES.tooBig;
  return null;
}

/** A plain message when the picture's sides are too small for the bridge; else null. */
export function pictureSizeProblem(width: number, height: number): string | null {
  return Math.min(width, height) < MIN_SIDE ? PICTURE_MESSAGES.tooSmall : null;
}

/** The sides to send: the long side at most maxSide, and the short side never under MIN_SIDE. */
export function sendSize(width: number, height: number, maxSide = MAX_SIDE): { width: number; height: number } {
  const fitted = fitSize(width, height, maxSide);
  const short = Math.min(fitted.width, fitted.height);
  if (short >= MIN_SIDE) return fitted;
  const k = MIN_SIDE / Math.min(width, height);
  return { width: Math.round(width * k), height: Math.round(height * k) };
}

type Canvas = OffscreenCanvas | HTMLCanvasElement;

function canvasOf(width: number, height: number): Canvas {
  if (typeof OffscreenCanvas !== 'undefined') return new OffscreenCanvas(width, height);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

async function encode(canvas: Canvas, type: string, quality?: number): Promise<Blob> {
  if ('convertToBlob' in canvas) return canvas.convertToBlob({ type, quality });
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error(PICTURE_MESSAGES.unreadable))), type, quality),
  );
}

async function draw(bitmap: ImageBitmap, width: number, height: number, png: boolean): Promise<Blob> {
  const canvas = canvasOf(width, height);
  const context = canvas.getContext('2d') as CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null;
  if (!context) throw new Error(PICTURE_MESSAGES.unreadable);
  if (!png) {
    // JPEG has no transparency
    context.fillStyle = '#fff';
    context.fillRect(0, 0, width, height);
  }
  context.imageSmoothingQuality = 'high';
  context.drawImage(bitmap, 0, 0, width, height);
  return png ? encode(canvas, 'image/png') : encode(canvas, 'image/jpeg', JPEG_QUALITY);
}

/** Reads a chosen picture and makes it ready for the bridge. Rejects with a plain message. */
export async function prepareFigurinePicture(file: File): Promise<FigurinePicture> {
  const problem = pictureFileProblem(file);
  if (problem) throw new Error(problem);
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
  } catch {
    throw new Error(PICTURE_MESSAGES.unreadable);
  }
  try {
    const small = pictureSizeProblem(bitmap.width, bitmap.height);
    if (small) throw new Error(small);
    const png = file.type === 'image/png';
    // a PNG that is still too big at full size is tried smaller, then as a JPEG
    for (const [side, asPng] of [
      [MAX_SIDE, png],
      [1024, png],
      [1024, false],
    ] as const) {
      const { width, height } = sendSize(bitmap.width, bitmap.height, side);
      const blob = await draw(bitmap, width, height, asPng);
      if (blob.size > MAX_BRIDGE_BYTES) continue;
      const base64 = bytesToBase64(new Uint8Array(await blob.arrayBuffer()));
      const mimeType = asPng ? 'image/png' : 'image/jpeg';
      return { base64, mimeType, width, height, name: file.name || 'picture', url: `data:${mimeType};base64,${base64}` };
    }
    throw new Error(PICTURE_MESSAGES.tooBig);
  } catch (thrown) {
    if (thrown instanceof Error && (Object.values(PICTURE_MESSAGES) as string[]).includes(thrown.message)) throw thrown;
    throw new Error(PICTURE_MESSAGES.unreadable);
  } finally {
    bitmap.close();
  }
}

/** A small JPEG of the picture, kept with the job so the screen can show it after a reload. Null if it cannot be made. */
export async function thumbnail(url: string): Promise<string | null> {
  try {
    const bitmap = await createImageBitmap(await (await fetch(url)).blob());
    try {
      const { width, height } = fitSize(bitmap.width, bitmap.height, THUMB_SIDE);
      const blob = await draw(bitmap, width, height, false);
      return `data:image/jpeg;base64,${bytesToBase64(new Uint8Array(await blob.arrayBuffer()))}`;
    } finally {
      bitmap.close();
    }
  } catch {
    return null;
  }
}
