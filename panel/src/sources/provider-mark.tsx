// SPDX-License-Identifier: AGPL-3.0-only

import { cn } from "@/lib/utils";

import { markUrl, PROVIDER_MARKS, type ProviderId } from "./provider-marks";

interface ProviderMarkProps {
  provider: ProviderId;
  /** Name the mark for assistive technology; leave off when the provider name is shown next to it. */
  label?: boolean;
  className?: string;
  /** The native hover title; `null` when the caller shows its own tooltip (project cards, R-16). */
  title?: string | null;
}

/** The one tile every mark sits on (V-27, P13.23): theme-neutral, the same in light and dark. */
const TILE =
  "inline-flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-border bg-mark-tile";

/**
 * A provider's mark on a 40 px tile with the mark at 20 px (ADR-0035; AppLovin's half-width clear
 * space holds). Every mark, monochrome or multi-colour, sits on the same theme-neutral `--mark-tile`
 * in both themes (V-27), so a row of marks reads as one set. Monochrome marks are the delivered file
 * used as a mask over the `--mark-ink` token (exactly black), so the vendor's shape is drawn
 * unchanged in an ink its guidelines allow; multi-colour marks are shown as delivered. A mark whose
 * file already carries its clear space (an app icon) fills the tile. A provider without a vector
 * file gets its monogram on the same tile.
 */
export function ProviderMark({ provider, label = false, className, title }: ProviderMarkProps) {
  const entry = PROVIDER_MARKS[provider];
  const hover = title === undefined ? entry.name : (title ?? undefined);
  const url = markUrl(provider);
  const named = label ? { role: "img", "aria-label": entry.name } : { "aria-hidden": true };

  if (entry.kind === "monogram" || url === undefined) {
    return (
      <span
        {...named}
        title={hover}
        className={cn(TILE, "text-sm font-semibold text-mark-ink", className)}
        data-mark-tone="monogram"
      >
        {entry.kind === "monogram" ? entry.initials : entry.name.slice(0, 2)}
      </span>
    );
  }

  const size = entry.clearspace === true ? "size-10" : "size-5";
  if (entry.tone === "mono") {
    return (
      <span {...named} title={hover} className={cn(TILE, className)}>
        <span
          className={cn("block bg-mark-ink", size)}
          data-mark-tone="mono"
          style={{
            maskImage: `url("${url}")`,
            maskSize: "contain",
            maskRepeat: "no-repeat",
            maskPosition: "center",
          }}
        />
      </span>
    );
  }
  return (
    <span {...named} title={hover} className={cn(TILE, className)}>
      <img src={url} alt="" className={cn("object-contain", size)} data-mark-tone="colour" />
    </span>
  );
}
