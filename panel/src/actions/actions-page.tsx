// SPDX-License-Identifier: AGPL-3.0-only

import { Link, useNavigate } from "@tanstack/react-router";
import { ShieldCheck, TriangleAlertIcon } from "lucide-react";

import { useActionPages, useHeldWrites, useWriteSettings } from "@/api/queries";
import { MasterSwitchBadge } from "@/actions/write-settings";
import { actionTitle, platformLabel, useCampaignNames } from "@/actions/shared";
import { CampaignNote } from "@/actions/campaign-note";
import { DemoSandboxNote } from "@/actions/demo-sandbox-note";
import {
  adState,
  decisionsText,
  IN_PROGRESS_STATUSES,
  masterOffCallout,
  type InboxItem,
  type InboxSearch,
  inboxItems,
  memoryState,
  memoryTitle,
} from "@/actions/inbox";
import { InboxDetail, InboxStateBadge } from "@/actions/inbox-detail";
import { EmptyState, LoadingState, QueryFallback } from "@/components/states";
import { StatusHeader } from "@/components/status-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { UtcTime } from "@/components/utc-time";
import { cn } from "@/lib/utils";
import { FILTER_CHIP_PRESSED_CLASS } from "@/theme/controls";

/** One row of the inbox list: state, what it is, project and agent, when. The whole row selects it. */
function InboxRow({
  item,
  selected,
  search,
}: {
  item: InboxItem;
  selected: boolean;
  search: InboxSearch;
}) {
  const state =
    item.kind === "ad"
      ? adState(item.action.status, item.action.outcome_kind)
      : memoryState(item.held.proposal_status);
  const names = useCampaignNames();
  const title = item.kind === "ad" ? actionTitle(item.action, names) : memoryTitle(item.held);
  const who =
    item.kind === "ad"
      ? `${item.proposal.project_name} · by ${item.proposal.proposed_by}`
      : `${item.projectName} · by ${item.held.client_name ?? "Agent"}`;
  return (
    <li>
      <Link
        to="/actions"
        search={{ ...search, item: item.key }}
        aria-current={selected ? "true" : undefined}
        className={cn(
          "block space-y-1 rounded-lg border border-border bg-card p-3 hover:bg-muted",
          selected && "border-foreground ring-1 ring-foreground",
        )}
      >
        <span className="flex flex-wrap items-center justify-between gap-2">
          <InboxStateBadge state={state} />
          <span className="text-xs text-muted-foreground">
            {item.kind === "ad" ? platformLabel(item.action.source) : "Memory"} ·{" "}
            <UtcTime value={item.at} />
          </span>
        </span>
        {item.kind === "ad" && item.action.demo_sandbox ? (
          <DemoSandboxNote source={item.action.source} />
        ) : null}
        <span className="block text-sm font-medium break-words">{title}</span>
        {item.kind === "ad" ? (
          <CampaignNote
            campaignId={item.action.campaign_id}
            connectionId={item.action.connection_id}
            names={names}
          />
        ) : null}
        <span className="block text-xs break-words text-muted-foreground">{who}</span>
      </Link>
    </li>
  );
}

type Kind = "all" | "ad" | "memory";

const KINDS: readonly (readonly [Kind, string])[] = [
  ["all", "All"],
  ["ad", "Ad changes"],
  ["memory", "Memory edits"],
];

/**
 * The guardrails' state with the way to them (V-10): when ad account changes are off, a callout says
 * what that means and links to Guardrails; when on, the badge with the Guardrails link.
 */
function GuardrailsSummary({
  waiting,
  inProgress,
}: {
  waiting: number | undefined;
  inProgress: number;
}) {
  const settings = useWriteSettings();
  if (settings.data === undefined || waiting === undefined) return null;
  if (!settings.data.master_switch) {
    return (
      <Alert variant="info" role="status">
        <ShieldCheck aria-hidden="true" />
        <AlertTitle>Ad account changes are off</AlertTitle>
        <AlertDescription className="space-y-2">
          <p>{masterOffCallout(waiting, inProgress)}</p>
          <Button asChild size="sm" variant="outline">
            <Link to="/actions/guardrails">Review guardrails</Link>
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-4 py-3">
      <MasterSwitchBadge on named />
      <Link
        to="/actions/guardrails"
        className="inline-flex items-center gap-1 text-sm font-medium underline"
      >
        <ShieldCheck aria-hidden="true" className="size-4" />
        Guardrails
      </Link>
      <span className="text-sm text-muted-foreground">
        What your agent may suggest and the limits each change must stay within.
      </span>
    </div>
  );
}

/**
 * The Approvals inbox (`/actions`, P24.04): ad changes the agent proposed and memory edits held for the
 * owner in one list with a kind filter, the selected item beside it with its state, values, decision bar
 * and trail. The tab, the kind and the selected item live in the URL (X-29). The inbox itself never
 * approves an ad change: Apply leads to the proposal review (U-02, ADR-0044).
 */
export function ActionsPage({ search }: { search: InboxSearch }) {
  const view = search.view === "history" ? "history" : "open";
  const kind: Kind = search.kind ?? "all";
  const navigate = useNavigate();
  const list = useActionPages(view);
  const memory = useHeldWrites();
  const heldCount = memory.held.reduce((n, p) => n + p.proposals.length, 0);
  const all = list.data === undefined ? [] : inboxItems(list.data.proposals, memory.held, view);
  const counts: Record<Kind, number> = {
    all: all.length,
    ad: all.filter((i) => i.kind === "ad").length,
    memory: all.filter((i) => i.kind === "memory").length,
  };
  const shown = kind === "all" ? all : all.filter((i) => i.kind === kind);
  const selected = shown.find((i) => i.key === search.item) ?? shown[0];
  // Pending's count and the banner add up (P24.24): the backend's waiting count plus the listed
  // apply-it-yourself steps, the held edits, and the listed open actions that wait on MIA.
  const openStatuses =
    view === "open" ? all.flatMap((i) => (i.kind === "ad" ? [i.action.status] : [])) : [];
  const manual = openStatuses.filter((s) => s === "manual_required").length;
  const inProgress = openStatuses.filter((s) => IN_PROGRESS_STATUSES.has(s)).length;
  const decisions = list.data === undefined ? 0 : list.data.pending_approval + manual + heldCount;
  // P24.34: a held edit that could not be read may still wait, so an empty inbox is not "Nothing waits"
  const heldUnread = memory.failed.length > 0;
  const heldUnsettled = view === "open" && kind !== "ad" && (memory.loading || heldUnread);
  const waiting =
    list.data === undefined
      ? null
      : decisionsText(
          list.data.pending_approval + manual,
          heldCount,
          inProgress,
          // P24.46: older pages may hold more manual changes, so the summary says "50+" like the chips
          view === "open" && list.hasNextPage,
        );
  const base: InboxSearch = {
    ...(view === "history" ? { view: "history" as const } : {}),
    ...(kind === "all" ? {} : { kind }),
  };

  function go(next: InboxSearch) {
    void navigate({ to: "/actions", search: next });
  }

  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Approvals</h1>
        <p className="text-muted-foreground">
          Ad changes your agent suggests and memory edits held for you wait here for your decision.
          MIA re-checks each ad change against your guardrails before sending it.
        </p>
      </header>
      {list.data === undefined || memory.loading ? null : decisions === 0 && heldUnread ? (
        <StatusHeader
          tone="attention"
          word="Not checked"
          cause={
            memory.unknown
              ? "Held memory edits did not load because the project list did not load; no ad change waits."
              : `Held memory edits of ${memory.failed.join(", ")} did not load; no ad change waits.`
          }
        />
      ) : (
        <StatusHeader
          // P24 review r1: a change MIA is still sending or checking is not "Nothing waits"
          tone={decisions > 0 ? "attention" : inProgress > 0 ? "quiet" : "fresh"}
          word={
            decisions > 0 ? "Waiting for you" : inProgress > 0 ? "In progress" : "Nothing waits"
          }
          cause={waiting ?? "No ad change or memory edit waits for your decision."}
        />
      )}
      <GuardrailsSummary waiting={list.data?.pending_approval} inProgress={inProgress} />
      {memory.failed.length === 0 ? null : (
        <Alert variant="warning" role="status">
          <AlertTitle>Some held memory edits could not be read</AlertTitle>
          <AlertDescription>
            {memory.unknown
              ? "The project list did not load, so no project's held memory edits were read."
              : `Projects: ${memory.failed.join(", ")}.`}{" "}
            Reload the page to try again.
          </AlertDescription>
        </Alert>
      )}
      <Tabs
        value={view}
        onValueChange={(value) => {
          go(
            value === "history"
              ? { ...base, view: "history" }
              : { ...(kind === "all" ? {} : { kind }) },
          );
        }}
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <TabsList variant="line" aria-label="Which items">
            <TabsTrigger value="open">Pending</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
          </TabsList>
          <div role="group" aria-label="Kind" className="flex flex-wrap gap-1">
            {KINDS.map(([value, label]) => (
              <Button
                key={value}
                size="sm"
                variant="outline"
                className={kind === value ? FILTER_CHIP_PRESSED_CLASS : undefined}
                aria-pressed={kind === value}
                onClick={() => {
                  go({
                    ...(view === "history" ? { view: "history" as const } : {}),
                    ...(value === "all" ? {} : { kind: value }),
                  });
                }}
              >
                {label}{" "}
                <Badge variant="muted">
                  {counts[value]}
                  {/* P24 review r1: older pages are not loaded yet, so the loaded rows are a lower bound */}
                  {list.hasNextPage && value !== "memory" ? "+" : null}
                </Badge>
              </Button>
            ))}
          </div>
        </div>
        <TabsContent value={view} className="space-y-3 pt-3">
          <QueryFallback query={list} label="approvals" />
          {list.data === undefined ? null : (
            <div className="grid gap-4 lg:grid-cols-[minmax(0,24rem)_minmax(0,1fr)]">
              <div className="min-w-0 space-y-3">
                {shown.length === 0 && heldUnsettled ? (
                  memory.loading ? (
                    <LoadingState label="held memory edits" />
                  ) : (
                    <p
                      className="flex items-center gap-1.5 text-sm text-muted-foreground"
                      data-inbox="unknown"
                    >
                      <TriangleAlertIcon
                        className="size-4 shrink-0 text-warning"
                        aria-hidden="true"
                      />
                      {kind === "memory"
                        ? "Not checked: held memory edits did not load."
                        : "No ad change waits. Not checked: held memory edits did not load."}
                    </p>
                  )
                ) : shown.length === 0 ? (
                  <EmptyState
                    compact
                    title={
                      view === "open"
                        ? kind === "all"
                          ? "Nothing waits for you"
                          : "Nothing of this kind waits for you"
                        : kind === "memory"
                          ? "Decided memory edits are in each note's History"
                          : "No decided ad changes yet"
                    }
                    ask="Ask your agent to look for ad changes worth making and suggest them here."
                    steps={[
                      <Link
                        key="activity"
                        to="/activity"
                        className="font-medium text-primary underline"
                      >
                        See what your agent did
                      </Link>,
                    ]}
                  >
                    {view === "open"
                      ? "When your agent suggests an ad change or holds a memory edit for you, it shows up here."
                      : "Every decision is also in Activity."}
                  </EmptyState>
                ) : (
                  <ul className="min-w-0 space-y-2" aria-label="Inbox">
                    {shown.map((item) => (
                      <InboxRow
                        key={item.key}
                        item={item}
                        selected={item === selected}
                        search={base}
                      />
                    ))}
                  </ul>
                )}
                {/* P24.21: the list reads 50 proposals a page; older ones load here, so none is out of reach */}
                {list.hasNextPage && kind !== "memory" ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={list.isFetchingNextPage}
                    onClick={() => void list.fetchNextPage()}
                  >
                    {list.isFetchingNextPage
                      ? "Loading older ad changes…"
                      : "Show older ad changes"}
                  </Button>
                ) : null}
              </div>
              {shown.length === 0 ? null : <InboxDetail item={selected} />}
            </div>
          )}
        </TabsContent>
      </Tabs>
    </section>
  );
}
