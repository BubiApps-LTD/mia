// SPDX-License-Identifier: AGPL-3.0-only

import { cn } from "@/lib/utils";

import { type ProviderId, resolveMark } from "./provider-marks";

interface ProviderMarkProps {
  provider: ProviderId;
  /** Name the mark for assistive technology; leave off when the provider name is shown next to it. */
  label?: boolean;
  className?: string;
  /** The native hover title; `null` when the caller shows its own tooltip (project cards, R-16). */
  title?: string | null;
}

/** The one tile every source sits on (J-10, V-27): theme-neutral, the same in light and dark. */
const TILE =
  "inline-flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-border bg-mark-tile";

/**
 * A source on the one 40 px tile (P23.03, ADR-0057). A vendor file is an `<img>` of the delivered
 * file, never masked, tinted, filtered, transformed or animated: a mark at 20 px, or 28 px for an app
 * icon or a file that carries its own clear space, so even a filling file stays under the 32 px MIA
 * mark and inside the tile's border (P23.06). A text tile has the same size and
 * border and shows the short form (two letters at 14 px) in MIA's type, with the full name as its
 * accessible name; App Store Connect and Apple Ads are always text tiles, and every source is one
 * when the source-marks flag says text. No vendor file is shown larger than MIA's own mark.
 */
export function ProviderMark({ provider, label = false, className, title }: ProviderMarkProps) {
  const mark = resolveMark(provider);
  const hover = title === undefined ? mark.name : (title ?? undefined);
  const named = label ? { role: "img", "aria-label": mark.name } : { "aria-hidden": true };

  if (mark.kind === "text") {
    return (
      <span {...named} title={hover} className={cn(TILE, className)} data-mark-tone="text">
        <span className="text-sm font-semibold text-mark-ink">{mark.short}</span>
      </span>
    );
  }
  return (
    <span {...named} title={hover} className={cn(TILE, className)} data-mark-tone="vendor">
      <img
        src={mark.url}
        alt=""
        className={cn("object-contain", mark.fill ? "size-7" : "size-5")}
      />
    </span>
  );
}
