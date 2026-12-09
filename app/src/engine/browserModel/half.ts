// The model's logits come back as 16-bit floats. Browsers without Float16Array hand them over as raw bits in a
// Uint16Array, so the argmax reads the bits itself.

// The value of one IEEE 754 half-precision number from its 16 bits.
export function halfToFloat(bits: number): number {
  const sign = bits & 0x8000 ? -1 : 1;
  const exp = (bits >> 10) & 0x1f;
  const frac = bits & 0x3ff;
  if (exp === 0) return sign * 2 ** -14 * (frac / 1024);
  if (exp === 0x1f) return frac ? Number.NaN : sign * Number.POSITIVE_INFINITY;
  return sign * 2 ** (exp - 15) * (1 + frac / 1024);
}

// The index of the largest of the last `size` values (the last position's logits); the first index on a tie, as
// numpy's and mlx's argmax pick. NaN never wins.
export function argmaxLast(data: ArrayLike<number>, size: number, bits: boolean): number {
  const start = data.length - size;
  let best = 0;
  let top = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < size; i++) {
    const raw = data[start + i] ?? Number.NaN;
    const v = bits ? halfToFloat(raw) : raw;
    if (v > top) {
      top = v;
      best = i;
    }
  }
  return best;
}
