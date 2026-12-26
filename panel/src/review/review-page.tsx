// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { CircleAlertIcon, CircleCheckIcon, CircleXIcon } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { useAuthStatus } from "@/api/queries";
import { ReadTablesText, RejectSheet } from "@/actions/inbox-detail";
import { actorName, adState } from "@/actions/inbox";
import { Guardrails } from "@/actions/proposal-page";
import {
  actionCurrency,
  actionTitle,
  afterText,
  beforeCaption,
  changeText,
  engineDetailText,
  entityLabel,
  fieldLabel,
  fieldValueText,
  liveNowSentences,
  platformLabel,
  readBackMatchText,
  type RejectCode,
  rejectCodeLabel,
  sourceWord,
  statusLabel,
  UNDO_NOTICE,
  useCampaignNames,
  useWritesOff,
  VALUE_LABELS,
} from "@/actions/shared";
import { CampaignNote } from "@/actions/campaign-note";
import { DemoSandboxNote } from "@/actions/demo-sandbox-note";
import { EvidenceList } from "@/actions/evidence";
import { ReauthSentence, WritesOffNote } from "@/actions/writes-off";
import { ErrorText } from "@/components/form";
import {
  type GoneKind,
  goneKind,
  LinkGoneError,
  linkFailure,
  markLinkUsed,
  reauthBody,
  reauthMissing,
  useSessionEnded,
  useSessionEndedQuery,
} from "@/components/human-link";
import {
  HumanNotSetUp,
  HumanPage,
  HumanSignIn,
  LinkGone,
  ReauthFields,
  Requester,
} from "@/components/human-page";
import { UtcTime } from "@/components/utc-time";
import { utcInText } from "@/lib/time";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";

type ReviewForm = components["schemas"]["ReviewForm"];
type ReviewOutcome = components["schemas"]["ReviewOutcome"];
/** The reason the human gave on this page, kept for the outcome screen (P24.27). */
type RejectReason = { code: RejectCode; text: string };

/** The titles of the outcomes that need no engine word; a non-applied one reads its state (P24.49). */
const OUTCOME_TITLES: Record<Exclude<ReviewOutcome["outcome"], "failed">, string> = {
  approved_and_applied: "Approved and applied",
  rejected: "Rejected",
};

/** A refusal MIA wrote before sending anything ("…; nothing was sent"), or a stale value. */
function changedNothing(outcome: ReviewOutcome): boolean {
  return (
    outcome.status === "stale" ||
    outcome.status === "approved" ||
    /;\s*nothing was sent\s*$/.test(outcome.detail ?? "") ||
    outcome.detail?.startsWith("the platform refused it: ") === true
  );
}

/**
 * The single-use page where the human decides on one ad change an agent proposed (P17.27, ADR-0044). The
 * link alone shows and approves nothing: without a session the panel sign-in comes first, and every approval
 * needs the password or an authenticator code again, whatever the change's risk. There is no approve-all.
 * P24.07: it works on a phone (mockup 09, the change stacked), with the lockup, the way back, who asked,
 * the trail (J-15), one re-authentication input (J-14), the reject dialog's codes and every outcome.
 */
export function ReviewPage({ linkId }: { linkId: string }) {
  const auth = useAuthStatus();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) {
    return (
      <HumanNotSetUp
        headingId="review-not-set-up"
        text="Set the admin password first, then ask your agent for a new link."
      />
    );
  }
  if (!auth.data.authenticated) {
    return (
      <HumanSignIn
        headingId="review-sign-in"
        title="Sign in to review the change"
        totp={auth.data.totp_enabled}
      />
    );
  }
  return <ReviewRequest linkId={linkId} totp={auth.data.totp_enabled} />;
}

function ReviewRequest({ linkId, totp }: { linkId: string; totp: boolean }) {
  const client = useApi();
  const form = useQuery({
    queryKey: ["review", linkId],
    retry: false,
    queryFn: async (): Promise<ReviewForm> => {
      const { data, error, response } = await client.GET("/api/review/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) {
        throw linkFailure(response.status, errorMessage(error, "The change could not be loaded."));
      }
      return data;
    },
  });
  const [outcome, setOutcome] = useState<ReviewOutcome | null>(null);
  const [reason, setReason] = useState<RejectReason | null>(null);
  const [gone, setGone] = useState<ReviewGoneState | null>(null);
  useSessionEndedQuery(form.error);

  if (gone !== null) return <ReviewGone {...gone} />;
  if (outcome !== null) return <Decided outcome={outcome} detail={form.data} reason={reason} />;
  if (form.error instanceof LinkGoneError) {
    return <ReviewGone kind={goneKind(linkId, null)} />;
  }
  if (form.data === undefined) return <QueryFallback query={form} label="the change" />;
  return (
    <ReviewDecision
      linkId={linkId}
      totp={totp}
      detail={form.data}
      onDecided={(decided, given) => {
        markLinkUsed(linkId);
        setReason(given ?? null);
        setOutcome(decided);
      }}
      onGone={setGone}
    />
  );
}

/** What a dead review link did not do, per kind (P24.52): nothing was sent, or where its outcome is. */
const REVIEW_GONE_OUTCOMES: Record<GoneKind, string> = {
  expired: "Nothing was sent to your ad account.",
  used: "You already decided on it in this tab; the outcome is in Approvals.",
  gone: "If it expired, nothing was sent to your ad account. If it was used, its outcome is in Approvals.",
};

/**
 * A dead review link (P24.75): its kind, and the state word of the change when it was decided elsewhere (a
 * second tab, or Approvals), so a used link never reads "Nothing was sent". `outcome` overrides the line for
 * a change that ended without a decision (P24.93: the agent cancelled it), which never reads "decided".
 */
type ReviewGoneState = { kind: GoneKind; decided?: string; outcome?: string };

/** The outcome line of a change the agent cancelled before anyone decided (P24.93). */
const CANCELLED_OUTCOME = "Your agent cancelled this change. Nothing was sent to your ad account.";

/** The outcome line of a link used elsewhere: the change's state now, and where what was sent is. */
function decidedElsewhere(word: string): string {
  return `It was already decided in another tab or in Approvals and now reads ${word}. What was sent to your ad account is in Approvals.`;
}

function ReviewGone({ kind, decided, outcome }: ReviewGoneState) {
  return (
    <LinkGone
      kind={kind}
      headingId="review-gone"
      outcome={
        outcome ?? (decided === undefined ? REVIEW_GONE_OUTCOMES[kind] : decidedElsewhere(decided))
      }
      next={
        <Link to="/actions" className="font-medium underline underline-offset-4">
          Open Approvals
        </Link>
      }
    />
  );
}

/** The change as a stacked list (mockup 09): field, Before, After (P24.52); never wider than a phone. */
function StackedDiff({ action }: { action: ReviewForm["action"] }) {
  const currency = actionCurrency(action);
  return (
    <div className="space-y-1">
      <p className="text-xs text-muted-foreground">
        {beforeCaption(action.source)} <UtcTime value={action.live_read_at} />
      </p>
      <ul
        aria-label="The change"
        className="divide-y divide-border rounded-md border border-border"
      >
        {action.diff.map((row) => (
          <li key={row.field} className="space-y-1 p-3 text-sm">
            <p className="text-xs font-medium break-words">{fieldLabel(row.field)}</p>
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5">
              <dt className="text-muted-foreground">{VALUE_LABELS.before}</dt>
              <dd className="break-words">{fieldValueText(row.field, row.before, currency)}</dd>
              <dt className="text-muted-foreground">{VALUE_LABELS.after}</dt>
              <dd className="font-medium break-words">
                {fieldValueText(row.field, row.after, currency)}
              </dd>
            </dl>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Who asked, when, which tables were read, and what happened since (J-15). */
function Trail({ detail }: { detail: ReviewForm }) {
  const later = detail.events.filter((e) => e.from_status !== null);
  return (
    <section className="space-y-1" aria-labelledby="review-trail">
      <h2 id="review-trail" className="text-lg font-semibold">
        Trail
      </h2>
      <ol aria-label="Trail" className="space-y-1">
        <li className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
          <span className="break-words">
            Suggested by {detail.proposed_by} for {detail.project_name}
          </span>
          <span className="text-xs text-muted-foreground">
            <UtcTime value={detail.created_at} />
          </span>
        </li>
        <li className="text-sm break-words">
          <ReadTablesText tables={detail.read_tables} pulls={detail.read_table_pulls} />
        </li>
        {later.map((event) => (
          <li
            key={`${event.at}-${event.to_status}`}
            className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm"
          >
            <span className="break-words">
              {adState(event.to_status).word} · {actorName(event.actor, detail.proposed_by)}
            </span>
            <span className="text-xs text-muted-foreground">
              <UtcTime value={event.at} />
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function ReviewDecision({
  linkId,
  totp,
  detail,
  onDecided,
  onGone,
}: {
  linkId: string;
  totp: boolean;
  detail: ReviewForm;
  onDecided: (outcome: ReviewOutcome, reason?: RejectReason) => void;
  onGone: (gone: ReviewGoneState) => void;
}) {
  const client = useApi();
  const ended = useSessionEnded();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [rejectError, setRejectError] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const action = detail.action;
  const names = useCampaignNames();
  const writesOff = useWritesOff();
  const target = entityLabel(action.entity, action.campaign_id, action.connection_id, names);

  /**
   * Which dead link a 404 of the decision is (P24.75). The server's one 404 never says whether the link was
   * used or expired, and the clock alone cannot tell: another tab may have used the link before it expired.
   * So the page reads the change itself: decided means used elsewhere (never "Nothing was sent"); still
   * waiting and past the expiry, or expired on the server, means expired; cancelled by the agent says so
   * and that nothing was sent (P24.93: neither of the two was decided in another tab); unreadable means
   * the undistinguished "gone".
   */
  async function goneState(): Promise<ReviewGoneState> {
    const { data } = await client.GET("/api/actions/proposals/{proposal_id}", {
      params: { path: { proposal_id: detail.proposal_id } },
    });
    const now = data?.actions.find((a) => a.action_id === action.action_id);
    if (now === undefined) return { kind: "gone" };
    if (now.status === "expired") return { kind: "expired" };
    if (now.status === "cancelled") return { kind: "gone", outcome: CANCELLED_OUTCOME };
    if (now.status !== "pending_approval") {
      return { kind: "used", decided: adState(now.status, now.outcome_kind).word };
    }
    return { kind: Date.parse(detail.expires_at) <= Date.now() ? "expired" : "gone" };
  }

  /** A 401 or 404 of the decision: sign in again, or the link was used or expired in between. */
  async function lost(status: number): Promise<boolean> {
    if (status === 401) {
      ended();
      return true;
    }
    if (status === 404) {
      onGone(await goneState().catch((): ReviewGoneState => ({ kind: "gone" })));
      return true;
    }
    return false;
  }

  async function approve(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const missing = reauthMissing(password, code, totp);
    if (missing !== null) {
      setError(missing);
      return;
    }
    const typed = reauthBody(password, code, totp);
    setBusy(true);
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/review/{link_id}", {
      params: { path: { link_id: linkId } },
      body: {
        decision: "approve",
        password: typed.password,
        totp_code: typed.totp_code ?? null,
      },
    });
    setBusy(false);
    setPassword("");
    setCode("");
    if (data === undefined) {
      if (await lost(response.status)) return;
      setError(errorMessage(failure, "The decision could not be recorded."));
      return;
    }
    onDecided(data);
  }

  async function reject(code: RejectCode, text: string) {
    setRejectError(null);
    setBusy(true);
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/review/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { decision: "reject", reason_code: code, reason: text === "" ? null : text },
    });
    setBusy(false);
    if (data === undefined) {
      if (await lost(response.status)) return;
      setRejectError(errorMessage(failure, "The rejection could not be recorded."));
      return;
    }
    setRejecting(false);
    onDecided(data, { code, text });
  }

  return (
    <HumanPage labelledBy="review-heading" wide>
      <h1 id="review-heading" className="text-xl font-semibold">
        Review a suggested change
      </h1>
      <Requester name={detail.requester} project={detail.project_name} />
      <p>
        Your agent asks you to decide on one change to {action.demo_sandbox ? "the demo" : "your"}{" "}
        {platformLabel(action.source)} account in project {detail.project_name}. Nothing changes
        until you approve it here; this link works once.
      </p>
      <p className="text-sm break-words text-muted-foreground">
        {actionTitle(action, names)} · {statusLabel(action.status)} · link expires{" "}
        <UtcTime value={detail.expires_at} />
      </p>
      <p className="text-sm break-words" aria-label="Account and campaign">
        {platformLabel(action.source)} account{" "}
        <span className="font-medium">{action.connection_name ?? action.connection_id}</span> ·{" "}
        <span className="font-medium">{target}</span>
        <CampaignNote
          campaignId={action.campaign_id}
          connectionId={action.connection_id}
          names={names}
        />
        {action.demo_sandbox ? <DemoSandboxNote source={action.source} /> : null}
      </p>
      <StackedDiff action={action} />
      <Guardrails action={action} />
      {action.warnings.length === 0 ? null : (
        <ul className="list-disc pl-5 text-sm" aria-label="Platform warnings">
          {action.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      {action.platform_notes.length === 0 ? null : (
        <ul className="list-disc pl-5 text-sm" aria-label="Platform notes">
          {action.platform_notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      <p className="text-sm font-medium">{UNDO_NOTICE}</p>
      <section className="space-y-2" aria-labelledby="review-rationale">
        <h2 id="review-rationale" className="text-lg font-semibold">
          The agent&apos;s account
        </h2>
        <p className="text-sm text-muted-foreground">
          Written by {detail.proposed_by}; not checked by MIA. Check it against the change above.
        </p>
        <p className="rounded-md border border-border bg-card p-3 text-sm break-words whitespace-pre-wrap">
          {detail.rationale}
        </p>
      </section>
      {detail.evidence.length === 0 ? null : (
        <section className="space-y-2" aria-labelledby="review-evidence">
          <h2 id="review-evidence" className="text-lg font-semibold">
            Evidence the agent queried
          </h2>
          <EvidenceList evidence={detail.evidence} />
        </section>
      )}
      <Trail detail={detail} />
      <form
        className="space-y-3 rounded-md border border-border p-3 sm:p-4"
        onSubmit={(event) => void approve(event)}
        noValidate
        aria-label="Decide"
      >
        <ReauthSentence />
        <ReauthFields
          totp={totp}
          password={password}
          code={code}
          onPassword={setPassword}
          onCode={setCode}
        />
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        {writesOff ? <WritesOffNote /> : null}
        <div className="flex flex-wrap gap-2">
          <Button
            type="submit"
            disabled={busy || writesOff}
            className="h-auto flex-wrap gap-x-1.5 break-words whitespace-normal"
          >
            <span>Approve</span>
            <span className="font-normal opacity-80">sets {afterText(action)}</span>
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => {
              setRejecting(true);
            }}
          >
            Reject
          </Button>
        </div>
      </form>
      <RejectSheet
        title="Reject this change"
        summary={changeText(action, names)}
        submitLabel="Reject this change"
        open={rejecting}
        busy={busy}
        error={rejectError}
        onOpenChange={setRejecting}
        onReject={(code, text) => {
          void reject(code, text);
        }}
      />
    </HumanPage>
  );
}

/**
 * The outcome screen (P24.27): it restates the change it decided on, the account and the project, then
 * what happened in words: the read-back matched, the reason given, or the engine's sentence on a failure.
 */
function Decided({
  outcome,
  detail,
  reason,
}: {
  outcome: ReviewOutcome;
  detail: ReviewForm | undefined;
  reason: RejectReason | null;
}) {
  const names = useCampaignNames();
  const failed = outcome.outcome === "failed";
  const platform = platformLabel(detail?.action.source ?? "");
  // P24.54: a demo connection's change was applied and read back on the demo sandbox
  const word = detail === undefined ? platform : sourceWord(detail.action);
  const Icon =
    outcome.outcome === "approved_and_applied"
      ? CircleCheckIcon
      : failed
        ? CircleAlertIcon
        : CircleXIcon;
  return (
    <HumanPage labelledBy="decided-heading">
      <div role="status" className="space-y-2">
        <h1 id="decided-heading" className="flex items-start gap-2 text-xl font-semibold">
          <Icon
            aria-hidden="true"
            className={`mt-1 size-5 shrink-0 ${failed ? "text-destructive" : outcome.outcome === "rejected" ? "" : "text-success"}`}
          />
          {outcome.outcome === "failed"
            ? adState(outcome.status, outcome.outcome_kind).word
            : OUTCOME_TITLES[outcome.outcome]}
        </h1>
        {detail === undefined ? null : (
          <div aria-label="The decided change" className="space-y-0.5">
            <p className="font-medium break-words">{changeText(detail.action, names)}</p>
            <p className="text-sm break-words text-muted-foreground">
              {platform} account {detail.action.connection_name ?? detail.action.connection_id} ·
              project {detail.project_name}
            </p>
            {detail.action.demo_sandbox ? <DemoSandboxNote source={detail.action.source} /> : null}
          </div>
        )}
        {outcome.outcome === "approved_and_applied" ? (
          <p className="break-words">{readBackMatchText(outcome.detail, word)}</p>
        ) : null}
        {outcome.outcome === "rejected" ? (
          <p className="break-words">
            {reason === null
              ? "Nothing was sent."
              : `Your reason: ${rejectCodeLabel(reason.code)}${reason.text === "" ? "" : ` (${reason.text})`}. Nothing was sent.`}
          </p>
        ) : null}
        {failed ? (
          <>
            {outcome.read_back !== null &&
            outcome.read_back !== undefined &&
            detail !== undefined ? (
              <div className="space-y-1">
                {liveNowSentences(detail.action, outcome.read_back, word).map((line) => (
                  <p key={line} className="break-words">
                    {line}
                  </p>
                ))}
              </div>
            ) : (
              <>
                {changedNothing(outcome) ? (
                  <p className="break-words">MIA changed nothing on {word}.</p>
                ) : null}
                {outcome.detail === null ? null : (
                  <p className="break-words">{engineDetailText(utcInText(outcome.detail), word)}</p>
                )}
              </>
            )}
            {outcome.detail === null ? null : (
              <details className="text-xs text-muted-foreground">
                <summary className="cursor-pointer">Technical details</summary>
                <p className="mt-1 font-mono break-words">{utcInText(outcome.detail)}</p>
              </details>
            )}
            <p>The full trail and the next step are in the panel.</p>
            <p>
              <Link to="/actions" className="font-medium underline underline-offset-4">
                Open Approvals
              </Link>
            </p>
          </>
        ) : null}
        <p>Your agent learns only this outcome. You can close this page.</p>
      </div>
    </HumanPage>
  );
}
