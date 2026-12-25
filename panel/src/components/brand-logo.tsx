// SPDX-License-Identifier: AGPL-3.0-only

import { cn } from "@/lib/utils";

interface BrandLogoProps {
  /** `plate`: the M.I.A nameplate; `mark`: the square mark (the M inside the double rule). */
  variant?: "plate" | "mark";
  /** The ground the logo sits on; the sidebar is ink in both themes, so `dark` is the default. */
  ground?: "dark" | "light";
  /** Hide it from assistive technology when "MIA" is already written next to it. */
  decorative?: boolean;
  /** The accessible name; the drawn lockup spells `M.I.A` (P24.07, J-40), prose spells "MIA". */
  name?: string;
  className?: string;
}

// Byte-identical copies of docs/assets/brand served from panel/public (site:check BRAND_COPIES).
const FILES = {
  // P25.36 (BRAND-05): the transparent paper plate on dark grounds, so no ink rectangle shows on ink-deep or
  // ink-raised; the README keeps the ink plate (mia-logo-dark.svg).
  plate: { dark: "/brand/mia-logo-paper.svg", light: "/brand/mia-logo.svg" },
  mark: { dark: "/brand/mia-mark.svg", light: "/brand/mia-mark.svg" },
} as const;
// The files' own proportions: the plate is 321.52 x 188.2 units (with its margin), the mark the 64-unit square.
const SIZE = { plate: { width: 205, height: 120 }, mark: { width: 64, height: 64 } } as const;

/**
 * The nameplate (ADR-0057, P23.01): the plate on light (ink rules and letters) and dark grounds (paper
 * rules and letters on a transparent ground, P25.36); the square mark is one drawing for both grounds (its own ink square).
 */
export function BrandLogo({
  variant = "mark",
  ground = "dark",
  decorative = false,
  name = "MIA",
  className,
}: BrandLogoProps) {
  return (
    <img
      src={FILES[variant][ground]}
      alt={decorative ? "" : name}
      className={cn(variant === "mark" ? "size-8" : "h-8 w-auto", className)}
      width={SIZE[variant].width}
      height={SIZE[variant].height}
    />
  );
}
