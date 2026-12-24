// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import {
  CircleCheckIcon,
  CirclePauseIcon,
  CircleXIcon,
  ClockIcon,
  FlaskConicalIcon,
  type LucideIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { Fragment } from "react";

import { useConnections } from "@/api/queries";
import { connectionHealth } from "@/connections/state";
import { cn } from "@/lib/utils";
import {
  FRESHNESS_PILL_CLASS,
  FRESHNESS_TONE_CLASS,
  FRESHNESS_WORDS,
  failingTitle,
  type FreshnessBucketKey,
  plural,
  summarizeFreshness,
} from "@/shell/freshness";

/** Each state's icon: check-circle, clock, filled x-circle, pause-circle; demo data a flask. */
const ICONS: Readonly<Record<FreshnessBucketKey, LucideIcon>> = {
  fresh: CircleCheckIcon,
  quiet: ClockIcon,
  failing: CircleXIcon,
  off: CirclePauseIcon,
  demo: FlaskConicalIcon,
};

/** The failing icon is filled; its cross is cut out in the pill's surface colour. */
const ICON_CLASS: Partial<Record<FreshnessBucketKey, string>> = {
  failing: "fill-current [&>path]:stroke-card",
};

export function FreshnessIcon({ bucket }: { bucket: FreshnessBucketKey }) {
  const Icon = ICONS[bucket];
  return (
    <Icon
      aria-hidden="true"
      data-icon={bucket}
      className={cn("size-3.5 shrink-0", ICON_CLASS[bucket])}
    />
  );
}

/**
 * The top-bar freshness pill (P24.01, ADR-0060): connections by state, each segment an icon, a count
 * and a word, the unit in its name ("12 connections · 2 failing", J-16). It reads the connections
 * query the Connections page uses; no new API.
 */
export function FreshnessPill() {
  const connections = useConnections();
  if (connections.data === undefined) {
    // P24.35: a failed read says so; only a read still loading shows nothing
    if (!connections.isError) return null;
    return (
      <Link
        to="/connections"
        data-freshness="unknown"
        className="inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-4 hover:underline"
      >
        <TriangleAlertIcon aria-hidden="true" className="size-3.5 shrink-0" />
        Connections: not loaded
      </Link>
    );
  }
  const named = connections.data.map((c) => ({
    name: c.display_name,
    health: connectionHealth(c),
  }));
  const summary = summarizeFreshness(named.map((c) => c.health.kind));
  const failingWho = failingTitle(named);
  if (summary.state === null) {
    return (
      <Link
        to="/connections"
        data-freshness="none"
        className="text-xs text-muted-foreground underline-offset-4 hover:underline"
      >
        {summary.label}
      </Link>
    );
  }
  return (
    <Link
      to="/connections"
      title={`Connections by state: ${summary.label}`}
      data-freshness={summary.state}
      className={cn(
        FRESHNESS_PILL_CLASS,
        "hover:border-input focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
      )}
    >
      {/* the name is the visible text (WCAG 2.5.3), with the separators for screen readers */}
      <span className="sr-only">Freshness:</span>{" "}
      {summary.total === 0 ? null : (
        <span className="text-muted-foreground">{plural(summary.total, "connection")}</span>
      )}
      {summary.segments.map((segment, index) => (
        <Fragment key={segment.bucket}>
          {summary.total === 0 && index === 0 ? null : (
            <>
              {" "}
              <span className="sr-only">·</span>{" "}
            </>
          )}
          <span
            data-state={segment.bucket}
            // P24.58: the failing segment names who fails and why; its visible word stays Failing
            {...(segment.bucket === "failing" && failingWho !== null ? { title: failingWho } : {})}
            className={cn("inline-flex items-center gap-1", FRESHNESS_TONE_CLASS[segment.bucket])}
          >
            <FreshnessIcon bucket={segment.bucket} />
            <span className="font-semibold">{segment.count}</span>{" "}
            <span>{FRESHNESS_WORDS[segment.bucket]}</span>
          </span>
        </Fragment>
      ))}
    </Link>
  );
}
