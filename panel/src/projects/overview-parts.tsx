// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleIcon,
  ClockIcon,
  FlaskConicalIcon,
  HourglassIcon,
  LogInIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react";
import type { ReactNode } from "react";

import type { AppInfo } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { StatusIcon, StatusText, SyncNowButton } from "@/connections/parts";
import { connectionHealth } from "@/connections/state";
import { cn } from "@/lib/utils";
import {
  appInitials,
  type AttentionItem,
  type ChecklistItem,
  type FixTarget,
  type ProjectSource,
  type ProjectStatus,
  type StatusKind,
  platformLabel,
  type WaitingSync,
} from "@/projects/overview-state";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";

const LINK_CLASS =
  "text-sm font-medium text-primary underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/** A fix action: one link to the page where the problem is solved. */
export function FixLink({ target, children }: { target: FixTarget; children: ReactNode }) {
  switch (target.to) {
    case "/projects":
      return (
        <Link to="/projects" hash={target.hash} className={LINK_CLASS}>
          {children}
        </Link>
      );
    case "/setup":
      return (
        <Link
          to="/setup"
          search={target.step === undefined ? {} : { step: target.step }}
          className={LINK_CLASS}
        >
          {children}
        </Link>
      );
    case "/connections/$connectionId":
      return (
        <Link
          to="/connections/$connectionId"
          params={{ connectionId: target.connectionId }}
          className={LINK_CLASS}
        >
          {children}
        </Link>
      );
    case "/projects/$projectId/apps":
    case "/projects/$projectId/sources":
      return (
        <Link to={target.to} params={{ projectId: target.projectId }} className={LINK_CLASS}>
          {children}
        </Link>
      );
    default:
      return (
        <Link to={target.to} className={LINK_CLASS}>
          {children}
        </Link>
      );
  }
}

const STATUS_ICON: Record<StatusKind, { icon: typeof CircleIcon; tone: string }> = {
  attention: { icon: TriangleAlertIcon, tone: "text-destructive" },
  expiring: { icon: ClockIcon, tone: "text-warning" },
  sign_in: { icon: LogInIcon, tone: "text-warning" },
  queued: { icon: HourglassIcon, tone: "text-info" },
  connected: { icon: CircleCheckIcon, tone: "text-success" },
  demo: { icon: FlaskConicalIcon, tone: "text-info" },
  syncing: { icon: RefreshCwIcon, tone: "text-info" },
  no_source: { icon: CircleDashedIcon, tone: "text-muted-foreground" },
  not_set_up: { icon: CircleDashedIcon, tone: "text-muted-foreground" },
};

/** A project's status as an icon and words (never colour alone). */
export function StatusLine({ status, id }: { status: ProjectStatus; id?: string }) {
  const { icon: Icon, tone } = STATUS_ICON[status.kind];
  return (
    <p id={id} className="flex items-center gap-1.5 text-sm" data-status={status.kind}>
      <Icon className={cn("size-4 shrink-0", tone)} aria-hidden="true" />
      <span>{status.text}</span>
    </p>
  );
}

/**
 * An app's monogram tile (ADR-0035: apps show monograms until a connector supplies a stored icon).
 * Decorative: the app's name is always written next to it.
 */
export function AppMonogram({ app, size = "md" }: { app: AppInfo; size?: "sm" | "md" }) {
  return (
    <span
      aria-hidden="true"
      data-app-monogram=""
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-lg border border-border bg-muted font-semibold text-foreground",
        size === "sm" ? "size-8 text-xs" : "size-10 text-sm",
      )}
    >
      {appInitials(app.name)}
    </span>
  );
}

/** An app as monogram, name and platform badge. */
export function AppChip({ app, size = "md" }: { app: AppInfo; size?: "sm" | "md" }) {
  return (
    <span className="flex min-w-0 items-center gap-2">
      <AppMonogram app={app} size={size} />
      <span className="truncate">{app.name}</span>
      <Badge variant="outline">{platformLabel(app.platform)}</Badge>
    </span>
  );
}

/** A connected source: its provider mark, its name and its state in words (the one status model). */
export function SourceRow({ source }: { source: ProjectSource }) {
  return (
    <span className="flex items-center gap-2">
      {isProviderId(source.source) ? <ProviderMark provider={source.source} /> : null}
      <span className="font-medium">{source.name}</span>
      <StatusText health={source.state} className="text-sm text-muted-foreground" />
    </span>
  );
}

/** The "Finish setting up" checklist; it disappears once every step is done. */
export function SetupChecklist({ items }: { items: readonly ChecklistItem[] }) {
  if (items.every((item) => item.done)) return null;
  const done = items.filter((item) => item.done).length;
  return (
    <section
      aria-labelledby="finish-setting-up"
      className="space-y-3 rounded-xl border border-border bg-card p-4"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="finish-setting-up" className="text-lg font-semibold">
          Finish setting up
        </h2>
        <p className="text-sm text-muted-foreground">
          {done} of {items.length} steps done
        </p>
      </div>
      <ul className="space-y-2" aria-label="Setup steps">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center gap-2" data-step={item.id}>
            {item.done ? (
              <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
            ) : (
              <CircleIcon className="size-4 text-muted-foreground" aria-hidden="true" />
            )}
            <span className={item.done ? "text-muted-foreground" : undefined}>{item.label}</span>
            <span className="sr-only">{item.done ? "(done)" : "(to do)"}</span>
            {item.done ? null : <FixLink target={item.action.target}>{item.action.label}</FixLink>}
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The first syncs still ahead (P13.25, R-06): when each starts, with Sync now, so the page never says
 * "All good" while a source has no data yet.
 */
function WaitingSyncs({ waiting }: { waiting: readonly WaitingSync[] }) {
  return (
    <ul className="space-y-2" aria-label="First syncs" data-waiting-syncs="">
      {waiting.map(({ connection, text }) => (
        <li key={connection.connection_id} className="flex flex-wrap items-center gap-2 text-sm">
          {/* P13.31: the Sources list's icon for this state ("First sync running" spins the same arrows) */}
          <StatusIcon health={connectionHealth(connection)} />
          <span>{text}</span>
          <SyncNowButton connection={connection} size="sm" label={connection.display_name} />
        </li>
      ))}
    </ul>
  );
}

/**
 * "Needs your attention": one row per problem with exactly one fix action; a calm line when empty.
 * First syncs still ahead are listed above the calm line, which then says "Nothing else…".
 */
export function AttentionList({
  items,
  waiting = [],
}: {
  items: readonly AttentionItem[];
  waiting?: readonly WaitingSync[];
}) {
  // V-40: with nothing to fix the section collapses to one line, without a heading of its own
  if (items.length === 0) {
    return (
      <div className="space-y-2">
        {waiting.length === 0 ? null : <WaitingSyncs waiting={waiting} />}
        <p
          className="flex items-center gap-1.5 text-sm text-muted-foreground"
          data-attention="none"
        >
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          {waiting.length === 0
            ? "All good: nothing needs your attention."
            : "Nothing else needs your attention."}
        </p>
      </div>
    );
  }
  return (
    <section aria-labelledby="needs-attention" className="space-y-3">
      <h2 id="needs-attention" className="text-lg font-semibold">
        Needs your attention
      </h2>
      <ul
        className="divide-y divide-border rounded-xl border border-border"
        aria-label="Problems to fix"
      >
        {items.map((item) => (
          <li key={item.key} className="flex flex-wrap items-center justify-between gap-2 p-3">
            <span className="flex items-center gap-2">
              <TriangleAlertIcon className="size-4 shrink-0 text-warning" aria-hidden="true" />
              {item.text}
            </span>
            <FixLink target={item.action.target}>{item.action.label}</FixLink>
          </li>
        ))}
      </ul>
      {waiting.length === 0 ? null : <WaitingSyncs waiting={waiting} />}
    </section>
  );
}
