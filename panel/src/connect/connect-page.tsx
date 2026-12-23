// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery } from "@tanstack/react-query";
import { CircleAlertIcon, CircleCheckIcon } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { useAuthStatus } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import {
  type GoneKind,
  goneKind,
  LinkGoneError,
  linkFailure,
  markLinkUsed,
  useSessionEnded,
  useSessionEndedQuery,
} from "@/components/human-link";
import {
  HumanNotSetUp,
  HumanPage,
  HumanSignIn,
  LinkGone,
  Requester,
} from "@/components/human-page";
import { LocalTime } from "@/components/local-time";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { credentialLabel } from "@/sources/field-label";
import { CredentialInput } from "@/sources/provider-dialog";

type ConnectForm = components["schemas"]["ConnectForm"];
type ConnectOutcome = components["schemas"]["ConnectOutcome"];
type CredentialField = ConnectForm["fields"][number];

/**
 * The single-use credential page an agent's `connection_credential_link` opens (P16.11, ADR-0043). The
 * link alone never shows the form: without a session the panel sign-in comes first. The key goes from this
 * browser to MIA only; the agent learns the outcome, never the key (U-08). For an OAuth source (P17.08,
 * `sign_in`) the page starts the provider sign-in instead and the callback page finishes it.
 */
export function ConnectPage({ linkId }: { linkId: string }) {
  const auth = useAuthStatus();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) {
    return (
      <HumanNotSetUp
        headingId="connect-not-set-up"
        text="Finish the MIA setup first, then ask your agent for a new link."
      />
    );
  }
  if (!auth.data.authenticated) {
    return (
      <HumanSignIn
        headingId="connect-sign-in"
        title="Sign in to enter the key"
        totp={auth.data.totp_enabled}
        data-connect-sign-in=""
      />
    );
  }
  return <CredentialEntry linkId={linkId} />;
}

/**
 * The connect page's own states after the submit (P24.07, X-36). "done" and "failed" keep the form they
 * answered: the link is used from then on, so a later refetch of the stale form (the tab regains focus)
 * gets the server's 404, and the saved outcome must still win over it (KARAR review r1).
 */
type After =
  | { kind: "form" }
  | { kind: "done"; outcome: ConnectOutcome; detail: ConnectForm }
  | { kind: "failed"; outcome: ConnectOutcome; detail: ConnectForm }
  | { kind: "gone"; gone: GoneKind };

function CredentialEntry({ linkId }: { linkId: string }) {
  const client = useApi();
  const ended = useSessionEnded();
  const form = useQuery({
    queryKey: ["connect", linkId],
    retry: false,
    queryFn: async (): Promise<ConnectForm> => {
      const { data, error, response } = await client.GET("/api/connect/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) {
        throw linkFailure(response.status, errorMessage(error, "The form could not be loaded."));
      }
      return data;
    },
  });
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [after, setAfter] = useState<After>({ kind: "form" });

  useSessionEndedQuery(form.error);

  if (after.kind === "done") return <Outcome detail={after.detail} outcome={after.outcome} />;
  if (after.kind === "gone") return <LinkGone kind={after.gone} headingId="connect-gone" />;
  const shown = after.kind === "failed" ? after.detail : form.data;
  if (after.kind !== "failed" && form.error instanceof LinkGoneError) {
    return <LinkGone kind={goneKind(linkId, null)} headingId="connect-gone" />;
  }
  if (shown === undefined) return <QueryFallback query={form} label="the credential form" />;
  const detail = shown;

  const signIn = detail.sign_in;
  // P17.10 (D-13): the connection's separate write key; it is saved as the write record, the read key stays.
  const writeKey = detail.write_key;
  const failed = after.kind === "failed" ? after.outcome : null;
  // X-36: after a failed test the key is saved and the link used; while the link's time runs, the human
  // fixes the key here through the panel's own Replace credential and Test (the same session).
  const canRetry = failed !== null && Date.parse(detail.expires_at) > Date.now();

  async function startSignIn() {
    // P17.08: an OAuth source; the client fields are saved (when typed) and the provider sign-in starts.
    // The provider returns to /oauth/callback, which finishes it; the agent learns only the outcome.
    const typed = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== ""));
    if (Object.keys(typed).length === 0 && !detail.credential_set) {
      setError("Enter the OAuth client ID and secret.");
      return;
    }
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/connect/{link_id}/oauth/start", {
      params: { path: { link_id: linkId } },
      body: { values: typed, redirect_uri: `${window.location.origin}/oauth/callback` },
    });
    if (data === undefined) {
      if (gone(response.status)) return;
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    setValues({});
    window.location.assign(data.authorization_url);
  }

  /** A 401 or 404 of the submit: the session ended, or the link was used or expired in between. */
  function gone(status: number): boolean {
    if (status === 401) {
      ended();
      return true;
    }
    if (status === 404) {
      const expired = Date.parse(detail.expires_at) <= Date.now();
      setAfter({ kind: "gone", gone: expired ? "expired" : "used" });
      return true;
    }
    return false;
  }

  function missingFields(): CredentialField[] {
    return detail.fields.filter((f) => f.required && (values[f.name] ?? "").trim() === "");
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (signIn) {
      await startSignIn();
      return;
    }
    const missing = missingFields();
    if (missing.length > 0) {
      setError(`Enter ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    setBusy(true);
    if (failed !== null) {
      await retry();
      setBusy(false);
      return;
    }
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/connect/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { values },
    });
    setBusy(false);
    if (data === undefined) {
      if (gone(response.status)) return;
      setError(errorMessage(failure, "The key could not be saved."));
      return;
    }
    markLinkUsed(linkId);
    setValues({});
    setAfter(
      data.outcome === "saved_and_tested"
        ? { kind: "done", outcome: data, detail }
        : { kind: "failed", outcome: data, detail },
    );
  }

  /** X-36: the fixed key replaces the saved one and is tested, as the connection page does. */
  async function retry() {
    const connection = { params: { path: { connection_id: detail.connection_id } } };
    const saved = await client.PUT("/api/connections/{connection_id}/credential", {
      ...connection,
      body: { values },
    });
    if (saved.data === undefined) {
      if (saved.response.status === 401) ended();
      else setError(errorMessage(saved.error, "The key could not be saved."));
      return;
    }
    setValues({});
    const test = await client.POST("/api/connections/{connection_id}/test", connection);
    if (test.data === undefined) {
      if (test.response.status === 401) ended();
      else setError(errorMessage(test.error, "The key was saved but could not be tested."));
      return;
    }
    const outcome: ConnectOutcome = test.data.ok
      ? { outcome: "saved_and_tested", status: test.data.status, reason: null, fix_url: null }
      : {
          outcome: "saved_test_failed",
          status: test.data.status,
          reason:
            test.data.error === null ? null : `${test.data.error.kind}: ${test.data.error.reason}`,
          fix_url: test.data.error?.fix_url ?? null,
        };
    setAfter(
      test.data.ok ? { kind: "done", outcome, detail } : { kind: "failed", outcome, detail },
    );
  }

  const title = signIn
    ? `Sign in with ${detail.source_name}`
    : writeKey
      ? `Enable writes with a ${detail.source_name} write key`
      : `Enter the ${detail.source_name} key`;

  return (
    <HumanPage labelledBy="connect-heading">
      <h1 id="connect-heading" className="text-xl font-semibold">
        {failed === null ? title : "Saved, but the test failed"}
      </h1>
      <Requester name={detail.requester} project={detail.project_name} />
      {failed === null ? (
        <p>
          For the connection <strong>{detail.display_name}</strong>
          {detail.project_name === "" ? null : (
            <>
              {" "}
              of the project <strong>{detail.project_name}</strong>
            </>
          )}
          .{" "}
          {signIn
            ? detail.credential_set
              ? "Leave the fields empty to sign in with the saved OAuth client, or enter a new one. "
              : "Enter the OAuth client from your own Google Cloud project, then continue to the sign-in. "
            : detail.credential_set
              ? "The new key replaces the saved one. "
              : ""}
          {writeKey
            ? "Enter a key with the write role. It is tested first and saved only when the source accepts it; " +
              "the read key stays as it is. MIA sends an ad change only after you approve it in the panel. "
            : null}
          {signIn
            ? "The sign-in is saved in MIA and never shown again; your agent only learns whether it works."
            : "The key is saved in MIA and never shown again; your agent only learns whether it works."}
        </p>
      ) : (
        <TestFailed outcome={failed} detail={detail} canRetry={canRetry} />
      )}
      {failed !== null && !canRetry ? null : (
        <form
          className="space-y-3 rounded-md border border-border p-3 sm:p-4"
          onSubmit={(event) => void submit(event)}
          noValidate
          aria-label={signIn ? "Sign in" : "Enter the key"}
        >
          {detail.fields.map((f) => (
            <Field
              key={f.name}
              label={credentialLabel(f)}
              {...(f.description === null ? {} : { hint: f.description })}
            >
              {(id, hintId) => (
                <CredentialInput
                  field={f}
                  id={id}
                  hintId={hintId}
                  value={values[f.name] ?? ""}
                  onChange={(value) => {
                    setValues({ ...values, [f.name]: value });
                  }}
                />
              )}
            </Field>
          ))}
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <Button type="submit" disabled={busy} className="max-w-full whitespace-normal">
            {signIn
              ? `Continue to ${detail.source_name}`
              : failed === null
                ? "Save and test"
                : "Save and test again"}
          </Button>
        </form>
      )}
      <p className="text-sm text-muted-foreground">
        This link works until <LocalTime value={detail.expires_at} />.
      </p>
    </HumanPage>
  );
}

function FixLink({ url }: { url: string | null }) {
  if (url === null) return null;
  return (
    <p>
      <a className="underline" href={url} target="_blank" rel="noreferrer">
        How to fix it
      </a>
    </p>
  );
}

/** X-36: the failed test's reason, and the retry while the link's time runs (or the way on after). */
function TestFailed({
  outcome,
  detail,
  canRetry,
}: {
  outcome: ConnectOutcome;
  detail: ConnectForm;
  canRetry: boolean;
}) {
  return (
    <div role="alert" className="space-y-2">
      <p className="flex items-start gap-2">
        <CircleAlertIcon aria-hidden="true" className="mt-1 size-4 shrink-0 text-destructive" />
        <span>
          The key for <strong>{detail.display_name}</strong> was saved, but {detail.source_name} did
          not accept it.
        </span>
      </p>
      {outcome.reason === null ? null : <p className="break-words">{outcome.reason}</p>}
      <FixLink url={outcome.fix_url} />
      <p>
        {canRetry
          ? "Fix the key below and test it again. Your agent sees the failed test until then."
          : "This link has expired. Ask your agent for a new link, or replace the key on the connection's page in the panel."}
      </p>
    </div>
  );
}

function Outcome({ detail, outcome }: { detail: ConnectForm; outcome: ConnectOutcome }) {
  return (
    <HumanPage labelledBy="connect-done">
      <div role="status" className="space-y-2">
        <h1 id="connect-done" className="flex items-start gap-2 text-xl font-semibold">
          <CircleCheckIcon aria-hidden="true" className="mt-1 size-5 shrink-0 text-success" />
          Saved and tested
        </h1>
        <p>
          {detail.source_name} accepted the key for <strong>{detail.display_name}</strong>. Your
          agent sees that it works and goes on with the next step.
        </p>
        <FixLink url={outcome.fix_url} />
        <p>You can close this page and go back to your agent.</p>
      </div>
    </HumanPage>
  );
}
