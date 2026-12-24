// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { CircleAlertIcon, CircleCheckIcon } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { useAuthStatus } from "@/api/queries";
import { CopySnippet } from "@/components/copy-snippet";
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
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { breakable } from "@/lib/breakable";

type ConfirmForm = components["schemas"]["ConfirmForm"];
type ConfirmOutcome = components["schemas"]["ConfirmOutcome"];

/** What a dead confirm link did not do, per kind (P24.52): nothing ran, or where its outcome is. */
const CONFIRM_GONE_OUTCOMES: Record<GoneKind, string> = {
  expired: "Nothing ran.",
  used: "You already decided on it in this tab; the outcome is in Activity.",
  gone: "If it expired, nothing ran; if it was used, the outcome is in Activity.",
};

function ConfirmGone({ kind }: { kind: GoneKind }) {
  return (
    <LinkGone
      kind={kind}
      headingId="confirm-gone"
      outcome={CONFIRM_GONE_OUTCOMES[kind]}
      next={
        <Link to="/activity" className="font-medium underline underline-offset-4">
          Open Activity
        </Link>
      }
    />
  );
}

/**
 * The single-use page where the human confirms an irreversible job an agent asked for (P16.22). The link
 * alone never shows the request: without a session the panel sign-in comes first. The job runs only after
 * the password (and the authenticator code when two-factor sign-in is on) is entered again here; the agent learns the outcome only.
 */
export function ConfirmPage({ linkId }: { linkId: string }) {
  const auth = useAuthStatus();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) {
    return (
      <HumanNotSetUp
        headingId="confirm-not-set-up"
        text="Finish the MIA setup first, then ask your agent for a new link."
      />
    );
  }
  if (!auth.data.authenticated) {
    return (
      <HumanSignIn
        headingId="confirm-sign-in"
        title="Sign in to confirm"
        totp={auth.data.totp_enabled}
      />
    );
  }
  return <ConfirmRequest linkId={linkId} totp={auth.data.totp_enabled} />;
}

function ConfirmRequest({ linkId, totp }: { linkId: string; totp: boolean }) {
  const client = useApi();
  const ended = useSessionEnded();
  const form = useQuery({
    queryKey: ["confirm", linkId],
    retry: false,
    queryFn: async (): Promise<ConfirmForm> => {
      const { data, error, response } = await client.GET("/api/confirm/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) {
        throw linkFailure(response.status, errorMessage(error, "The request could not be loaded."));
      }
      return data;
    },
  });
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The outcome keeps the form it answered: the link is used from then on, so a later refetch of the stale
  // form (the tab regains focus) gets the server's 404, and the saved outcome must still win over it.
  const [done, setDone] = useState<{ outcome: ConfirmOutcome; detail: ConfirmForm } | null>(null);
  const [gone, setGone] = useState<GoneKind | null>(null);
  useSessionEndedQuery(form.error);

  if (done !== null) return <Outcome outcome={done.outcome} detail={done.detail} />;
  if (gone !== null) return <ConfirmGone kind={gone} />;
  if (form.error instanceof LinkGoneError) {
    return <ConfirmGone kind={goneKind(linkId, null)} />;
  }
  if (form.data === undefined) return <QueryFallback query={form} label="the request" />;
  const detail = form.data;

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const missing = reauthMissing(password, code, totp);
    if (missing !== null) {
      setError(missing);
      return;
    }
    setBusy(true);
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/confirm/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { digest: detail.digest, ...reauthBody(password, code, totp) },
    });
    setBusy(false);
    setPassword("");
    setCode("");
    if (data === undefined) {
      if (response.status === 401) {
        ended();
        return;
      }
      if (response.status === 404) {
        setGone(Date.parse(detail.expires_at) <= Date.now() ? "expired" : "used");
        return;
      }
      setError(errorMessage(failure, "The job did not run."));
      return;
    }
    markLinkUsed(linkId);
    setDone({ outcome: data, detail });
  }

  return (
    <HumanPage labelledBy="confirm-heading">
      <h1 id="confirm-heading" className="text-xl font-semibold">
        Confirm: {detail.title}
      </h1>
      <Requester name={detail.requester} />
      <p>
        This cannot be undone. Your agent asked for it; nothing has run yet, and nothing runs unless
        you confirm here.
      </p>
      <div
        className="space-y-2 rounded-md border border-border p-3 sm:p-4"
        aria-label="Written by your agent"
      >
        <p className="text-sm font-medium">Written by your agent (check it before you confirm)</p>
        <p className="break-words whitespace-pre-wrap">{detail.summary}</p>
        <dl className="space-y-1 text-sm">
          {Object.entries(detail.payload).map(([name, value]) => (
            <div key={name} className="flex flex-wrap gap-x-2">
              <dt className="font-medium">{name}</dt>
              <dd className="min-w-0 font-mono break-words whitespace-pre-wrap">
                {breakable(JSON.stringify(value))}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      <form
        className="space-y-3 rounded-md border border-border p-3 sm:p-4"
        onSubmit={(event) => void submit(event)}
        noValidate
        aria-label="Confirm the job"
      >
        <ReauthFields
          totp={totp}
          password={password}
          code={code}
          onPassword={setPassword}
          onCode={setCode}
        />
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant="destructive" disabled={busy}>
            Yes, run it
          </Button>
          <Link to="/" className="text-sm font-medium underline underline-offset-4">
            Don&apos;t run it
          </Link>
        </div>
        <p className="text-sm text-muted-foreground">
          This link works until <UtcTime value={detail.expires_at} />. If you leave, nothing runs.
        </p>
      </form>
    </HumanPage>
  );
}

function Outcome({ outcome, detail }: { outcome: ConfirmOutcome; detail: ConfirmForm }) {
  const ok = outcome.outcome === "done";
  return (
    <HumanPage labelledBy="confirm-outcome">
      <div role="status" className="space-y-3">
        <h1 id="confirm-outcome" className="flex items-start gap-2 text-xl font-semibold">
          {ok ? (
            <CircleCheckIcon aria-hidden="true" className="mt-1 size-5 shrink-0 text-success" />
          ) : (
            <CircleAlertIcon aria-hidden="true" className="mt-1 size-5 shrink-0 text-destructive" />
          )}
          {ok ? "Done" : "The job failed"}
        </h1>
        {ok ? null : (
          <>
            <p className="break-words">{outcome.reason}</p>
            <p>
              Nothing else ran. Check what happened, then ask your agent to try again: it makes a
              new link.
            </p>
            <p>
              <Link to="/activity" className="font-medium underline underline-offset-4">
                Open Activity in the panel
              </Link>
            </p>
            <CopySnippet
              kind="command"
              label="Text for your agent"
              text={`The job "${detail.title}" failed: ${outcome.reason ?? "no reason given"}. Please try again.`}
            />
          </>
        )}
        <p>You can close this page and go back to your agent.</p>
      </div>
    </HumanPage>
  );
}
