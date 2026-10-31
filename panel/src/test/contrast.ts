// SPDX-License-Identifier: AGPL-3.0-only

// WCAG 2.2 contrast of the theme tokens (P2.10). Tokens are `oklch(L C H [/ A%])`; they are converted
// to sRGB (the published OKLab matrices), translucent ones are blended over the surface they sit
// on, and the contrast ratio is (L1 + 0.05) / (L2 + 0.05) of the relative luminances.

type Rgb = [number, number, number];

const OKLCH = /^oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*(?:\/\s*([\d.]+)%)?\s*\)$/;

function toGamma(c: number): number {
  const v = Math.min(1, Math.max(0, c));
  return v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055;
}

function toLinear(c: number): number {
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

/** Parse an `oklch(...)` token into gamma-encoded sRGB and its alpha. */
export function parseOklch(value: string): { rgb: Rgb; alpha: number } {
  const m = OKLCH.exec(value.trim());
  if (!m) throw new Error(`not an oklch() colour: ${value}`);
  const [l, c, h] = [Number(m[1]), Number(m[2]), (Number(m[3]) * Math.PI) / 180];
  const a = c * Math.cos(h);
  const b = c * Math.sin(h);
  const l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s_ = (l - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const rgb: Rgb = [
    toGamma(4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_),
    toGamma(-1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_),
    toGamma(-0.0041960863 * l_ - 0.7034186147 * m_ + 1.707614701 * s_),
  ];
  return { rgb, alpha: m[4] === undefined ? 1 : Number(m[4]) / 100 };
}

function luminance([r, g, b]: Rgb): number {
  return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
}

/** Contrast ratio of a (possibly translucent) colour over an opaque surface. */
export function contrast(fg: string, bg: string): number {
  const back = parseOklch(bg).rgb;
  const front = parseOklch(fg);
  const blended = front.rgb.map(
    (c, i) => front.alpha * c + (1 - front.alpha) * (back[i] ?? 0),
  ) as Rgb;
  const [hi, lo] = [luminance(blended), luminance(back)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}
