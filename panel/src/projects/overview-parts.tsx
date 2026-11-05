// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleIcon,
  ClockIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react";
import type { ReactNode } from "react";

import type { AppInfo } from "@/api/client";
import { Badge } from "@/components/ui/badge";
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
} from "@/projects/overview-state";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";

const LINK_CLASS =
  "text-sm font-medium text-primary underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/** A fix action: one link to the page where the problem is solved. */
export function FixLink({ target, children }: { target: FixTarget; children: ReactNode }) {
  switch (target.to) {
    case "/":
      return (
        <Link to="/" hash={target.hash} className={LINK_CLASS}>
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
  connected: { icon: CircleCheckIcon, tone: "text-success" },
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

const TONE_ICON: Record<ProjectSource["state"]["tone"], StatusKind> = {
  destructive: "attention",
  warning: "expiring",
  success: "connected",
  pending: "syncing",
};

/** A connected source: its provider mark, its name and its state in words. */
export function SourceRow({ source }: { source: ProjectSource }) {
  const { icon: Icon, tone } = STATUS_ICON[TONE_ICON[source.state.tone]];
  return (
    <span className="flex items-center gap-2">
      {isProviderId(source.source) ? <ProviderMark provider={source.source} /> : null}
      <span className="font-medium">{source.name}</span>
      <span className="flex items-center gap-1 text-sm text-muted-foreground">
        <Icon className={cn("size-4", tone)} aria-hidden="true" />
        {source.state.text}
      </span>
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

/** "Needs your attention": one row per problem with exactly one fix action; a calm line when empty. */
export function AttentionList({ items }: { items: readonly AttentionItem[] }) {
  // V-40: with nothing to fix the section collapses to one line, without a heading of its own
  if (items.length === 0) {
    return (
      <p className="flex items-center gap-1.5 text-sm text-muted-foreground" data-attention="none">
        <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
        All good: nothing needs your attention.
      </p>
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
    </section>
  );
}
