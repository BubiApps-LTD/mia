// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ShieldCheck } from "lucide-react";
import { Fragment, type ReactNode, useState } from "react";

import type { ActionReview, ProposalReview } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  ACTIONS_QUERY_KEY,
  memoryQueryKey,
  useProposalReview,
  useWriteSettings,
} from "@/api/queries";
import {
  actionCurrency,
  actionTitle,
  campaignNamesOf,
  changeText,
  engineDetailText,
  fieldLabel,
  fieldValueText,
  liveNowSentences,
  platformLabel,
  REJECT_CODES,
  type RejectCode,
  rejectCodeLabel,
  sourceWord,
  UNDO_NOTICE,
  VALUE_LABELS,
} from "@/actions/shared";
import { CampaignNote } from "@/actions/campaign-note";
import { DemoSandboxNote } from "@/actions/demo-sandbox-note";
import { EntityChangedAlert, RejectNote } from "@/actions/proposal-page";
import { useRejectChoice } from "@/actions/reject-choice";
import { ReauthSentence, WritesOffNote } from "@/actions/writes-off";
import {
  actorName,
  adState,
  type InboxItem,
  type InboxState,
  engineDetail,
  isReadBack,
  memoryState,
  memoryTitle,
} from "@/actions/inbox";
import { ErrorText } from "@/components/form";
import { UtcTime } from "@/components/utc-time";
import { QueryFallback } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { UnifiedDiff } from "@/projects/memory/diff-view";
import { Source } from "@/projects/memory/memory-history";
import { CONVERSATION_SOURCE } from "@/projects/memory/sources";

/** A state's icon and word (P24.04): the word carries the state, the tone only repeats it. */
export function InboxStateBadge({ state }: { state: InboxState }) {
  const Icon = state.icon;
  return (
    <Badge variant={state.tone} data-testid="inbox-state" className="gap-1">
      <Icon aria-hidden="true" data-icon={state.iconName} className="size-3.5" />
      {state.word}
    </Badge>
  );
}

/** One step of the trail: what happened, who did it, when (J-15). */
type TablePull = ProposalReview["read_table_pulls"][number];

/**
 * One table of the trail: by its catalog title with the table name in brackets (P24.53, GROWTH-10), "Ad
 * delivery by campaign and country (core.ad_perf_campaign_country_daily), last synced … when suggested"; a
 * table the catalog does not title reads by its name alone, "core.x (last synced … when suggested)".
 */
function TablePullText({ pull }: { pull: TablePull }) {
  const title = pull.title ?? null;
  const name = title === null ? pull.table : `${title} (${pull.table})`;
  const open = title === null ? " (" : ", ";
  const close = title === null ? ")" : "";
  if (pull.state === "not_bound")
    return <>{`${name}${open}no source assigned to this project${close}`}</>;
  if (pull.state === "never_pulled") return <>{`${name}${open}no sync yet${close}`}</>;
  if (pull.last_pull === null) return <>{name}</>;
  return (
    <>
      {name}
      {open}last synced <UtcTime value={pull.last_pull} /> when suggested{close}
    </>
  );
}

/**
 * The trail step that names the tables the evidence read and when each was last pulled as the agent saw it
 * (P24.29, GROWTH-01): "It read core.ad_daily (last synced 2026-12-22 03:00 UTC when suggested),
 * core.installs_daily (no sync yet)". A source time only: no age and no threshold (U-01). A proposal saved
 * before MIA kept the pull times names its tables only.
 */
export function ReadTablesText({
  tables,
  pulls,
}: {
  tables: readonly string[];
  pulls: readonly TablePull[];
}) {
  if (tables.length === 0) return <>It named no table it read</>;
  const byTable = new Map(pulls.map((p) => [p.table, p]));
  return (
    <>
      It read{" "}
      {tables.map((table, i) => (
        <span key={table}>
          {i > 0 ? ", " : null}
          <TablePullText
            pull={byTable.get(table) ?? { table, title: null, last_pull: null, state: null }}
          />
        </span>
      ))}
    </>
  );
}

function TrailStep({ text, at }: { text: ReactNode; at: string | null }) {
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-sm">
      <span className="break-words">{text}</span>
      {at === null ? null : (
        <span className="text-xs text-muted-foreground">
          <UtcTime value={at} />
        </span>
      )}
    </li>
  );
}

/**
 * Rejecting asks for one of the five codes and optional text (P24.12); `other` needs text, so submitting
 * it empty keeps the sheet open with the error.
 */
export function RejectSheet({
  title,
  summary,
  submitLabel = "Reject",
  open,
  busy,
  error,
  onOpenChange,
  onReject,
}: {
  title: string;
  /** The change it decides on, first in the sheet (P24.27): the ad change line or the memory edit's title. */
  summary: string;
  submitLabel?: string;
  open: boolean;
  busy: boolean;
  error: string | null;
  onOpenChange: (open: boolean) => void;
  onReject: (code: RejectCode, text: string) => void;
}) {
  const { code, setCode, text, setText, missing, unpicked, submit } = useRejectChoice(onReject);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full sm:max-w-md">
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          <SheetDescription>
            <span className="block font-medium break-words text-foreground">{summary}</span>
            <span className="block">
              Your agent reads the reason and your note on its next call.
            </span>
          </SheetDescription>
        </SheetHeader>
        <form className="space-y-4 px-4" onSubmit={submit}>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">Why reject it?</legend>
            {REJECT_CODES.map(([value, label]) => (
              <label key={value} className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="reject-code"
                  value={value}
                  checked={code === value}
                  onChange={() => {
                    setCode(value);
                  }}
                />
                {label}
              </label>
            ))}
          </fieldset>
          <RejectNote hint="" text={text} setText={setText} />
          {unpicked && code === null ? <ErrorText>Pick a reason.</ErrorText> : null}
          {missing ? <ErrorText>Say why you reject it.</ErrorText> : null}
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <SheetFooter className="flex-row gap-2 px-0">
            <Button type="submit" variant="destructive" disabled={busy}>
              {submitLabel}
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => {
                onOpenChange(false);
              }}
            >
              Cancel
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

/** A decision control's own words: the verb, then what it does in muted text ("keeps 40.00 USD"). */
function DecisionLabel({ verb, hint }: { verb: string; hint: string | null }) {
  return (
    <>
      <span>{verb}</span>
      {hint === null ? null : <span className="font-normal opacity-80">{hint}</span>}
    </>
  );
}

/**
 * The decision bar (P24.52): one verb pair on every approval screen. The outline "Reject" opens the reject
 * sheet; the primary approves: for an ad change a link "Review and approve" to the full review, where MIA
 * checks the guardrails and the live value again (the inbox never approves, U-02); for a memory edit
 * "Approve", which asks first. `writesOff` (P24.50) disables the primary and says to turn ad account
 * changes on; Reject stays enabled.
 */
function DecisionBar({
  rejectHint,
  approveVerb,
  approveHint,
  approveTo,
  onReject,
  onApprove,
  note,
  writesOff = false,
}: {
  rejectHint: string | null;
  approveVerb: string;
  approveHint: string;
  /** The full review an ad change is approved on; without it the primary is a button. */
  approveTo?: string;
  onReject: () => void;
  onApprove?: () => void;
  note?: ReactNode;
  writesOff?: boolean;
}) {
  const wrap = "h-auto flex-wrap gap-x-1.5 break-words whitespace-normal";
  return (
    <div className="space-y-2 rounded-lg border border-border bg-card p-3">
      <h3 className="text-sm font-semibold">Your decision</h3>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={onReject} className={wrap}>
          <DecisionLabel verb="Reject" hint={rejectHint} />
        </Button>
        {approveTo !== undefined && !writesOff ? (
          <Button asChild className={wrap}>
            <Link to="/actions/$proposalId" params={{ proposalId: approveTo }}>
              <DecisionLabel verb={approveVerb} hint={approveHint} />
            </Link>
          </Button>
        ) : (
          <Button onClick={onApprove} disabled={writesOff} className={wrap}>
            <DecisionLabel verb={approveVerb} hint={approveHint} />
          </Button>
        )}
      </div>
      {writesOff ? <WritesOffNote /> : null}
      {note}
    </div>
  );
}

/** Undo of an applied change from the inbox (P24.52): it prepares the inverse as a new proposal to review. */
function UndoControl({ action }: { action: ActionReview }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function undo() {
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST("/api/actions/{action_id}/undo", {
      params: { path: { action_id: action.action_id } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The undo could not be prepared."));
      return;
    }
    void queryClient.invalidateQueries({ queryKey: ACTIONS_QUERY_KEY });
    void navigate({ to: "/actions/$proposalId", params: { proposalId: data.proposal_id } });
  }

  return (
    <div className="space-y-2 rounded-lg border border-border bg-card p-3">
      <Button variant="outline" disabled={busy} onClick={() => void undo()}>
        Undo this change
      </Button>
      <p className="text-xs text-muted-foreground">{UNDO_NOTICE}</p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

type Event = ProposalReview["events"][number];
type ReadBack = NonNullable<Event["read_back"]>;

/** Statuses the engine sets only after reading the entity back (`approval.py` `_verdict`). */
const READ_BACK_STATUSES = new Set([
  "applied",
  "partially_applied",
  "reconciled_applied",
  "reconciled_failed",
  "reconciled_partially_applied",
]);

/** The newest read-back MIA kept for the action (P24.28), or null. */
function keptReadBack(events: readonly Event[]): ReadBack | null {
  for (const event of [...events].reverse()) {
    if (event.read_back !== undefined && event.read_back !== null) return event.read_back;
  }
  return null;
}

const OUTCOME_WORDS: Record<string, string> = {
  applied: "Applied",
  not_applied: "Not applied",
  not_confirmed: "Not confirmed",
  unchanged: "Unchanged",
};

/** One field's outcome in words: the engine's own verdict (`field_outcomes`, P24.49); nothing derived. */
function outcomeText(field: ReadBack["fields"][number]): string {
  const outcome = field.outcome;
  if (outcome !== undefined && outcome !== null) return OUTCOME_WORDS[outcome] ?? outcome;
  return field.held ? "Holds" : "Not applied";
}

/**
 * At proposal, proposed and (once sent) the value MIA read back with each field's outcome, side by side per
 * field (P24.28). The columns are the changed fields plus every dependency the read-back checked (a moved
 * budget resource gets its own column). The read-back row shows the platform's live values as kept on the
 * event, never the proposed ones.
 */
function ValuesTable({ action, events }: { action: ActionReview; events: readonly Event[] }) {
  const currency = actionCurrency(action);
  const kept = keptReadBack(events);
  const changed = new Set(action.diff.map((d) => d.field));
  const fields = [
    ...action.diff.map((d) => d.field),
    ...(kept?.fields.map((f) => f.field).filter((f) => !changed.has(f)) ?? []),
  ];
  const suggested = (field: string): unknown => {
    const row = action.diff.find((d) => d.field === field);
    return row !== undefined ? row.after : kept?.fields.find((f) => f.field === field)?.expected;
  };
  const before = (field: string): unknown => {
    const row = action.diff.find((d) => d.field === field);
    return row !== undefined ? row.before : action.before[field];
  };
  const stale = kept?.check === "staleness";
  // P24.88: MIA changed the entity after the live read, so the Before value carries its read time
  const changedSince = action.status === "pending_approval" && action.entity_changed_since != null;
  const readStatus =
    READ_BACK_STATUSES.has(action.status) ||
    (action.status === "failed" &&
      events.some((e) => e.to_status === "failed" && isReadBack(e.detail)));
  const cell = (field: string, value: unknown) => (
    <TableCell key={field} className="font-mono break-words whitespace-normal">
      {fieldValueText(field, value, currency)}
    </TableCell>
  );
  return (
    <>
      <Table aria-label="Values">
        <TableHeader>
          <TableRow>
            <TableHead>
              <span className="sr-only">Value</span>
            </TableHead>
            {fields.map((field) => (
              <TableHead key={field}>{fieldLabel(field)}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableHead scope="row">
              {VALUE_LABELS.before}
              {changedSince ? (
                <>
                  {" "}
                  (read <UtcTime value={action.live_read_at} />)
                </>
              ) : null}
            </TableHead>
            {fields.map((field) => cell(field, before(field)))}
          </TableRow>
          <TableRow>
            <TableHead scope="row">{VALUE_LABELS.after}</TableHead>
            {fields.map((field) => cell(field, suggested(field)))}
          </TableRow>
          {kept === null ? null : (
            <>
              <TableRow>
                <TableHead scope="row">
                  {stale ? "Live now" : "Read back"} <UtcTime value={kept.read_at} />
                </TableHead>
                {fields.map((field) => {
                  const read = kept.fields.find((f) => f.field === field);
                  // a staleness read keeps only the fields that changed: the others were not read again
                  return read === undefined ? (
                    <TableCell key={field}>Not read</TableCell>
                  ) : (
                    cell(field, read.live)
                  );
                })}
              </TableRow>
              {stale ? null : (
                <TableRow>
                  <TableHead scope="row">Outcome</TableHead>
                  {fields.map((field) => {
                    const read = kept.fields.find((f) => f.field === field);
                    return (
                      <TableCell key={field}>
                        {read === undefined ? "Not read" : outcomeText(read)}
                      </TableCell>
                    );
                  })}
                </TableRow>
              )}
            </>
          )}
        </TableBody>
      </Table>
      {kept === null && readStatus ? (
        <p className="text-sm text-muted-foreground">
          MIA did not keep the value it read back for this change.
        </p>
      ) : null}
    </>
  );
}

/** The engine's note as it wrote it, folded away (P24.49): the panel's sentence comes first. */
function TechnicalDetails({ note }: { note: string | null }) {
  if (note === null) return null;
  return (
    <details className="text-xs text-muted-foreground">
      <summary className="cursor-pointer">Technical details</summary>
      <p className="mt-1 font-mono break-words">{note}</p>
    </details>
  );
}

/** "What is live on Google Ads now (read …):" and one sentence per field (P24.49). */
function LiveNow({ lines }: { lines: string[] }) {
  const [head, ...rest] = lines;
  return (
    <div className="space-y-1 text-sm" data-testid="live-now">
      <p>{head}</p>
      <ul className="list-disc space-y-0.5 pl-5">
        {rest.map((line) => (
          <li key={line} className="break-words">
            {line}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** What a state means and what to do next, in one or two sentences. */
function StateExplanation({
  action,
  detail,
  kept,
  masterOn,
}: {
  action: ActionReview;
  detail: string | null;
  kept: ReadBack | null;
  masterOn: boolean | undefined;
}) {
  // P24.54: a demo connection's change is applied and read back on the demo sandbox
  const platform = sourceWord(action);
  // the engine's note as a sentence (P24.25); a note it does not know is quoted as MIA recorded it
  const said =
    detail === null ? null : (
      <span className="break-words">{engineDetailText(detail, platform)}</span>
    );
  // P24.49: what the platform shows now, per field, from the read-back the engine kept
  const live = kept === null ? null : <LiveNow lines={liveNowSentences(action, kept, platform)} />;
  switch (action.status) {
    case "pending_approval":
      return masterOn === false ? (
        <Alert variant="info" role="status">
          <ShieldCheck aria-hidden="true" />
          <AlertTitle>Nothing can be sent now</AlertTitle>
          <AlertDescription>
            <p>
              Ad account changes are off, so MIA sends nothing. Turn them on in{" "}
              <Link to="/actions/guardrails" className="underline">
                Guardrails
              </Link>{" "}
              (Approvals &gt; Guardrails) to approve this change.
            </p>
          </AlertDescription>
        </Alert>
      ) : null;
    case "stale":
      return (
        <div className="space-y-2">
          <p className="text-sm">
            The live value changed since the change was suggested. MIA will not apply a change made
            against an old value, so it changed nothing on {platform}. Leave the live value as it
            is, or ask your agent to suggest it again from it. {said}
          </p>
          {live}
        </div>
      );
    case "expired":
      return (
        <p className="text-sm">
          Nobody decided before it expired. Nothing was sent; your agent can suggest it again.
        </p>
      );
    case "applied":
    case "reconciled_applied":
      return (
        <p className="text-sm">
          MIA read it back from {platform} and it matches the suggested value.
        </p>
      );
    case "failed":
    case "reconciled_failed":
      if (action.outcome_kind === "guardrail") {
        return (
          <p className="text-sm">
            MIA changed nothing on {platform}. {said} Ask your agent for a smaller change, or change
            the limit in Guardrails.
          </p>
        );
      }
      return isReadBack(detail) ? (
        <div className="space-y-2">
          <p className="text-sm">
            MIA sent the change, but the value it read back differs. {kept === null ? said : null}{" "}
            Check the campaign in {platform}; MIA does not retry on its own.
          </p>
          {live}
        </div>
      ) : (
        <p className="text-sm">
          Nothing was changed on {platform}. {said ?? "MIA recorded no reason."} Next: check the
          connection, then ask your agent to suggest it again.
        </p>
      );
    case "partially_applied":
    case "reconciled_partially_applied":
      if (action.outcome_kind === "not_confirmed") {
        return (
          <div className="space-y-2">
            <p className="text-sm">
              MIA sent the change, but it can&apos;t confirm it on this campaign. Check it in{" "}
              {platform}; MIA does not retry on its own.
            </p>
            {live}
          </div>
        );
      }
      return (
        <div className="space-y-2">
          <p className="text-sm">
            Part of the change holds. {kept === null ? (said ?? "See the full review.") : null}{" "}
            Check the rest in {platform}.
          </p>
          {live}
        </div>
      );
    case "unknown":
      return (
        <p className="text-sm">
          MIA sent this change and lost {platform}&apos;s answer. It is reading the live value to
          learn the outcome and never sends it again; this check runs even while ad account changes
          are off. Nothing new is sent to this entity until then. {said}
        </p>
      );
    case "rejected":
      return (
        <p className="text-sm">
          Rejected:{" "}
          {action.reject_reason_code == null
            ? "no reason code"
            : rejectCodeLabel(action.reject_reason_code)}
          .{" "}
          {action.reject_reason == null ? null : (
            <span className="break-words whitespace-pre-wrap">
              Your note: {action.reject_reason}
            </span>
          )}
        </p>
      );
    case "approved":
      return <p className="text-sm">Approved; it was not sent yet. Retry it on the full review.</p>;
    case "dispatching":
      return <p className="text-sm">MIA is sending it to {platform} now.</p>;
    case "cancelled":
      return <p className="text-sm">Your agent withdrew it. Nothing was sent.</p>;
    case "manual_required":
      return (
        <p className="text-sm">
          MIA can&apos;t send this change. Apply it in {platform}, then verify it on the full
          review.
        </p>
      );
    default:
      return null;
  }
}

function AdTrail({ review, action }: { review: ProposalReview; action: ActionReview }) {
  const events = review.events.filter((e) => e.action_id === action.action_id);
  const later = events.filter((e) => e.from_status !== null);
  return (
    <section className="space-y-1">
      <h3 className="text-sm font-semibold">Trail</h3>
      <ol aria-label="Trail" className="space-y-1">
        <TrailStep
          text={`Suggested by ${review.proposed_by} for ${review.project_name}`}
          at={review.created_at}
        />
        <TrailStep
          text={<ReadTablesText tables={review.read_tables} pulls={review.read_table_pulls} />}
          at={null}
        />
        {later.map((event, n) => (
          <TrailStep
            key={`${event.at}-${event.to_status}`}
            text={`${adState(event.to_status, n === later.length - 1 ? action.outcome_kind : null).word} · ${actorName(event.actor, review.proposed_by)}`}
            at={event.at}
          />
        ))}
      </ol>
    </section>
  );
}

/** The diff's values on one side, each with its currency or status word: "40.00 USD". */
function joined(action: ActionReview, side: "before" | "after"): string {
  const currency = actionCurrency(action);
  return action.diff.map((d) => fieldValueText(d.field, d[side], currency)).join(", ");
}

function AdDetail({ item }: { item: Extract<InboxItem, { kind: "ad" }> }) {
  const review = useProposalReview(item.proposal.proposal_id);
  const settings = useWriteSettings();
  const names = campaignNamesOf(settings.data);
  const client = useApi();
  const queryClient = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const action = review.data?.actions.find((a) => a.action_id === item.action.action_id);
  if (review.data === undefined || action === undefined) {
    return <QueryFallback query={review} label="change" />;
  }
  const data = review.data;
  const events = data.events.filter((e) => e.action_id === action.action_id);
  const setBy = [...events].reverse().find((e) => e.to_status === action.status);
  const detail = setBy === undefined ? null : engineDetail(setBy);
  const state = adState(action.status, action.outcome_kind);
  // the read-back the newest event kept (a staleness read included); none for an older event shape
  const kept = setBy?.read_back ?? null;
  const current = joined(action, "before");
  const proposed = joined(action, "after");

  async function reject(code: RejectCode, text: string) {
    setBusy(true);
    setError(null);
    const { error: failure, response } = await client.POST("/api/actions/{action_id}/reject", {
      params: { path: { action_id: action?.action_id ?? "" } },
      body: { reason_code: code, reason: text === "" ? null : text },
    });
    setBusy(false);
    if (!response.ok) {
      setError(errorMessage(failure, "The change could not be rejected."));
      return;
    }
    setRejecting(false);
    void queryClient.invalidateQueries({ queryKey: ACTIONS_QUERY_KEY });
  }

  return (
    <div className="space-y-4">
      <header className="space-y-1">
        <InboxStateBadge state={state} />
        <h2 className="text-lg font-semibold break-words">{actionTitle(action, names)}</h2>
        <CampaignNote
          campaignId={action.campaign_id}
          connectionId={action.connection_id}
          names={names}
        />
        <p className="text-sm break-words text-muted-foreground">
          {platformLabel(action.source)}
          {action.connection_name === null ? null : ` · ${action.connection_name}`} · project{" "}
          {data.project_name}
        </p>
        {action.demo_sandbox ? <DemoSandboxNote source={action.source} /> : null}
      </header>
      <EntityChangedAlert action={action} />
      <ValuesTable action={action} events={events} />
      <StateExplanation
        action={action}
        detail={detail}
        kept={kept}
        masterOn={settings.data?.master_switch}
      />
      <TechnicalDetails note={setBy?.actor === "system" ? detail : null} />
      {action.status === "pending_approval" ? (
        <>
          <DecisionBar
            // P24.88: once MIA changed the entity, the Before value may be gone: Reject keeps nothing named
            rejectHint={action.entity_changed_since == null ? `keeps ${current}` : null}
            approveVerb="Review and approve"
            approveHint={`sets ${proposed}`}
            approveTo={data.proposal_id}
            writesOff={settings.data?.master_switch === false}
            onReject={() => {
              setRejecting(true);
            }}
            note={
              <>
                <ReauthSentence className="text-xs" />
                <p className="text-xs text-muted-foreground">
                  MIA checks the guardrails and the live value again on the full review
                  {action.demo_sandbox
                    ? ", then applies this one change in MIA's demo sandbox"
                    : ""}
                  .
                </p>
                {action.demo_sandbox ? <DemoSandboxNote source={action.source} /> : null}
              </>
            }
          />
          <RejectSheet
            title="Reject this change"
            summary={changeText(action, names)}
            submitLabel="Reject this change"
            open={rejecting}
            busy={busy}
            error={error}
            onOpenChange={setRejecting}
            onReject={(code, text) => void reject(code, text)}
          />
        </>
      ) : null}
      {action.undo_available ? <UndoControl action={action} /> : null}
      <section className="space-y-1">
        <h3 className="text-sm font-semibold">The agent&apos;s account</h3>
        <p className="text-xs text-muted-foreground">
          Written by {data.proposed_by}; not checked by MIA. Check it against the change above.
        </p>
        <p className="text-sm break-words whitespace-pre-wrap">{data.rationale}</p>
      </section>
      <AdTrail review={data} action={action} />
      <Link
        to="/actions/$proposalId"
        params={{ proposalId: data.proposal_id }}
        className="text-sm font-medium underline"
      >
        Open full review
      </Link>
    </div>
  );
}

/**
 * What a held memory edit cites, in words (P24.69): the default source alone says MIA keeps no copy of
 * the conversation; otherwise the sources are listed, `sql:` and `repo:` ones as links.
 */
function CitedSources({ projectId, sources }: { projectId: string; sources: string[] }) {
  if (sources.length === 0) return <>It cites no source</>;
  if (sources.length === 1 && sources[0] === CONVERSATION_SOURCE)
    return <>It cites the conversation with the agent; MIA keeps no copy of it</>;
  return (
    <>
      It cites{" "}
      {sources.map((source, i) => (
        <Fragment key={source}>
          {i === 0 ? null : ", "}
          <Source projectId={projectId} source={source} />
        </Fragment>
      ))}
    </>
  );
}

function MemoryDetail({ item }: { item: Extract<InboxItem, { kind: "memory" }> }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const held = item.held;
  const path = { params: { path: { project_id: item.projectId, proposal_id: held.proposal_id } } };
  const title = memoryTitle(held);

  function done() {
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(item.projectId) });
  }

  async function approve() {
    setBusy(true);
    setError(null);
    const { error: failure, response } = await client.POST(
      "/api/projects/{project_id}/memory/proposals/{proposal_id}/approve",
      { ...path, body: {} },
    );
    setBusy(false);
    setConfirming(false);
    if (!response.ok) {
      setError(errorMessage(failure, "The edit could not be approved."));
      return;
    }
    done();
  }

  async function reject(code: RejectCode, text: string) {
    setBusy(true);
    setError(null);
    // P24 review r1: the code travels apart from the note, so the note keeps all 500 characters
    const { error: failure, response } = await client.POST(
      "/api/projects/{project_id}/memory/proposals/{proposal_id}/reject",
      { ...path, body: text === "" ? { code } : { code, reason: text } },
    );
    setBusy(false);
    if (!response.ok) {
      setError(errorMessage(failure, "The edit could not be rejected."));
      return;
    }
    setRejecting(false);
    done();
  }

  return (
    <div className="space-y-4">
      <header className="space-y-1">
        <InboxStateBadge state={memoryState(held.proposal_status)} />
        <h2 className="text-lg font-semibold break-words">{title}</h2>
        <p className="text-sm break-words text-muted-foreground">
          Project memory · project {item.projectName}
        </p>
      </header>
      {held.conflict ? (
        <Alert variant="warning" role="status">
          <AlertTitle>The note changed since the agent wrote this</AlertTitle>
          <AlertDescription>
            Approving it is refused. Reject it, or edit the note in Memory yourself.
          </AlertDescription>
        </Alert>
      ) : null}
      <section className="space-y-1">
        <h3 className="text-sm font-semibold">Change</h3>
        <UnifiedDiff diff={held.diff} label="Change" />
      </section>
      {held.reason === null ? null : (
        <section className="space-y-1">
          <h3 className="text-sm font-semibold">The agent&apos;s account</h3>
          <p className="text-xs text-muted-foreground">
            Written by {held.client_name ?? "the agent"}; not checked by MIA. Check it against the
            change above.
          </p>
          <p className="text-sm break-words whitespace-pre-wrap">{held.reason}</p>
        </section>
      )}
      {error === null || rejecting ? null : <ErrorText>{error}</ErrorText>}
      {held.proposal_status === "pending" ? (
        <>
          <DecisionBar
            rejectHint="keeps the note as it is"
            approveVerb="Approve"
            approveHint="writes the agent's edit as a new revision"
            onReject={() => {
              setRejecting(true);
            }}
            onApprove={() => {
              setConfirming(true);
            }}
          />
          <AlertDialog open={confirming} onOpenChange={setConfirming}>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Approve the agent&apos;s edit?</AlertDialogTitle>
                <AlertDialogDescription>
                  MIA writes it as a new revision of the note; the note&apos;s history keeps the
                  version before it.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction
                  disabled={busy}
                  onClick={(e) => {
                    e.preventDefault();
                    void approve();
                  }}
                >
                  Approve
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
          <RejectSheet
            title="Reject this edit"
            summary={title}
            open={rejecting}
            busy={busy}
            error={error}
            onOpenChange={setRejecting}
            onReject={(code, text) => void reject(code, text)}
          />
        </>
      ) : null}
      <section className="space-y-1">
        <h3 className="text-sm font-semibold">Trail</h3>
        <ol aria-label="Trail" className="space-y-1">
          <TrailStep
            text={`Suggested by ${held.client_name ?? "Agent"} for ${item.projectName}`}
            at={held.created_at}
          />
          <TrailStep
            text={<CitedSources projectId={item.projectId} sources={held.sources} />}
            at={null}
          />
          {held.proposal_status === "pending" ? null : (
            <TrailStep
              text={`${memoryState(held.proposal_status).word} · Admin`}
              at={held.decided_at}
            />
          )}
        </ol>
      </section>
      <Link
        to="/projects/$projectId/memory"
        params={{ projectId: item.projectId }}
        search={{ review: true }}
        className="text-sm font-medium underline"
      >
        Open in Memory
      </Link>
    </div>
  );
}

/** The detail pane of the inbox: the selected item with its state, values, decision bar and trail. */
export function InboxDetail({ item }: { item: InboxItem | undefined }) {
  return (
    <section
      aria-label="Selected item"
      className="min-w-0 space-y-4 rounded-lg border border-border bg-background p-4"
    >
      {item === undefined ? (
        <p className="text-sm text-muted-foreground">Pick an item to see it here.</p>
      ) : item.kind === "ad" ? (
        <AdDetail key={item.key} item={item} />
      ) : (
        <MemoryDetail key={item.key} item={item} />
      )}
    </section>
  );
}
