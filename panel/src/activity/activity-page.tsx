// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { ActivityIcon, DownloadIcon } from "lucide-react";
import { useId, useState } from "react";

import type { ActivityCall, ActivityEvent } from "@/api/client";
import { type ActivityFilters, activityQuery, useActivity, useProjects } from "@/api/queries";
import { EmptyState, QueryFallback } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { utcRange, utcText } from "@/lib/time";
import { plainSummary } from "@/lib/tool-words";
import { SELECT_CLASS } from "@/projects/shared";

type Kind = NonNullable<ActivityFilters["kind"]>;
type Actor = NonNullable<ActivityFilters["actor"]>;

/** What each kind of event is called on the page, in the order of the Kind filter. */
const KIND_LABELS: Record<Kind, string> = {
  agent: "Agent session",
  action: "Ad change",
  memory: "Memory",
  pull: "Source sync",
  publish: "Data published",
  write_setting: "Ad change settings",
  token: "Access token",
  sign_in: "Sign-in",
  human_link: "Human step",
};

const ACTOR_LABELS: Record<Actor, string> = { admin: "Admin", agent: "Agents", mia: "MIA" };

/** A day picked in a date field (YYYY-MM-DD) as the first or last second of that UTC day. */
function dayBound(day: string, end: boolean): string {
  return `${day}T${end ? "23:59:59" : "00:00:00"}Z`;
}

/** The export download for the current filters (`GET /api/activity/export`). */
function exportHref(filters: ActivityFilters, format: "csv" | "jsonl"): string {
  const params = activityQuery(filters);
  params.set("format", format);
  return `/api/activity/export?${params.toString()}`;
}

function Projects({ event }: { event: ActivityEvent }) {
  if (event.projects.length === 0) {
    return (
      <span className="text-muted-foreground">
        {event.kind === "agent" ? "Project unknown" : "All projects"}
      </span>
    );
  }
  return <span>{event.projects.map((p) => p.name).join(", ")}</span>;
}

/** Text an agent, a person or a source wrote: shown as plain text, never as instructions (S-08). */
function Untrusted({ label, text }: { label: string; text: string }) {
  return (
    <figure className="rounded-md border border-dashed border-border bg-muted/40 p-2">
      <figcaption className="text-xs text-muted-foreground">{label}</figcaption>
      <pre className="text-xs break-all whitespace-pre-wrap">{text}</pre>
    </figure>
  );
}

/** How long a call took and the rows it returned (P24 review r1: what the Recent calls tab showed). */
function callCost({ duration_ms: ms, row_count: rows }: ActivityCall): string {
  if (ms == null) return "";
  return ` · ${ms.toLocaleString("en-US")} ms${rows == null ? "" : ` · ${rows.toLocaleString("en-US")} ${rows === 1 ? "row" : "rows"}`}`;
}

function SessionCalls({ event }: { event: ActivityEvent }) {
  const calls = event.calls ?? [];
  if (calls.length === 0) return null;
  const shown = event.call_count ?? calls.length;
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-muted-foreground">
        {shown === 1 ? "Show the request" : `Show the ${String(shown)} requests`}
        {event.call_count !== undefined &&
        event.call_count !== null &&
        event.call_count > calls.length
          ? ` (newest ${String(calls.length)})`
          : ""}
      </summary>
      <ol className="mt-2 space-y-2" aria-label="Requests in this session">
        {calls.map((call, n) => (
          <li key={`${call.at}-${String(n)}`} className="space-y-1">
            <p>
              <time dateTime={call.at}>{utcText(call.at)}</time> · {plainSummary(call.summary)}
              {callCost(call)}
            </p>
            {call.arguments === undefined || call.arguments === null ? null : (
              <Untrusted label="Sent by the agent" text={call.arguments} />
            )}
            {call.error === undefined || call.error === null ? null : (
              <Untrusted label="Error the agent saw" text={call.error} />
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}

/** Who wrote the quoted text of an event, so the reader knows whose words they are (P24.37). */
function detailLabel(event: ActivityEvent): string {
  if (event.kind === "pull") return "Error the source returned";
  if (event.kind === "token") return "Token name you typed";
  if (event.actor_kind === "agent") return `Written by the agent ${event.actor}`;
  if (event.actor_kind === "admin") return "Written by you (Admin)";
  return "Recorded by MIA; it may quote the source or ad platform";
}

/** True when two events quote the same text from the same author (P24.66): a run shows that text once. */
function sameQuote(a: ActivityEvent, b: ActivityEvent): boolean {
  return (
    a.detail !== undefined &&
    a.detail !== null &&
    a.detail === b.detail &&
    a.actor === b.actor &&
    a.actor_kind === b.actor_kind &&
    a.kind === b.kind
  );
}

/**
 * Per event, how its quoted text shows (P24.66, OPS-14): the first event of a run of consecutive events
 * with the same author, kind and text keeps the box and says how many follow (`repeats`); the later
 * events of the run show no box (`null`).
 */
function quoteRuns(events: readonly ActivityEvent[]): (number | null)[] {
  const out: (number | null)[] = [];
  let start = 0;
  events.forEach((event, n) => {
    const prev = events[n - 1];
    if (prev !== undefined && sameQuote(prev, event)) {
      out.push(null);
      out[start] = (out[start] ?? 0) + 1;
    } else {
      start = n;
      out.push(0);
    }
  });
  return out;
}

function repeatNote(repeats: number): string {
  if (repeats === 0) return "";
  return ` · same text on the next ${String(repeats)} ${repeats === 1 ? "event" : "events"}`;
}

function EventRow({ event, repeats }: { event: ActivityEvent; repeats: number | null }) {
  const when =
    event.first_at !== undefined && event.first_at !== null && event.first_at !== event.at
      ? utcRange(event.first_at, event.at)
      : utcText(event.at);
  return (
    <li className="space-y-2 border-b border-border py-3" data-kind={event.kind}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <time dateTime={event.at} className="font-mono text-xs text-muted-foreground">
          {when}
        </time>
        <span className="font-medium">{event.actor}</span>
        <Badge variant="outline">{KIND_LABELS[event.kind]}</Badge>
        {event.error ? <Badge variant="destructive">Failed</Badge> : null}
        <span className="ml-auto text-xs">
          <Projects event={event} />
        </span>
      </div>
      <p className="text-sm">{plainSummary(event.summary)}</p>
      {event.detail === undefined || event.detail === null || repeats === null ? null : (
        <Untrusted label={`${detailLabel(event)}${repeatNote(repeats)}`} text={event.detail} />
      )}
      {event.kind === "agent" ? <SessionCalls event={event} /> : null}
    </li>
  );
}

/**
 * The Activity page (`/activity`, ADR-0060, P24.03, mockup `10-activity.html`): one stream, newest first, of
 * agent sessions, ad changes, memory changes, source syncs, published data and the admin's access events,
 * filterable by project, kind, who acted and day, with older pages on demand and a CSV or JSON lines export
 * of everything that matches. `GET /api/activity` and its export; MCP `activity_list` reads the same stream.
 */
export function ActivityPage() {
  const id = useId();
  const [project, setProject] = useState("");
  const [kind, setKind] = useState("");
  const [actor, setActor] = useState("");
  const [fromDay, setFromDay] = useState("");
  const [toDay, setToDay] = useState("");
  const filters: ActivityFilters = {
    ...(project === "" ? {} : { project }),
    ...(kind === "" ? {} : { kind: kind as Kind }),
    ...(actor === "" ? {} : { actor: actor as Actor }),
    ...(fromDay === "" ? {} : { since: dayBound(fromDay, false) }),
    ...(toDay === "" ? {} : { until: dayBound(toDay, true) }),
  };
  const activity = useActivity(filters);
  const projects = useProjects();
  const events = activity.data?.pages.flatMap((page) => page.events) ?? [];
  const runs = quoteRuns(events);
  const filtered = Object.keys(filters).length > 0;
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Activity</h1>
        <p className="text-muted-foreground">
          Who did what, in order: your agents, you, and MIA itself. Times are UTC.
        </p>
      </header>
      <form
        aria-label="Activity filters"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <div className="space-y-1">
          <label htmlFor={`${id}-project`} className="block text-sm font-medium">
            Project
          </label>
          <select
            id={`${id}-project`}
            className={SELECT_CLASS}
            value={project}
            onChange={(e) => {
              setProject(e.target.value);
            }}
          >
            <option value="">All projects</option>
            {(projects.data ?? []).map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-kind`} className="block text-sm font-medium">
            Kind
          </label>
          <select
            id={`${id}-kind`}
            className={SELECT_CLASS}
            value={kind}
            onChange={(e) => {
              setKind(e.target.value);
            }}
          >
            <option value="">All kinds</option>
            {Object.entries(KIND_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-actor`} className="block text-sm font-medium">
            Who
          </label>
          <select
            id={`${id}-actor`}
            className={SELECT_CLASS}
            value={actor}
            onChange={(e) => {
              setActor(e.target.value);
            }}
          >
            <option value="">Anyone</option>
            {Object.entries(ACTOR_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-from`} className="block text-sm font-medium">
            From (UTC day)
          </label>
          <input
            id={`${id}-from`}
            type="date"
            className={SELECT_CLASS}
            value={fromDay}
            onChange={(e) => {
              setFromDay(e.target.value);
            }}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-to`} className="block text-sm font-medium">
            To (UTC day)
          </label>
          <input
            id={`${id}-to`}
            type="date"
            className={SELECT_CLASS}
            value={toDay}
            onChange={(e) => {
              setToDay(e.target.value);
            }}
          />
        </div>
      </form>
      <section aria-labelledby={`${id}-export`} className="space-y-2">
        <h2 id={`${id}-export`} className="text-sm font-semibold">
          Export
        </h2>
        <p className="text-sm text-muted-foreground">
          Everything that matches the filters, as CSV or JSON lines. Agent text is exported as text,
          never run.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline" size="sm">
            <a href={exportHref(filters, "csv")} download>
              <DownloadIcon aria-hidden="true" />
              Export CSV
            </a>
          </Button>
          <Button asChild variant="outline" size="sm">
            <a href={exportHref(filters, "jsonl")} download>
              <DownloadIcon aria-hidden="true" />
              Export JSON lines
            </a>
          </Button>
        </div>
      </section>
      <QueryFallback query={activity} label="the activity" />
      {activity.data === undefined ? null : events.length === 0 ? (
        <EmptyState
          icon={ActivityIcon}
          title={filtered ? "Nothing matches these filters" : "Nothing happened yet"}
          ask={
            filtered
              ? "Ask your agent to read the activity for the days you need."
              : "Ask your agent a question about your apps; its requests show up here."
          }
          steps={
            filtered
              ? ["Clear a filter or pick other days."]
              : [
                  <Link key="agent" to="/agents" className="font-medium text-primary underline">
                    Connect your agent
                  </Link>,
                ]
          }
        >
          {filtered
            ? "No activity matches the project, kind, person and days you chose."
            : "Your agent's requests, your own steps and MIA's syncs show up here."}
        </EmptyState>
      ) : (
        <>
          <ol aria-label="Activity" className="space-y-0">
            {events.map((event, n) => (
              <EventRow
                key={event.event_id}
                event={event}
                repeats={runs[n] === undefined ? 0 : runs[n]}
              />
            ))}
          </ol>
          {activity.hasNextPage ? (
            <Button
              variant="outline"
              disabled={activity.isFetchingNextPage}
              onClick={() => void activity.fetchNextPage()}
            >
              {activity.isFetchingNextPage ? "Loading older events…" : "Show older events"}
            </Button>
          ) : null}
        </>
      )}
    </section>
  );
}
