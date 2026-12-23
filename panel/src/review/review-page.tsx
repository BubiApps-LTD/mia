// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, useAuthStatus } from "@/api/queries";
import { DiffTable, Guardrails, RejectForm } from "@/actions/proposal-page";
import { platformLabel, type RejectCode, statusLabel, UNDO_NOTICE, words } from "@/actions/shared";
import { BrandLogo } from "@/components/brand-logo";
import { ErrorText, Field } from "@/components/form";
import { LocalTime } from "@/components/local-time";
import { LoginForm } from "@/components/login-form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useResolvedTheme } from "@/theme/theme";

type ReviewForm = components["schemas"]["ReviewForm"];
type ReviewOutcome = components["schemas"]["ReviewOutcome"];

/** Shown when the link is unknown, used or expired: the agent makes a new one. */
const GONE = "This link is unknown, used or expired. Ask your agent for a new one.";

const OUTCOME_TITLES: Record<ReviewOutcome["outcome"], string> = {
  approved_and_applied: "Approved and applied",
  rejected: "Rejected",
  failed: "Approved, but not applied",
};

/**
 * The single-use page where the human decides on one ad change an agent proposed (P17.27, ADR-0044). The
 * link alone shows and approves nothing: without a session the panel sign-in comes first, and every approval
 * needs the password or an authenticator code again, whatever the change's risk. There is no approve-all.
 */
export function ReviewPage({ linkId }: { linkId: string }) {
  const queryClient = useQueryClient();
  const auth = useAuthStatus();
  const theme = useResolvedTheme();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) {
    return (
      <section className="mx-auto mt-8 max-w-[480px] space-y-2">
        <h1 className="text-xl font-semibold">MIA is not set up yet</h1>
        <p>Set the admin password first, then ask your agent for a new link.</p>
      </section>
    );
  }
  if (!auth.data.authenticated) {
    return (
      <section
        aria-labelledby="review-sign-in"
        className="mx-auto mt-8 w-full max-w-[400px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
      >
        <div className="flex flex-col items-center gap-4">
          <BrandLogo variant="plate" ground={theme} decorative className="h-10" />
          <h1 id="review-sign-in" className="text-xl font-semibold">
            Sign in to review the change
          </h1>
        </div>
        <LoginForm
          totp={auth.data.totp_enabled}
          onSignedIn={() => {
            void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
          }}
        />
      </section>
    );
  }
  return <ReviewRequest linkId={linkId} />;
}

function ReviewRequest({ linkId }: { linkId: string }) {
  const client = useApi();
  const form = useQuery({
    queryKey: ["review", linkId],
    retry: false,
    queryFn: async (): Promise<ReviewForm> => {
      const { data, error } = await client.GET("/api/review/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, GONE));
      return data;
    },
  });
  const [outcome, setOutcome] = useState<ReviewOutcome | null>(null);

  if (outcome !== null) return <Decided outcome={outcome} />;
  if (form.data === undefined) return <QueryFallback query={form} label="the change" />;
  return <ReviewDecision linkId={linkId} detail={form.data} onDecided={setOutcome} />;
}

function ReviewDecision({
  linkId,
  detail,
  onDecided,
}: {
  linkId: string;
  detail: ReviewForm;
  onDecided: (outcome: ReviewOutcome) => void;
}) {
  const client = useApi();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const action = detail.action;

  /** Approve with the password or a code; reject with a reason code and an optional note (P24 review r1). */
  async function decide(
    decision: "approve" | "reject",
    rejection?: { reason_code: RejectCode; reason: string | null },
  ) {
    setError(null);
    if (decision === "approve" && password === "" && code === "") {
      setError("Enter your password or an authenticator code to approve.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/review/{link_id}", {
      params: { path: { link_id: linkId } },
      body:
        decision === "approve"
          ? {
              decision,
              password: password === "" ? null : password,
              totp_code: code === "" ? null : code,
            }
          : { decision, ...rejection },
    });
    setBusy(false);
    setPassword("");
    setCode("");
    if (data === undefined) {
      setError(errorMessage(failure, "The decision could not be recorded."));
      return;
    }
    onDecided(data);
  }

  function approve(event: SyntheticEvent) {
    event.preventDefault();
    void decide("approve");
  }

  return (
    <section
      className="mx-auto mt-8 w-full max-w-[720px] space-y-4"
      aria-labelledby="review-heading"
    >
      <h1 id="review-heading" className="text-xl font-semibold">
        Review a suggested change
      </h1>
      <p>
        Your agent asks you to decide on one change to your {platformLabel(action.source)} account
        in project {detail.project_name}. Nothing changes until you approve it here; this link works
        once.
      </p>
      <p className="text-sm text-muted-foreground">
        {words(action.action_type)} on <span className="font-mono">{action.entity}</span> ·{" "}
        {statusLabel(action.status)} · link expires <LocalTime value={detail.expires_at} />
      </p>
      <p className="text-sm" aria-label="Account and campaign">
        {platformLabel(action.source)} account{" "}
        <span className="font-medium">{action.connection_name ?? action.connection_id}</span> ·
        campaign <span className="font-mono">{action.campaign_id}</span>
      </p>
      <DiffTable action={action} />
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
          The agent&apos;s rationale
        </h2>
        <p className="text-sm text-muted-foreground">
          Written by the agent and shown as plain text; check it against the change above.
        </p>
        <p className="rounded-md border border-border bg-card p-3 text-sm whitespace-pre-wrap">
          {detail.rationale}
        </p>
      </section>
      {detail.evidence.length === 0 ? null : (
        <section className="space-y-2" aria-labelledby="review-evidence">
          <h2 id="review-evidence" className="text-lg font-semibold">
            Evidence the agent queried
          </h2>
          {detail.evidence.map((item, n) => (
            <pre
              key={String(n)}
              tabIndex={0}
              aria-label={`Evidence ${String(n + 1)}`}
              className="overflow-x-auto rounded-md border border-border bg-card p-3 font-mono text-xs whitespace-pre-wrap"
            >
              {JSON.stringify(item, null, 2)}
            </pre>
          ))}
        </section>
      )}
      <form className="space-y-2" onSubmit={approve} noValidate>
        <p className="text-sm font-medium">
          To approve, confirm with your password or an authenticator code if two-factor sign-in is
          enabled.
        </p>
        <div className="flex flex-wrap gap-2">
          <Field label="Password">
            {(id) => (
              <Input
                id={id}
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Authenticator code">
            {(id) => (
              <Input
                id={id}
                inputMode="numeric"
                autoComplete="one-time-code"
                className="w-32"
                value={code}
                onChange={(e) => {
                  setCode(e.target.value);
                }}
              />
            )}
          </Field>
        </div>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy}>
            Approve and apply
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
      {rejecting ? (
        <RejectForm
          label="this change"
          busy={busy}
          onCancel={() => {
            setRejecting(false);
          }}
          onReject={(reason_code, text) =>
            void decide("reject", { reason_code, reason: text || null })
          }
        />
      ) : null}
    </section>
  );
}

function Decided({ outcome }: { outcome: ReviewOutcome }) {
  return (
    <section
      className="mx-auto mt-8 w-full max-w-[560px] space-y-2"
      aria-labelledby="decided-heading"
    >
      <h1 id="decided-heading" className="text-xl font-semibold">
        {OUTCOME_TITLES[outcome.outcome]}
      </h1>
      <p>
        {statusLabel(outcome.status)}
        {outcome.detail === null ? "" : `: ${outcome.detail}`}
      </p>
      <p>Your agent learns only this outcome. You can close this page.</p>
    </section>
  );
}
