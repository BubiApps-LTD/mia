// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { CircleCheckIcon } from "lucide-react";
import { useState } from "react";

import type { ActivityEvent, SetupState } from "@/api/client";
import { useActivity, useConnections, useMcpTab, useProjects, useSetupState } from "@/api/queries";
import { CopySnippet } from "@/components/copy-snippet";
import { EmptyState, ErrorState, LoadingState, QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { UtcTime } from "@/components/utc-time";
import { utcRange, utcText } from "@/lib/time";
import {
  agentActivityLabel,
  type FreshnessCell,
  type NeedsYouRow,
  needsYouHeadline,
  projectFreshness,
} from "@/home/needs-you";
import { SystemLine } from "@/home/system-line";
import { useNeedsYou } from "@/home/use-needs-you";
import { plainSummary } from "@/lib/tool-words";
import { AllowAgentDetails } from "@/mcp/allow-agent";
import { liveGrant } from "@/mcp/clients";
import { cn } from "@/lib/utils";
import { FreshnessIcon } from "@/shell/freshness-pill";
import { FRESHNESS_TONE_CLASS } from "@/shell/freshness";
import { AGENT_SETUP_ASK, demoWindowEnd, demoWindowLabel, helperClientLine } from "@/setup/steps";

/** How many sessions and memory changes Home lists; the rest is on Activity. */
const HOME_ROWS = 5;
/** While no agent has called yet, Home asks again this often (X-32). */
const FIRST_CALL_POLL_MS = 5_000;

const SECTION = "space-y-3 rounded-lg border border-border bg-card p-4";
/** Decisive text wraps to two lines and keeps its whole text in the tooltip and the DOM (J-17). */
const WHOLE = "line-clamp-2 break-words whitespace-normal";

function timeRange(event: ActivityEvent): string {
  if (event.first_at == null || event.first_at === event.at) return utcText(event.at);
  return utcRange(event.first_at, event.at);
}

/** The admin is the reader: their own change reads "You confirmed decisions (revision 1)" (P24.33). */
function actorName(event: ActivityEvent): string {
  return event.actor_kind === "admin" ? "You" : event.actor;
}

function projectsText(event: ActivityEvent): string {
  return event.projects.length === 0
    ? "Project unknown"
    : event.projects.map((p) => p.name).join(", ");
}

function RowLink({ row }: { row: NeedsYouRow }) {
  const label = `${row.verb}: ${row.title}`;
  const { link } = row;
  const props = { "aria-label": label, className: "shrink-0" } as const;
  switch (link.to) {
    case "/actions/$proposalId":
      return (
        <Button asChild size="sm" variant="outline">
          <Link to={link.to} params={{ proposalId: link.proposalId }} {...props}>
            {row.verb}
          </Link>
        </Button>
      );
    case "/actions":
      return (
        <Button asChild size="sm" variant="outline">
          <Link to={link.to} search={link.item === undefined ? {} : { item: link.item }} {...props}>
            {row.verb}
          </Link>
        </Button>
      );
    case "/connections/$connectionId":
      return (
        <Button asChild size="sm" variant="outline">
          <Link to={link.to} params={{ connectionId: link.connectionId }} {...props}>
            {row.verb}
          </Link>
        </Button>
      );
    case "/agents":
      return (
        <Button asChild size="sm" variant="outline">
          <Link to={link.to} search={{ section: link.section }} {...props}>
            {row.verb}
          </Link>
        </Button>
      );
    default:
      return (
        <Button asChild size="sm" variant="outline">
          <Link to={link.to} {...props}>
            {row.verb}
          </Link>
        </Button>
      );
  }
}

function NeedsYouSection({ needs }: { needs: ReturnType<typeof useNeedsYou> }) {
  const queryClient = useQueryClient();
  // P24 review r1: a failed read names what did not load above the rows that did, so one failed read
  // (the token list, say) does not hide a pending ad change and its review link
  const list =
    needs.rows.length === 0 ? null : (
      <ol aria-label="Needs you" className="divide-y divide-border">
        {needs.rows.map((row) => (
          <li key={row.key} className="flex items-start justify-between gap-3 py-2">
            <div className="min-w-0 space-y-0.5">
              <p className="font-medium">{row.title}</p>
              <p className={cn("text-sm", WHOLE)} title={row.detail}>
                {row.detail}
              </p>
              <p className="text-xs text-muted-foreground">
                {[row.project, row.since === null ? null : `since ${utcText(row.since)}`]
                  .filter((part) => part !== null)
                  .join(" · ")}
              </p>
            </div>
            <RowLink row={row} />
          </li>
        ))}
      </ol>
    );
  let body;
  if (needs.failed.length > 0) {
    body = (
      <>
        <ErrorState
          title="Part of Needs you did not load"
          message={`Not loaded: ${needs.failed.join(", ")}. The rest of Home still works.`}
          failedAt={needs.failedAt}
          onRetry={() => {
            void queryClient.refetchQueries({ type: "active" });
          }}
        />
        {list}
      </>
    );
  } else if (!needs.complete) {
    body = <LoadingState label="what needs you" />;
  } else if (needs.rows.length === 0) {
    body = (
      <p className="text-sm text-muted-foreground">
        Nothing needs you. New approvals, failing keys and held memory edits appear here first.
      </p>
    );
  } else {
    body = list;
  }
  return (
    <section aria-labelledby="home-needs-you" className={SECTION}>
      <h2 id="home-needs-you" className="text-lg font-semibold">
        Needs you
      </h2>
      {body}
    </section>
  );
}

function AgentActivity({ query }: { query: ReturnType<typeof useActivity> }) {
  const sessions = query.data?.pages[0]?.events.slice(0, HOME_ROWS);
  return (
    <section aria-labelledby="home-agents" className={SECTION}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="home-agents" className="text-lg font-semibold">
          Agent activity
        </h2>
        {sessions === undefined ? null : (
          <span data-testid="agent-count" className="text-sm text-muted-foreground">
            {agentActivityLabel(sessions)}
          </span>
        )}
        <Link to="/activity" className="text-sm underline-offset-4 hover:underline">
          All activity →
        </Link>
      </div>
      {sessions === undefined ? (
        <QueryFallback query={query} label="agent activity" />
      ) : (
        <ul aria-label="Agent sessions" className="divide-y divide-border">
          {sessions.map((s) => (
            <li key={s.event_id} className="space-y-0.5 py-2">
              <p className="text-xs text-muted-foreground">{timeRange(s)}</p>
              <p className={cn("font-medium", WHOLE)} title={s.actor}>
                {s.actor}
              </p>
              <p className="text-sm">
                {projectsText(s)} · {s.call_count ?? s.calls?.length ?? 0}{" "}
                {(s.call_count ?? 0) === 1 ? "call" : "calls"}
              </p>
              <p
                className={cn("text-sm text-muted-foreground", WHOLE)}
                title={plainSummary(s.summary)}
              >
                {plainSummary(s.summary)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function MemoryChanges() {
  const query = useActivity({ kind: "memory" }, { limit: HOME_ROWS });
  const events = query.data?.pages[0]?.events.slice(0, HOME_ROWS);
  return (
    <section aria-labelledby="home-memory" className={SECTION}>
      <h2 id="home-memory" className="text-lg font-semibold">
        Memory changes
      </h2>
      {events === undefined ? (
        <QueryFallback query={query} label="memory changes" />
      ) : events.length === 0 ? (
        <EmptyState
          compact
          title="No memory changes yet"
          ask="Ask your agent to write down what it learns about each project in its memory."
          steps={[
            <Link key="projects" to="/projects" className="font-medium text-primary underline">
              Open a project&apos;s Memory tab
            </Link>,
          ]}
        />
      ) : (
        <ul aria-label="Memory changes" className="divide-y divide-border">
          {events.map((e) => (
            <li key={e.event_id} className="space-y-0.5 py-2">
              <p
                className={cn("text-sm", WHOLE)}
                title={`${actorName(e)}: ${plainSummary(e.summary)}`}
              >
                <span className="font-medium">{actorName(e)}</span> {plainSummary(e.summary)}
              </p>
              <p className="text-xs text-muted-foreground">
                {e.projects.map((p) => p.name).join(", ") || "All projects"} · {utcText(e.at)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * The muted line under a source on the Freshness card (P24.33): "Data through 2026-11-04 · last good
 * sync 12 min ago", the UTC time and the reader's time on hover; a demo source has sample data only.
 */
function CellDates({ cell }: { cell: FreshnessCell }) {
  const through = cell.coveredThrough ?? "—";
  if (cell.bucket === "demo") {
    return <p className="text-xs text-muted-foreground">Sample data through {through}</p>;
  }
  return (
    <p className="text-xs text-muted-foreground">
      Data through {through} ·{" "}
      {cell.lastSuccess === null ? (
        "no good sync yet"
      ) : (
        <>
          last good sync <UtcTime value={cell.lastSuccess} relative="age" />
        </>
      )}
    </p>
  );
}

function FreshnessSection() {
  const connections = useConnections();
  const projects = useProjects();
  const setup = useSetupState(true);
  // P24.90: a demo source's data runs through the demo window end, the same day the demo band shows
  const demoEnd = demoWindowEnd(setup.data?.demo);
  const rows =
    connections.data === undefined || projects.data === undefined
      ? undefined
      : projectFreshness(connections.data, projects.data, new Date(), demoEnd);
  return (
    <section aria-labelledby="home-freshness" className={SECTION}>
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="home-freshness" className="text-lg font-semibold">
          Freshness
        </h2>
        <Link to="/data" className="text-sm underline-offset-4 hover:underline">
          Data →
        </Link>
      </div>
      {rows === undefined ? (
        connections.data === undefined ? (
          <QueryFallback query={connections} label="freshness" />
        ) : (
          <QueryFallback query={projects} label="freshness" />
        )
      ) : rows.length === 0 ? (
        <EmptyState
          compact
          title="No source is connected to a project yet"
          ask="Ask your agent to connect your sources; it sends you a page for each key."
          steps={[
            <Link
              key="connections"
              to="/connections"
              className="font-medium text-primary underline"
            >
              Connect a source
            </Link>,
          ]}
        />
      ) : (
        <ul aria-label="Freshness by project and source" className="space-y-3">
          {rows.map((row) => (
            <li key={row.projectId} className="space-y-1">
              <p className="font-medium">{row.name}</p>
              <p className="text-xs text-muted-foreground">{row.label}</p>
              <ul aria-label={`${row.name} sources`} className="flex flex-wrap gap-x-4 gap-y-2">
                {row.cells.map((cell) => (
                  <li key={cell.source} className="space-y-0.5">
                    <span
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs",
                        FRESHNESS_TONE_CLASS[cell.bucket],
                      )}
                    >
                      <FreshnessIcon bucket={cell.bucket} />
                      <span className="text-foreground">{cell.name}</span> <span>{cell.label}</span>
                    </span>
                    <CellDates cell={cell} />
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted-foreground">
        Fresh = the last sync worked. Stores report a day or more late.
      </p>
    </section>
  );
}

/** First run (X-32): nothing has called MIA yet; connect the agent and wait for its first call. */
function FirstRun() {
  const tab = useMcpTab();
  return (
    <section aria-labelledby="home-first-run" className={SECTION}>
      <h2 id="home-first-run" className="text-lg font-semibold">
        Connect your agent
      </h2>
      {tab.data === undefined ? (
        <QueryFallback query={tab} label="the agent line" />
      ) : (
        <>
          {/* P24.59 (INDIE-07): without the local agent grant agent-header makes no token */}
          <p className="text-sm">
            {liveGrant(tab.data) === undefined
              ? "Allow the agent on this machine first; then Claude Code needs no token."
              : "Claude Code on this computer needs no token."}{" "}
            Other clients get one in{" "}
            <Link to="/agents" className="underline underline-offset-4">
              Agents &amp; access
            </Link>
            .
          </p>
          {liveGrant(tab.data) === undefined ? <AllowAgentDetails /> : null}
          <CopySnippet
            kind="command"
            label="Claude Code command"
            text={helperClientLine(tab.data.endpoint)}
          />
          <p className="text-sm">Then say to your agent:</p>
          <CopySnippet kind="command" label="What to ask your agent" text={AGENT_SETUP_ASK} />
        </>
      )}
      <p role="status" className="text-sm text-muted-foreground">
        Waiting for the first call…
      </p>
    </section>
  );
}

/** Demo data (P20.06, P22.08): the dates it covers and what to ask, copy-only (MIA never answers). */
function DemoBand({ setup }: { setup: SetupState }) {
  const [copied, setCopied] = useState<string | null>(null);
  const range = demoWindowLabel(setup.demo);
  if (range === null) return null;
  return (
    <section aria-labelledby="home-demo" className={SECTION}>
      <h2 id="home-demo" className="text-lg font-semibold">
        {range}
      </h2>
      <p className="text-sm text-muted-foreground">
        Nothing syncs and no account is touched. Questions about later dates come back empty.
      </p>
      {setup.starter_questions.length === 0 ? null : (
        <>
          <h3 id="home-ask" className="text-sm font-medium">
            Ask your agent
          </h3>
          <ul aria-labelledby="home-ask" className="flex flex-wrap gap-2">
            {setup.starter_questions.map((q) => (
              <li key={q.text}>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-auto text-left whitespace-normal"
                  aria-label={`Copy: ${q.text}`}
                  onClick={() => {
                    void navigator.clipboard.writeText(q.text).then(() => {
                      setCopied(q.text);
                    });
                  }}
                >
                  {q.text}
                </Button>
              </li>
            ))}
          </ul>
          <span role="status" className="sr-only">
            {copied === null ? "" : "Question copied"}
          </span>
        </>
      )}
    </section>
  );
}

/**
 * Home at `/` (P24.02, ADR-0060, mockups 01, 01e, 01l, 02a, 02b): is MIA working, what did my agent do,
 * does anything need me. Every count comes from the one Needs you selector the sidebar badges use (J-20);
 * a part shows a number only once its query answered. Home only reads.
 */
export function HomeConsole() {
  const setup = useSetupState(true);
  const needs = useNeedsYou();
  const agents = useActivity(
    { kind: "agent" },
    { limit: HOME_ROWS, pollWhileEmpty: FIRST_CALL_POLL_MS },
  );
  const sessions = agents.data?.pages[0]?.events;
  const noCallYet = sessions !== undefined && sessions.length === 0;

  let headline: string;
  // P24.60 (INDIE-08): before the first agent call Home still names what waits, as the sidebar badges do
  if (noCallYet)
    headline =
      needs.total > 0
        ? `${needsYouHeadline(needs.total)} Connect your agent; it does the rest.`
        : "MIA is running. Connect your agent; it does the rest.";
  else if (needs.complete) headline = needsYouHeadline(needs.total);
  else if (needs.failed.length > 0) headline = "Part of Home did not load.";
  else headline = "Checking what needs you…";

  return (
    <section className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold">Home</h1>
          <p data-testid="home-headline" className="text-lg">
            {needs.complete && needs.total === 0 && !noCallYet ? (
              <CircleCheckIcon aria-hidden="true" className="mr-1 inline size-5 text-success" />
            ) : null}
            {headline}
          </p>
        </div>
        <Link to="/settings/system" className="text-sm underline-offset-4 hover:underline">
          Settings →
        </Link>
      </header>
      {setup.data === undefined ? null : <DemoBand setup={setup.data} />}
      <SystemLine />
      {noCallYet ? (
        <>
          {needs.rows.length > 0 || needs.failed.length > 0 ? (
            <NeedsYouSection needs={needs} />
          ) : null}
          <FirstRun />
        </>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          <NeedsYouSection needs={needs} />
          <AgentActivity query={agents} />
          <FreshnessSection />
          <MemoryChanges />
        </div>
      )}
    </section>
  );
}
