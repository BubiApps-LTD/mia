// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { useState } from "react";

import type { ProposalListItem } from "@/api/client";
import { useActions } from "@/api/queries";
import { WriteSettingsSection } from "@/actions/write-settings";
import { platformLabel, statusLabel, words } from "@/actions/shared";
import { ErrorText } from "@/components/form";
import { Button } from "@/components/ui/button";
import { formatUtc } from "@/connections/shared";

function statusesText(statuses: Record<string, number>): string {
  return Object.entries(statuses)
    .map(([status, count]) => `${String(count)} ${statusLabel(status).toLowerCase()}`)
    .join(", ");
}

function ProposalRow({ proposal }: { proposal: ProposalListItem }) {
  return (
    <li className="space-y-1 rounded-md border border-border p-3">
      <p className="font-medium">
        <Link
          to="/actions/$proposalId"
          params={{ proposalId: proposal.proposal_id }}
          className="underline"
        >
          Review {proposal.proposal_id}
        </Link>{" "}
        <span className="text-sm text-muted-foreground">· project {proposal.project_name}</span>
      </p>
      <p className="text-sm text-muted-foreground">
        Proposed {formatUtc(proposal.created_at)} · expires {formatUtc(proposal.expires_at)}
      </p>
      <ul className="list-disc pl-5 text-sm">
        {proposal.actions.map((action) => (
          <li key={action.action_id}>
            {words(action.action_type)} on {action.entity} ({platformLabel(action.source)}):{" "}
            {statusLabel(action.status)}
          </li>
        ))}
      </ul>
      <p className="text-sm">{statusesText(proposal.statuses)}</p>
    </li>
  );
}

/** The Actions page: open proposals of every project, the history and the write guardrails. */
export function ActionsPage() {
  const [view, setView] = useState<"open" | "history">("open");
  const list = useActions(view);
  return (
    <section className="space-y-6">
      <nav aria-label="Breadcrumb" className="text-sm">
        <Link to="/" className="underline">
          All projects
        </Link>
      </nav>
      <h1 className="text-2xl font-semibold">Actions</h1>
      <p className="text-muted-foreground">
        Changes your agents proposed to ad accounts. Nothing is sent until you approve an action
        here; MIA checks it again against the platform and your guardrails before sending it.
      </p>
      <section className="space-y-3" aria-labelledby="actions-proposals">
        <h2 id="actions-proposals" className="text-xl font-semibold">
          Proposals
        </h2>
        <div className="flex gap-2" role="group" aria-label="Which proposals">
          <Button
            variant={view === "open" ? "default" : "outline"}
            aria-pressed={view === "open"}
            onClick={() => {
              setView("open");
            }}
          >
            Open
          </Button>
          <Button
            variant={view === "history" ? "default" : "outline"}
            aria-pressed={view === "history"}
            onClick={() => {
              setView("history");
            }}
          >
            History
          </Button>
        </div>
        {list.isError ? <ErrorText>{list.error.message}</ErrorText> : null}
        {list.data === undefined ? null : (
          <>
            <p className="text-sm">
              {String(list.data.pending_approval)} action(s) waiting for approval.
            </p>
            {list.data.proposals.length === 0 ? (
              <p className="text-muted-foreground">
                {view === "open" ? "No open proposal." : "No proposal yet."}
              </p>
            ) : (
              <ul className="space-y-2" aria-label="Proposals">
                {list.data.proposals.map((proposal) => (
                  <ProposalRow key={proposal.proposal_id} proposal={proposal} />
                ))}
              </ul>
            )}
          </>
        )}
      </section>
      <WriteSettingsSection />
    </section>
  );
}
