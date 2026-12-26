// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type SyntheticEvent, useState } from "react";

import type { ActionOutcome, ActionReview, ProposalReview } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ACTIONS_QUERY_KEY, useAuthStatus, useProposalReview } from "@/api/queries";
import {
  actionCurrency,
  actionLabel,
  actionTitle,
  afterText,
  beforeCaption,
  type CampaignNames,
  engineDetailText,
  ENTITY_WORDS,
  entityLabel,
  entityMayHaveChanged,
  fieldLabel,
  fieldValueText,
  guardrailText,
  platformLabel,
  REJECT_CODES,
  REJECT_TEXT_MAX,
  type RejectCode,
  sourceWord,
  UNDO_NOTICE,
  useCampaignNames,
  useWritesOff,
  VALUE_LABELS,
} from "@/actions/shared";
import { CampaignNote } from "@/actions/campaign-note";
import { DemoSandboxNote } from "@/actions/demo-sandbox-note";
import { EvidenceList } from "@/actions/evidence";
import { actorName, adState, engineDetail } from "@/actions/inbox";
import { useRejectChoice } from "@/actions/reject-choice";
import { StatusBadge } from "@/actions/status-badge";
import { ReauthSentence, WritesOffNote } from "@/actions/writes-off";
import { QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { reauthBody, reauthMissing } from "@/components/human-link";
import { ReauthFields } from "@/components/human-page";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { UtcTime } from "@/components/utc-time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { utcInText } from "@/lib/time";

/** The note for the agent under a reject choice, at most `REJECT_TEXT_MAX` characters. */
export function RejectNote({
  hint,
  text,
  setText,
}: {
  hint: string;
  text: string;
  setText: (text: string) => void;
}) {
  return (
    <Field
      label="Note for your agent"
      hint={`Optional, needed for Other; at most ${String(REJECT_TEXT_MAX)} characters.${hint}`}
    >
      {(id, hintId) => (
        <Textarea
          id={id}
          aria-describedby={hintId}
          maxLength={REJECT_TEXT_MAX}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
          }}
        />
      )}
    </Field>
  );
}

/** Rejecting asks for one code and optional text (`other` needs text); the agent reads both. */
export function RejectForm({
  label,
  busy,
  onCancel,
  onReject,
}: {
  label: string;
  busy: boolean;
  onCancel: () => void;
  onReject: (code: RejectCode, text: string) => void;
}) {
  const { code, setCode, text, setText, missing, unpicked, submit } = useRejectChoice(onReject);

  return (
    <form className="space-y-2 rounded-md border border-border p-3" onSubmit={submit}>
      <Field label="Why reject it?">
        {(id) => (
          <NativeSelect
            id={id}
            value={code ?? ""}
            onChange={(e) => {
              setCode(e.target.value as RejectCode);
            }}
          >
            <NativeSelectOption value="" disabled>
              Choose a reason
            </NativeSelectOption>
            {REJECT_CODES.map(([value, text]) => (
              <NativeSelectOption key={value} value={value}>
                {text}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        )}
      </Field>
      <RejectNote hint=" Your agent reads it." text={text} setText={setText} />
      {unpicked && code === null ? <ErrorText>Pick a reason.</ErrorText> : null}
      {missing ? <ErrorText>Say why you reject it.</ErrorText> : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="outline"
          disabled={busy}
          aria-label={`Confirm rejecting ${label}`}
        >
          Reject this change
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/**
 * An outcome in the one state word, with the engine's note as a sentence (P24.25); the word follows the
 * engine's `outcome_kind` ("Not confirmed", "Blocked"), as in the approval box (P24.72).
 */
function outcomeText(
  outcome: ActionOutcome,
  action: { source: string; demo_sandbox?: boolean } | undefined,
): string {
  const status = adState(outcome.status, outcome.outcome_kind).word;
  // the outcome detail is the engine's own note (read-back, refusal): its instants read as UTC (P24.23);
  // a demo connection's change was read back from the demo sandbox (P24.54)
  return outcome.detail === null
    ? status
    : `${status}. ${engineDetailText(utcInText(outcome.detail), action === undefined ? "" : sourceWord(action))}`;
}

/** Refreshes the proposal and the lists after a change. */
function useRefresh() {
  const queryClient = useQueryClient();
  return () => void queryClient.invalidateQueries({ queryKey: ACTIONS_QUERY_KEY });
}

/**
 * P24.88: a pending change whose entity another MIA change altered after the live read. MIA knows only its
 * own changes: one made outside MIA is not detected, and the full review's live re-check stays the guard.
 * A change another project made (the entity moved between projects) is not named or dated here (U-09).
 */
export function EntityChangedAlert({ action }: { action: ActionReview }) {
  const changed = action.entity_changed_since;
  if (!entityMayHaveChanged(action)) return null;
  const kind = (ENTITY_WORDS[action.entity_kind] ?? "entity").toLowerCase();
  if (changed == null) {
    return (
      <Alert variant="warning" role="status">
        <AlertTitle>This {kind} may have changed since the agent suggested this</AlertTitle>
        <AlertDescription>
          <p>
            The Before value below is from <UtcTime value={action.live_read_at} /> and may be out of
            date. The full review reads the live value again and refuses a change made on old data.
          </p>
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <Alert variant="warning" role="status">
      <AlertTitle>This {kind} changed since the agent suggested this</AlertTitle>
      <AlertDescription>
        <p>
          MIA applied an earlier change ({actionLabel(changed.action_type)}) at{" "}
          <UtcTime value={changed.applied_at} />. The Before value below is from{" "}
          <UtcTime value={action.live_read_at} />; the full review reads the live value again and
          refuses a change made on old data.
        </p>
      </AlertDescription>
    </Alert>
  );
}

export function DiffTable({ action }: { action: ActionReview }) {
  const currency = actionCurrency(action);
  return (
    <div
      tabIndex={0}
      role="region"
      aria-label={`Change of action ${String(action.seq)}`}
      className="rounded-md border border-border"
    >
      <Table>
        <TableCaption className="mt-0 caption-top px-2 py-1 text-left text-xs">
          {beforeCaption(action.source)} <UtcTime value={action.live_read_at} />
        </TableCaption>
        <TableHeader className="bg-muted/50">
          <TableRow>
            <TableHead scope="col" className="h-8">
              Field
            </TableHead>
            <TableHead scope="col" className="h-8">
              {VALUE_LABELS.before}
            </TableHead>
            <TableHead scope="col" className="h-8">
              {VALUE_LABELS.after}
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {action.diff.map((row) => (
            <TableRow key={row.field}>
              <TableHead scope="row" className="h-auto px-2 py-1 text-xs">
                {fieldLabel(row.field)}
              </TableHead>
              <TableCell className="py-1">
                {fieldValueText(row.field, row.before, currency)}
              </TableCell>
              <TableCell className="py-1 font-medium">
                {fieldValueText(row.field, row.after, currency)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export function Guardrails({ action }: { action: ActionReview }) {
  if (action.guardrails.length === 0) {
    return (
      <p className="text-sm">Guardrails: this action changes no budget, bid or count limit.</p>
    );
  }
  return (
    <ul
      className="list-disc pl-5 text-sm"
      aria-label={`Guardrails of action ${String(action.seq)}`}
    >
      {action.guardrails.map((check) => (
        <li key={check.rule}>{guardrailText(check)}</li>
      ))}
    </ul>
  );
}

function Decision({ action, onDone }: { action: ActionReview; onDone: () => void }) {
  const client = useApi();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<ActionOutcome | null>(null);
  const writesOff = useWritesOff();
  const totp = useAuthStatus().data?.totp_enabled === true;
  const path = { params: { path: { action_id: action.action_id } } };

  async function run(
    request: Promise<{ data?: ActionOutcome; error?: unknown }>,
    fallback: string,
  ) {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await request;
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, fallback));
      return;
    }
    setOutcome(data);
    setPassword("");
    setCode("");
    onDone();
  }

  function approve(e: SyntheticEvent) {
    e.preventDefault();
    if (action.reauthentication_required) {
      const missing = reauthMissing(password, code, totp);
      if (missing !== null) {
        setError(missing);
        return;
      }
    }
    const body = action.reauthentication_required ? reauthBody(password, code, totp) : {};
    void run(
      client.POST("/api/actions/{action_id}/approve", { ...path, body }),
      "The action could not be approved.",
    );
  }

  async function undo() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/actions/{action_id}/undo", path);
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The undo could not be prepared."));
      return;
    }
    onDone();
    void navigate({ to: "/actions/$proposalId", params: { proposalId: data.proposal_id } });
  }

  const label = `action ${String(action.seq)}`;
  return (
    <div className="space-y-2">
      {action.status === "pending_approval" ? (
        <form className="space-y-2" onSubmit={approve}>
          {action.reauthentication_required ? (
            <ReauthFields
              totp={totp}
              password={password}
              code={code}
              onPassword={setPassword}
              onCode={setCode}
              suffix={label}
            />
          ) : null}
          {writesOff ? <WritesOffNote /> : null}
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              disabled={busy || writesOff}
              aria-label={`Approve ${label}`}
              className="h-auto flex-wrap gap-x-1.5 break-words whitespace-normal"
            >
              <span>Approve</span>
              <span className="font-normal opacity-80">sets {afterText(action)}</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              aria-label={`Reject ${label}`}
              aria-expanded={rejecting}
              onClick={() => {
                setRejecting(true);
              }}
            >
              Reject
            </Button>
          </div>
        </form>
      ) : null}
      {action.status === "pending_approval" && rejecting ? (
        <RejectForm
          label={label}
          busy={busy}
          onCancel={() => {
            setRejecting(false);
          }}
          onReject={(reason_code, reason) =>
            void run(
              client.POST("/api/actions/{action_id}/reject", {
                ...path,
                body: { reason_code, reason: reason === "" ? null : reason },
              }),
              "The action could not be rejected.",
            )
          }
        />
      ) : null}
      {action.status === "approved" ? (
        <Button
          variant="outline"
          disabled={busy}
          aria-label={`Retry approved change: ${label}`}
          onClick={() =>
            void run(
              client.POST("/api/actions/{action_id}/execute", path),
              "The action could not be run.",
            )
          }
        >
          Retry approved change
        </Button>
      ) : null}
      {action.status === "manual_required" ? (
        <div className="space-y-2">
          <p className="text-sm">
            {platformLabel(action.source)} does not allow this change through its API. Nothing was
            sent. Apply the change shown above in {platformLabel(action.source)} yourself, then
            verify it here: MIA reads it back from the platform.
          </p>
          {action.manual_link?.startsWith("https://") ? (
            <p className="text-sm">
              <a
                href={action.manual_link}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium underline"
                aria-label={`Open ${label} in ${platformLabel(action.source)}`}
              >
                Open in {platformLabel(action.source)}
              </a>
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={busy}
              aria-label={`Verify ${label}`}
              onClick={() =>
                void run(
                  client.POST("/api/actions/{action_id}/verify-manual", path),
                  "The change could not be verified.",
                )
              }
            >
              Verify the change
            </Button>
            <Button
              variant="outline"
              disabled={busy}
              aria-label={`Close ${label} without applying`}
              onClick={() =>
                void run(
                  client.POST("/api/actions/{action_id}/dismiss-manual", { ...path, body: {} }),
                  "The manual step could not be closed.",
                )
              }
            >
              Close without applying
            </Button>
          </div>
        </div>
      ) : null}
      {action.undo_available ? (
        <Button
          variant="outline"
          disabled={busy}
          aria-label={`Prepare undo for ${label}`}
          onClick={() => void undo()}
        >
          Prepare undo
        </Button>
      ) : null}
      {outcome === null ? null : <p role="status">{outcomeText(outcome, action)}</p>}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

function ActionCard({
  action,
  names,
  onDone,
}: {
  action: ActionReview;
  names: CampaignNames;
  onDone: () => void;
}) {
  return (
    <li className="space-y-3 rounded-lg border border-border bg-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold break-words">
          Action {action.seq}: {actionTitle(action, names)}
        </h3>
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="sr-only">Status: </span>
          <StatusBadge status={action.status} kind={action.outcome_kind} />
          {action.reauthentication_required ? (
            <span className="text-muted-foreground">needs re-authentication</span>
          ) : null}
        </p>
      </div>
      <p className="text-sm break-words text-muted-foreground">
        <span className="font-medium text-foreground">
          {entityLabel(action.entity, action.campaign_id, action.connection_id, names)}
        </span>{" "}
        · {platformLabel(action.source)} · {action.connection_name ?? action.connection_id}
        <CampaignNote
          campaignId={action.campaign_id}
          connectionId={action.connection_id}
          names={names}
        />
        {action.demo_sandbox ? <DemoSandboxNote source={action.source} /> : null}
      </p>
      <EntityChangedAlert action={action} />
      <DiffTable action={action} />
      {action.platform_notes.length === 0 ? null : (
        <ul
          className="list-disc pl-5 text-sm"
          aria-label={`Budget rules of action ${String(action.seq)}`}
        >
          {action.platform_notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      {action.warnings.length === 0 ? null : (
        <ul
          className="list-disc pl-5 text-sm font-medium"
          aria-label={`Warnings of action ${String(action.seq)}`}
        >
          {action.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      <Guardrails action={action} />
      <Decision action={action} onDone={onDone} />
    </li>
  );
}

function ApproveAll({
  proposal,
  names,
  onDone,
}: {
  proposal: ProposalReview;
  names: CampaignNames;
  onDone: () => void;
}) {
  const client = useApi();
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<ActionOutcome[] | null>(null);
  const writesOff = useWritesOff();
  const eligible = proposal.actions.filter((a) => a.approve_all_eligible);
  if (eligible.length < 2 && outcomes === null) return null;

  async function approveAll() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST(
      "/api/actions/proposals/{proposal_id}/approve-all",
      {
        params: { path: { proposal_id: proposal.proposal_id } },
        body: { action_ids: eligible.map((a) => a.action_id), seen: true },
      },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The actions could not be approved."));
      return;
    }
    setOutcomes(data.outcomes);
    setExpanded(false);
    onDone();
  }

  return (
    <section
      className="space-y-2 rounded-lg border border-border bg-card p-4"
      aria-labelledby="approve-all"
    >
      <h2 id="approve-all" className="text-lg font-semibold">
        Approve several changes
      </h2>
      {outcomes !== null ? (
        <ul className="list-disc pl-5 text-sm" aria-label="Outcomes of the combined approval">
          {outcomes.map((o) => (
            <li key={o.action_id}>
              <span className="font-mono">{o.action_id}</span>:{" "}
              {outcomeText(
                o,
                proposal.actions.find((a) => a.action_id === o.action_id),
              )}
            </li>
          ))}
        </ul>
      ) : eligible.length > proposal.approve_all_max ? (
        <p className="text-sm">
          One combined approval covers at most {proposal.approve_all_max} changes; approve these one
          by one.
        </p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            Covers only the pending changes that need no password check and passed every guardrail.
            Each gets its own approval.
          </p>
          <Button
            variant="outline"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded(!expanded);
            }}
          >
            {expanded ? "Hide the list" : `Show the ${String(eligible.length)} changes it covers`}
          </Button>
          {expanded ? (
            <>
              <ul className="list-disc pl-5 text-sm" aria-label="Changes this approval covers">
                {eligible.map((a) => (
                  <li key={a.action_id}>
                    Action {a.seq}: {actionTitle(a, names)} (
                    {a.diff
                      .map(
                        (d) =>
                          `${fieldLabel(d.field)} ${fieldValueText(d.field, d.before, actionCurrency(a))} → ${fieldValueText(d.field, d.after, actionCurrency(a))}`,
                      )
                      .join(", ")}
                    )
                  </li>
                ))}
              </ul>
              {writesOff ? <WritesOffNote /> : null}
              <Button disabled={busy || writesOff} onClick={() => void approveAll()}>
                Approve these {eligible.length} changes
              </Button>
            </>
          ) : null}
        </>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/**
 * The page title in words (P24.26, P24.52): one action names the concrete action ("Pause campaign Willow
 * Fern android sea"), several read "2 suggested changes for Alpha"; never the proposal ID.
 */
function proposalTitle(proposal: ProposalReview, names: CampaignNames): string {
  const [only, ...rest] = proposal.actions;
  if (only === undefined || rest.length > 0) {
    return `${String(proposal.actions.length)} suggested changes for ${proposal.project_name}`;
  }
  return actionTitle(only, names);
}

type TrailEvent = ProposalReview["events"][number];

/** "Action 1 · Waiting for you · Capture laptop": the action by its number, the state word, who did it. */
function trailLine(proposal: ProposalReview, event: TrailEvent): string {
  const seq = proposal.actions.find((a) => a.action_id === event.action_id)?.seq;
  const which = seq === undefined ? "Action" : `Action ${String(seq)}`;
  return `${which} · ${adState(event.to_status).word} · ${actorName(event.actor, proposal.proposed_by)}`;
}

/** One proposal under review: per action the platform diff first, the agent's rationale below it (S-08). */
export function ProposalPage({ proposalId }: { proposalId: string }) {
  const review = useProposalReview(proposalId);
  const names = useCampaignNames();
  const refresh = useRefresh();
  const data = review.data;
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold break-words">
        {data === undefined ? "Suggested change" : proposalTitle(data, names)}
      </h1>
      <QueryFallback query={review} label="the suggested change" shape="detail" />
      {data === undefined ? null : (
        <>
          <p className="text-muted-foreground">
            Project {data.project_name} · suggested <UtcTime value={data.created_at} /> · pending
            changes expire <UtcTime value={data.expires_at} />
          </p>
          {data.actions.some((a) => a.status === "pending_approval") ? <ReauthSentence /> : null}
          <ul className="space-y-4" aria-label="Suggested actions">
            {data.actions.map((action) => (
              <ActionCard key={action.action_id} action={action} names={names} onDone={refresh} />
            ))}
          </ul>
          <ApproveAll proposal={data} names={names} onDone={refresh} />
          <p className="text-sm font-medium">{UNDO_NOTICE}</p>
          <section className="space-y-2" aria-labelledby="rationale">
            <h2 id="rationale" className="text-lg font-semibold">
              The agent&apos;s account
            </h2>
            <p className="text-sm text-muted-foreground">
              Written by {data.proposed_by}; not checked by MIA. Check it against the change above.
            </p>
            <p className="rounded-md border border-border bg-card p-3 text-sm whitespace-pre-wrap">
              {data.rationale}
            </p>
          </section>
          {data.evidence.length === 0 ? null : (
            <section className="space-y-2" aria-labelledby="evidence">
              <h2 id="evidence" className="text-lg font-semibold">
                Evidence the agent queried
              </h2>
              <EvidenceList evidence={data.evidence} />
            </section>
          )}
          <section className="space-y-2" aria-labelledby="trail">
            <h2 id="trail" className="text-lg font-semibold">
              Audit trail
            </h2>
            <ul className="space-y-1 text-sm" aria-label="Audit trail">
              {data.events.map((e, n) => (
                <li key={`${e.action_id}-${String(n)}`} className="break-words">
                  {trailLine(data, e)} · <UtcTime value={e.at} />
                  {e.detail === null ? "" : ` · ${engineDetail(e) ?? ""}`}
                </li>
              ))}
            </ul>
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">Technical details</summary>
              <p className="mt-1 text-muted-foreground">
                Suggested change ID <span className="font-mono break-all">{data.proposal_id}</span>
              </p>
              <ul className="mt-1 space-y-1" aria-label="Audit trail as recorded">
                {data.events.map((e, n) => (
                  <li key={`${e.action_id}-${String(n)}`} className="font-mono text-xs break-all">
                    {e.at} {e.action_id}: {e.from_status ?? "new"} → {e.to_status} · {e.actor}
                  </li>
                ))}
              </ul>
            </details>
          </section>
        </>
      )}
    </section>
  );
}
