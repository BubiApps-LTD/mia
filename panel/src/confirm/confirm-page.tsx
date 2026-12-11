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
import { Input } from "@/components/ui/input";
import { useResolvedTheme } from "@/theme/theme";

type ConfirmForm = components["schemas"]["ConfirmForm"];
type ConfirmOutcome = components["schemas"]["ConfirmOutcome"];

/** Shown when the link is unknown, used or expired: the agent makes a new one. */
const GONE = "This link is unknown, used or expired. Ask your agent for a new one.";

/**
 * The single-use page where the human confirms an irreversible job an agent asked for (P16.22). The link
 * alone never shows the request: without a session the panel sign-in comes first. The job runs only after
 * the password (or a TOTP code) is entered again here; the agent learns the outcome only.
 */
export function ConfirmPage({ linkId }: { linkId: string }) {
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
        aria-labelledby="confirm-sign-in"
        className="mx-auto mt-8 w-full max-w-[400px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
      >
        <div className="flex flex-col items-center gap-4">
          <BrandLogo variant="lockup" ground={theme} decorative className="h-10" />
          <h1 id="confirm-sign-in" className="text-xl font-semibold">
            Sign in to confirm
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
  return <ConfirmRequest linkId={linkId} totp={auth.data.totp_enabled} />;
}

function ConfirmRequest({ linkId, totp }: { linkId: string; totp: boolean }) {
  const client = useApi();
  const form = useQuery({
    queryKey: ["confirm", linkId],
    retry: false,
    queryFn: async (): Promise<ConfirmForm> => {
      const { data, error } = await client.GET("/api/confirm/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, GONE));
      return data;
    },
  });
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<ConfirmOutcome | null>(null);

  if (outcome !== null) return <Outcome outcome={outcome} />;
  if (form.data === undefined) return <QueryFallback query={form} label="the request" />;
  const detail = form.data;

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (password === "" && code.trim() === "") {
      setError(totp ? "Enter your password or a code." : "Enter your password.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/confirm/{link_id}", {
      params: { path: { link_id: linkId } },
      body: {
        digest: detail.digest,
        ...(password === "" ? {} : { password }),
        ...(code.trim() === "" ? {} : { totp_code: code.trim() }),
      },
    });
    setPassword("");
    setCode("");
    if (data === undefined) {
      setError(errorMessage(failure, "The job did not run."));
      return;
    }
    setOutcome(data);
  }

  return (
    <section
      className="mx-auto mt-8 w-full max-w-[560px] space-y-4"
      aria-labelledby="confirm-heading"
    >
      <h1 id="confirm-heading" className="text-xl font-semibold">
        Confirm: {detail.title}
      </h1>
      <p>
        This cannot be undone. Your agent asked for it; nothing has run yet, and nothing runs unless
        you confirm here.
      </p>
      <div
        className="space-y-2 rounded-md border border-border p-4"
        aria-label="Written by your agent"
      >
        <p className="text-sm font-medium">Written by your agent (check it before you confirm)</p>
        <p className="break-words whitespace-pre-wrap">{detail.summary}</p>
        <dl className="space-y-1 text-sm">
          {Object.entries(detail.payload).map(([name, value]) => (
            <div key={name} className="flex gap-2">
              <dt className="font-medium">{name}</dt>
              <dd className="font-mono break-all">{JSON.stringify(value)}</dd>
            </div>
          ))}
        </dl>
      </div>
      <form
        className="space-y-3 rounded-md border border-border p-4"
        onSubmit={(event) => void submit(event)}
        noValidate
        aria-label="Confirm the job"
      >
        <Field label="Password">
          {(id) => (
            <Input
              id={id}
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
            />
          )}
        </Field>
        {totp ? (
          <Field label="Or a code from your authenticator">
            {(id) => (
              <Input
                id={id}
                inputMode="numeric"
                autoComplete="one-time-code"
                value={code}
                onChange={(event) => {
                  setCode(event.target.value);
                }}
              />
            )}
          </Field>
        ) : null}
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <Button type="submit" variant="destructive">
          Confirm and run
        </Button>
      </form>
    </section>
  );
}

function Outcome({ outcome }: { outcome: ConfirmOutcome }) {
  const ok = outcome.outcome === "done";
  return (
    <section className="mx-auto mt-8 max-w-[520px] space-y-2" role="status">
      <h1 className="text-xl font-semibold">{ok ? "Done" : "The job failed"}</h1>
      {ok ? null : <p>{outcome.reason}</p>}
      <p>You can close this page and go back to your agent.</p>
    </section>
  );
}
