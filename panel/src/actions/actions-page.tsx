// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import type { ProposalListItem } from "@/api/client";
import { useActions, useWriteSettings } from "@/api/queries";
import { MasterSwitchBadge } from "@/actions/write-settings";
import { platformLabel, words } from "@/actions/shared";
import { StatusBadge } from "@/actions/status-badge";
import { QueryFallback } from "@/components/states";
import { StatusHeader } from "@/components/status-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { LocalTime } from "@/components/local-time";

/** "3 waiting for approval"; nothing when none is waiting (the empty state says it). */
function waitingText(count: number): string | null {
  if (count <= 0) return null;
  return `${String(count)} ${count === 1 ? "change" : "changes"} waiting for approval`;
}

function ProposalRow({ proposal }: { proposal: ProposalListItem }) {
  return (
    <li className="space-y-2 rounded-lg border border-border bg-card p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-medium">
          <Link
            to="/actions/$proposalId"
            params={{ proposalId: proposal.proposal_id }}
            className="underline"
          >
            Review <span className="font-mono">{proposal.proposal_id}</span>
          </Link>{" "}
          <span className="text-sm text-muted-foreground">· project {proposal.project_name}</span>
        </p>
        <p className="text-xs text-muted-foreground">
          Suggested <LocalTime value={proposal.created_at} /> · expires{" "}
          <LocalTime value={proposal.expires_at} />
        </p>
      </div>
      <ul className="space-y-1 text-sm" aria-label={`Changes in ${proposal.proposal_id}`}>
        {proposal.actions.map((action) => (
          <li key={action.action_id} className="flex flex-wrap items-center gap-2">
            <span>
              {words(action.action_type)} on <span className="font-mono">{action.entity}</span> (
              {platformLabel(action.source)})
            </span>
            <StatusBadge status={action.status} />
          </li>
        ))}
      </ul>
    </li>
  );
}

export const MASTER_OFF_CALLOUT =
  "Your agent can't suggest changes and nothing is sent. Turn them on in Guardrails.";

/**
 * The guardrails' state with the way to them (V-10): when ad account changes are off, a callout says
 * what that means and links to Guardrails; when on, the badge with the Guardrails link.
 */
function GuardrailsSummary() {
  const settings = useWriteSettings();
  if (settings.data === undefined) return null;
  if (!settings.data.master_switch) {
    return (
      <Alert variant="info" role="status">
        <ShieldCheck aria-hidden="true" />
        <AlertTitle>Ad account changes are off</AlertTitle>
        <AlertDescription className="space-y-2">
          <p>{MASTER_OFF_CALLOUT}</p>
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

type View = "open" | "history";

/** The Approvals page (`/actions`): suggested changes of every project, pending and history (V-10, V-20). */
export function ActionsPage() {
  const [view, setView] = useState<View>("open");
  const list = useActions(view);
  const waiting = list.data === undefined ? null : waitingText(list.data.pending_approval);
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Approvals</h1>
        <p className="text-muted-foreground">
          Ad changes your agent suggests wait here for your OK. MIA re-checks each one against your
          guardrails before sending it.
        </p>
      </header>
      {list.data === undefined ? null : (
        <StatusHeader
          tone={waiting === null ? "fresh" : "attention"}
          word={waiting === null ? "Nothing waits" : "Waiting for you"}
          cause={waiting === null ? "No suggested change waits for your approval." : `${waiting}.`}
        />
      )}
      <GuardrailsSummary />
      <section className="space-y-3" aria-labelledby="actions-proposals">
        <h2 id="actions-proposals" className="text-lg font-semibold">
          Suggested changes
        </h2>
        <Tabs
          value={view}
          onValueChange={(value) => {
            setView(value as View);
          }}
        >
          <TabsList variant="line" aria-label="Which suggested changes">
            <TabsTrigger value="open">Pending</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
          </TabsList>
          <TabsContent value={view} className="space-y-3 pt-3">
            <QueryFallback query={list} label="changes" />
            {list.data === undefined ? null : (
              <>
                {list.data.proposals.length === 0 ? (
                  <p className="rounded-lg border border-dashed border-border p-6 text-center text-muted-foreground">
                    {view === "open"
                      ? "No pending changes. When your agent suggests a budget or status change, it shows up here for your approval."
                      : "No suggested changes yet."}
                  </p>
                ) : (
                  <ul className="space-y-3" aria-label="Suggested changes">
                    {list.data.proposals.map((proposal) => (
                      <ProposalRow key={proposal.proposal_id} proposal={proposal} />
                    ))}
                  </ul>
                )}
              </>
            )}
          </TabsContent>
        </Tabs>
      </section>
    </section>
  );
}
