// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, useAuthStatus } from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { ErrorText, Field } from "@/components/form";
import { LoginForm } from "@/components/login-form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { credentialLabel } from "@/sources/field-label";
import { CredentialInput } from "@/sources/provider-dialog";
import { useResolvedTheme } from "@/theme/theme";

type ConnectForm = components["schemas"]["ConnectForm"];
type ConnectOutcome = components["schemas"]["ConnectOutcome"];

/** Shown when the link is unknown, used or expired: the agent makes a new one. */
const GONE = "This link is unknown, used or expired. Ask your agent for a new one.";

/**
 * The single-use credential page an agent's `connection_credential_link` opens (P16.11, ADR-0043). The
 * link alone never shows the form: without a session the panel sign-in comes first. The key goes from this
 * browser to MIA only; the agent learns the outcome, never the key (U-08). For an OAuth source (P17.08,
 * `sign_in`) the page starts the provider sign-in instead and the callback page finishes it.
 */
export function ConnectPage({ linkId }: { linkId: string }) {
  const queryClient = useQueryClient();
  const auth = useAuthStatus();
  const theme = useResolvedTheme();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) {
    return (
      <section className="mx-auto mt-8 max-w-[480px] space-y-2">
        <h1 className="text-xl font-semibold">MIA is not set up yet</h1>
        <p>Finish the MIA setup first, then ask your agent for a new link.</p>
      </section>
    );
  }
  if (!auth.data.authenticated) {
    return (
      <section
        aria-labelledby="connect-sign-in"
        className="mx-auto mt-8 w-full max-w-[400px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
        data-connect-sign-in=""
      >
        <div className="flex flex-col items-center gap-4">
          <BrandLogo variant="lockup" ground={theme} decorative className="h-10" />
          <h1 id="connect-sign-in" className="text-xl font-semibold">
            Sign in to enter the key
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
  return <CredentialEntry linkId={linkId} />;
}

function CredentialEntry({ linkId }: { linkId: string }) {
  const client = useApi();
  const form = useQuery({
    queryKey: ["connect", linkId],
    retry: false,
    queryFn: async (): Promise<ConnectForm> => {
      const { data, error } = await client.GET("/api/connect/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, GONE));
      return data;
    },
  });
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<ConnectOutcome | null>(null);

  if (outcome !== null) return <Outcome outcome={outcome} />;
  if (form.data === undefined) return <QueryFallback query={form} label="the credential form" />;
  const detail = form.data;

  const signIn = detail.sign_in;
  // P17.10 (D-13): the connection's separate write key; it is saved as the write record, the read key stays.
  const writeKey = detail.write_key;

  async function startSignIn() {
    // P17.08: an OAuth source; the client fields are saved (when typed) and the provider sign-in starts.
    // The provider returns to /oauth/callback, which finishes it; the agent learns only the outcome.
    const typed = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== ""));
    if (Object.keys(typed).length === 0 && !detail.credential_set) {
      setError("Enter the OAuth client ID and secret.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/connect/{link_id}/oauth/start", {
      params: { path: { link_id: linkId } },
      body: { values: typed, redirect_uri: `${window.location.origin}/oauth/callback` },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    setValues({});
    window.location.assign(data.authorization_url);
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (signIn) {
      await startSignIn();
      return;
    }
    const missing = detail.fields.filter((f) => f.required && (values[f.name] ?? "").trim() === "");
    if (missing.length > 0) {
      setError(`Enter ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.POST("/api/connect/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { values },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The key could not be saved."));
      return;
    }
    setValues({});
    setOutcome(data);
  }

  return (
    <section
      className="mx-auto mt-8 w-full max-w-[520px] space-y-4"
      aria-labelledby="connect-heading"
    >
      <h1 id="connect-heading" className="text-xl font-semibold">
        {signIn
          ? `Sign in with ${detail.source_name}`
          : writeKey
            ? `Enable writes with a ${detail.source_name} write key`
            : `Enter the ${detail.source_name} key`}
      </h1>
      <p>
        For the connection <strong>{detail.display_name}</strong> of the project{" "}
        <strong>{detail.project_name}</strong>.{" "}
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
      <form
        className="space-y-3 rounded-md border border-border p-4"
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
        <Button type="submit">
          {signIn ? `Continue to ${detail.source_name}` : "Save and test"}
        </Button>
      </form>
    </section>
  );
}

function Outcome({ outcome }: { outcome: ConnectOutcome }) {
  const ok = outcome.outcome === "saved_and_tested";
  return (
    <section className="mx-auto mt-8 max-w-[520px] space-y-2" role="status">
      <h1 className="text-xl font-semibold">
        {ok ? "Saved and tested" : "Saved, but the test failed"}
      </h1>
      {ok ? null : <p>{outcome.reason}</p>}
      {outcome.fix_url === null ? null : (
        <p>
          <a className="underline" href={outcome.fix_url} target="_blank" rel="noreferrer">
            How to fix it
          </a>
        </p>
      )}
      <p>You can close this page and go back to your agent.</p>
    </section>
  );
}
