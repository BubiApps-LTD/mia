// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import type { ProposalListItem } from "@/api/client";
import { useActions, useWriteSettings } from "@/api/queries";
import { MasterSwitchBadge } from "@/actions/write-settings";
import { platformLabel, words } from "@/actions/shared";
import { StatusBadge } from "@/actions/status-badge";
import { ErrorText } from "@/components/form";
import { Button } from "@/components/ui/button";
import { formatUtc } from "@/connections/shared";

/** "3 waiting for approval"; nothing when none is waiting (the empty state says it). */
function waitingText(count: number): string | null {
  if (count <= 0) return null;
  return `${String(count)} ${count === 1 ? "change" : "changes"} waiting for approval`;
}

function ProposalRow({ proposal }: { proposal: ProposalListItem }) {
  return (
    <li className="space-y-2 rounded-lg border-2 border-border bg-card p-4">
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
          Proposed {formatUtc(proposal.created_at)} · expires {formatUtc(proposal.expires_at)}
        </p>
      </div>
      <ul className="space-y-1 text-sm" aria-label={`Actions of ${proposal.proposal_id}`}>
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

/** The guardrails' state with the way to them: the master switch lives on its own page (P13.12). */
function GuardrailsSummary() {
  const settings = useWriteSettings();
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border-2 border-border bg-card px-4 py-3">
      {settings.data === undefined ? null : <MasterSwitchBadge on={settings.data.master_switch} />}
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

/** The Approvals page (`/actions`): open proposals of every project and the history. */
export function ActionsPage() {
  const [view, setView] = useState<"open" | "history">("open");
  const list = useActions(view);
  const waiting = list.data === undefined ? null : waitingText(list.data.pending_approval);
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Approvals</h1>
        <p className="text-muted-foreground">
          Changes your agents proposed to ad accounts. Nothing is sent until you approve an action
          here; MIA checks it again against the platform and your guardrails before sending it.
        </p>
      </header>
      <GuardrailsSummary />
      <section className="space-y-3" aria-labelledby="actions-proposals">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="actions-proposals" className="text-lg font-semibold">
            Proposals
          </h2>
          <div className="flex gap-2" role="group" aria-label="Which proposals">
            <Button
              size="sm"
              variant={view === "open" ? "default" : "outline"}
              aria-pressed={view === "open"}
              onClick={() => {
                setView("open");
              }}
            >
              Open
            </Button>
            <Button
              size="sm"
              variant={view === "history" ? "default" : "outline"}
              aria-pressed={view === "history"}
              onClick={() => {
                setView("history");
              }}
            >
              History
            </Button>
          </div>
        </div>
        {list.isError ? <ErrorText>{list.error.message}</ErrorText> : null}
        {list.data === undefined ? null : (
          <>
            {waiting === null ? null : <p className="text-sm font-medium">{waiting}.</p>}
            {list.data.proposals.length === 0 ? (
              <p className="rounded-lg border-2 border-dashed border-border p-6 text-center text-muted-foreground">
                {view === "open"
                  ? "No pending changes. When your agent suggests a budget or status change, it shows up here for your approval."
                  : "No proposal yet."}
              </p>
            ) : (
              <ul className="space-y-3" aria-label="Proposals">
                {list.data.proposals.map((proposal) => (
                  <ProposalRow key={proposal.proposal_id} proposal={proposal} />
                ))}
              </ul>
            )}
          </>
        )}
      </section>
    </section>
  );
}
