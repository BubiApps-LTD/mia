// SPDX-License-Identifier: AGPL-3.0-only

import { cn } from "@/lib/utils";

interface BrandLogoProps {
  /** `lockup`: mark and wordmark; `mark`: the square mark alone (also the favicon). */
  variant?: "lockup" | "mark";
  /** The ground the logo sits on; the sidebar is ink in both themes, so `dark` is the default. */
  ground?: "dark" | "light";
  /** Hide it from assistive technology when "MIA" is already written next to it. */
  decorative?: boolean;
  className?: string;
}

// Byte-identical copies of docs/assets/brand served from panel/public (site:check BRAND_COPIES).
const FILES = {
  lockup: { dark: "/brand/mia-logo-dark.svg", light: "/brand/mia-logo.svg" },
  mark: { dark: "/favicon.svg", light: "/favicon.svg" },
} as const;

/**
 * Logo C "Precise monogram" (ADR-0036, P13.03): one mark for light and dark grounds (ink tile with
 * an accent keyline); only the lockup's wordmark changes with the ground.
 */
export function BrandLogo({
  variant = "lockup",
  ground = "dark",
  decorative = false,
  className,
}: BrandLogoProps) {
  return (
    <img
      src={FILES[variant][ground]}
      alt={decorative ? "" : "MIA"}
      className={cn(variant === "mark" ? "size-8" : "h-8 w-auto", className)}
      width={variant === "mark" ? 64 : 180}
      height={64}
    />
  );
}
