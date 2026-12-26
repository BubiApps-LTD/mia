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
import { type ReactNode, useState } from "react";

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
  type OverviewTile,
  type ReadyItem,
  type ProjectSource,
  type ProjectStatus,
  type StatusKind,
  platformLabel,
  type WaitingSync,
} from "@/projects/overview-state";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";

const LINK_CLASS =
  "text-sm font-medium text-primary underline underline-offset-4 hover:decoration-2 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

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
    case "/projects/$projectId/repos":
    case "/projects/$projectId/memory":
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
          <li key={item.id} className="flex items-start gap-2" data-step={item.id}>
            {/* P24.36: the icon stays beside the text; the text and its fix link wrap together */}
            {item.done ? (
              <CircleCheckIcon className="mt-1 size-4 shrink-0 text-success" aria-hidden="true" />
            ) : (
              <CircleIcon
                className="mt-1 size-4 shrink-0 text-muted-foreground"
                aria-hidden="true"
              />
            )}
            <span className="min-w-0 flex-1">
              <span className={item.done ? "text-muted-foreground" : undefined}>{item.label}</span>
              <span className="sr-only">{item.done ? "(done)" : "(to do)"}</span>
              {item.done ? null : (
                <>
                  {" "}
                  <FixLink target={item.action.target}>{item.action.label}</FixLink>
                </>
              )}
            </span>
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

/** "Not checked: approvals did not load." (P24.34): the reads a calm line could not include. */
function notCheckedText(unchecked: readonly string[]): string {
  const names =
    unchecked.length <= 1
      ? unchecked.join("")
      : `${unchecked.slice(0, -1).join(", ")} and ${unchecked[unchecked.length - 1] ?? ""}`;
  return `Not checked: ${names} did not load.`;
}

function NotChecked({ unchecked }: { unchecked: readonly string[] }) {
  return (
    <p className="flex items-center gap-1.5 text-sm text-muted-foreground" data-attention="unknown">
      <TriangleAlertIcon className="size-4 shrink-0 text-warning" aria-hidden="true" />
      {notCheckedText(unchecked)}
    </p>
  );
}

/**
 * "Needs your attention": one row per problem with exactly one fix action; a calm line when empty.
 * First syncs still ahead are listed above the calm line, which then says "Nothing else…".
 * P24.34: the calm line waits for every read it sums up: none while one is `pending`, and a
 * "Not checked" line naming each read in `unchecked` (one that failed) instead of it.
 */
export function AttentionList({
  items,
  waiting = [],
  unchecked = [],
  pending = false,
}: {
  items: readonly AttentionItem[];
  waiting?: readonly WaitingSync[];
  unchecked?: readonly string[];
  pending?: boolean;
}) {
  // V-40: with nothing to fix the section collapses to one line, without a heading of its own
  if (items.length === 0) {
    const calm =
      unchecked.length > 0 ? (
        <NotChecked unchecked={unchecked} />
      ) : pending ? null : (
        <p
          className="flex items-center gap-1.5 text-sm text-muted-foreground"
          data-attention="none"
        >
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          {waiting.length === 0
            ? "All good: nothing needs your attention."
            : "Nothing else needs your attention."}
        </p>
      );
    if (waiting.length === 0 && calm === null) return null;
    return (
      <div className="space-y-2">
        {waiting.length === 0 ? null : <WaitingSyncs waiting={waiting} />}
        {calm}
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
      {unchecked.length === 0 ? null : <NotChecked unchecked={unchecked} />}
    </section>
  );
}

const TILE_CLASS =
  "flex h-full flex-col gap-1 rounded-xl border border-border bg-card p-4 hover:shadow-md focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

function TileLink({ target, children }: { target: FixTarget; children: ReactNode }) {
  if (target.to === "/actions") {
    return (
      <Link to="/actions" className={TILE_CLASS}>
        {children}
      </Link>
    );
  }
  if ("projectId" in target) {
    return (
      <Link to={target.to} params={{ projectId: target.projectId }} className={TILE_CLASS}>
        {children}
      </Link>
    );
  }
  return null;
}

/** P24.05 (mockup 03, X-04): sources, code, memory and approvals at a glance; counts of state only. */
export function OverviewTiles({ tiles }: { tiles: readonly OverviewTile[] }) {
  return (
    <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4" aria-label="Project at a glance">
      {tiles.map((tile) => (
        <li key={tile.key} data-tile={tile.key}>
          <TileLink target={tile.target}>
            <span className="text-sm font-semibold">{tile.title}</span>
            <span>{tile.value ?? "…"}</span>
            {tile.detail === null ? null : (
              <span className="text-sm text-muted-foreground">{tile.detail}</span>
            )}
          </TileLink>
        </li>
      ))}
    </ul>
  );
}

/** P24.05: "Ready for your agent", every step with its state; an open one has its one fix. */
export function ReadyList({ items }: { items: readonly ReadyItem[] }) {
  const done = items.filter((item) => item.done).length;
  return (
    <section aria-labelledby="overview-ready" className="space-y-2">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 id="overview-ready" className="text-lg font-semibold">
          Ready for your agent
        </h2>
        <p className="text-sm text-muted-foreground">{`${String(done)} of ${String(items.length)} ready`}</p>
      </div>
      <ul className="flex flex-wrap gap-x-5 gap-y-2" aria-label="Ready steps">
        {items.map((item) => (
          <li key={item.id} className="flex items-center gap-2 text-sm" data-ready={item.id}>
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

function CopyQuestion({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <li className="flex flex-wrap items-center gap-2 rounded-md border border-border p-2 text-sm">
      <span className="flex-1">{text}</span>
      <button
        type="button"
        className="rounded-md border-2 border-border px-2 py-0.5 text-xs font-semibold focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        onClick={() => {
          void navigator.clipboard.writeText(text).then(() => {
            setCopied(true);
          });
        }}
      >
        Copy
      </button>
      <span role="status" className="sr-only">
        {copied ? "Copied" : ""}
      </span>
    </li>
  );
}

/** P24.05 (owner decision P5): questions to paste into the agent; copy only, MIA answers nothing here. */
export function AskYourAgent({ questions }: { questions: readonly string[] }) {
  return (
    <section aria-labelledby="overview-ask" className="space-y-2">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 id="overview-ask" className="text-lg font-semibold">
          Ask your agent
        </h2>
        <p className="text-sm text-muted-foreground">Copy only: MIA does not answer.</p>
      </div>
      <ul className="space-y-2">
        {questions.map((q) => (
          <CopyQuestion key={q} text={q} />
        ))}
      </ul>
    </section>
  );
}
