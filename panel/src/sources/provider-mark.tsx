// SPDX-License-Identifier: AGPL-3.0-only

import { cn } from "@/lib/utils";

import { markUrl, PROVIDER_MARKS, type ProviderId } from "./provider-marks";

interface ProviderMarkProps {
  provider: ProviderId;
  /** Name the mark for assistive technology; leave off when the provider name is shown next to it. */
  label?: boolean;
  className?: string;
}

/**
 * A provider's mark on a 40 px tile with the mark at 20 px (ADR-0035; AppLovin's half-width clear
 * space holds). Monochrome marks are the delivered file used as a mask over the `--mark-ink` token
 * (exactly black in light, white in dark), so the vendor's shape is drawn unchanged in one of the
 * two inks its guidelines allow. Multi-colour marks are shown as delivered on the light tile in both
 * themes. A provider without a vector file gets its monogram.
 */
export function ProviderMark({ provider, label = false, className }: ProviderMarkProps) {
  const entry = PROVIDER_MARKS[provider];
  const url = markUrl(provider);
  const named = label ? { role: "img", "aria-label": entry.name } : { "aria-hidden": true };

  if (entry.kind === "monogram" || url === undefined) {
    return (
      <span
        {...named}
        className={cn(
          "inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-muted text-sm font-semibold text-muted-foreground",
          className,
        )}
        data-mark-tone="monogram"
      >
        {entry.kind === "monogram" ? entry.initials : entry.name.slice(0, 2)}
      </span>
    );
  }

  const size = entry.clearspace === true ? "size-10" : "size-5";
  if (entry.tone === "mono") {
    return (
      <span
        {...named}
        className={cn(
          "inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-muted",
          className,
        )}
      >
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
    <span
      {...named}
      className={cn(
        "inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-mark-tile",
        className,
      )}
    >
      <img src={url} alt="" className={cn("object-contain", size)} data-mark-tone="colour" />
    </span>
  );
}
