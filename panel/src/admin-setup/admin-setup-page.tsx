// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheckIcon } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, useAuthStatus, useSetupState } from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { ErrorText, Field } from "@/components/form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { KeyStep } from "@/setup/key-step";
import { PASSWORD_MIN, TotpOffer } from "@/setup/wizard";
import { useResolvedTheme } from "@/theme/theme";

/** Shown when the link is unknown, used or expired: the agent makes a new one. */
const GONE = "This link is unknown, used or expired. Ask your agent for a new one.";

type Stage = "password" | "totp" | "key" | "done";

/**
 * The single-use admin setup page an agent's `setup_admin_link` opens (P16.15, ADR-0045). The human sets the
 * admin password here, may turn on two-factor sign-in, and downloads and confirms the encryption key backup.
 * None of it passes through the agent: the agent learns only whether the step is done. The link opens the
 * page once, before any admin password exists; setting the password signs this browser in, and the rest
 * runs under that session.
 */
export function AdminSetupPage({ linkId }: { linkId: string }) {
  const [stage, setStage] = useState<Stage>("password");
  const [password, setPassword] = useState("");
  const theme = useResolvedTheme();

  let body;
  if (stage === "password") {
    body = (
      <PasswordForm
        linkId={linkId}
        onSaved={(saved) => {
          setPassword(saved);
          setStage("totp");
        }}
      />
    );
  } else if (stage === "totp") {
    body = (
      <TotpOffer
        password={password}
        onNext={() => {
          setPassword("");
          setStage("key");
        }}
      />
    );
  } else if (stage === "key") {
    body = (
      <KeyBackup
        onNext={() => {
          setStage("done");
        }}
      />
    );
  } else {
    body = (
      <div role="status" className="space-y-2">
        <p className="flex items-center gap-2">
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          MIA&apos;s admin account is set up.
        </p>
        <p>You can close this page and go back to your agent.</p>
      </div>
    );
  }
  return (
    <section
      aria-labelledby="admin-setup-heading"
      className="mx-auto mt-8 w-full max-w-[560px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
    >
      <div className="flex flex-col items-center gap-4">
        <BrandLogo variant="lockup" ground={theme} decorative className="h-10" />
        <h1 id="admin-setup-heading" className="text-xl font-semibold">
          Set up MIA&apos;s admin account
        </h1>
      </div>
      {body}
    </section>
  );
}

function PasswordForm({
  linkId,
  onSaved,
}: {
  linkId: string;
  onSaved: (password: string) => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const state = useQuery({
    queryKey: ["admin-setup", linkId],
    retry: false,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/admin-setup/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, GONE));
      return data;
    },
  });
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (state.data === undefined) return <QueryFallback query={state} label="the setup link" />;

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (password.length < PASSWORD_MIN) {
      setError(`Use at least ${String(PASSWORD_MIN)} characters.`);
      return;
    }
    if (password !== confirm) {
      setError("The two passwords do not match.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/admin-setup/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { password },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The password could not be saved."));
      return;
    }
    setCsrfToken(data.csrf_token);
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
    onSaved(password);
  }

  return (
    <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
      <p>
        Your agent sent you here to finish setting MIA up. Choose the admin password that protects
        the panel; it stays between this browser and MIA and never goes through your agent.
      </p>
      <Field label="Password" hint={`At least ${String(PASSWORD_MIN)} characters.`}>
        {(id, hintId) => (
          <Input
            id={id}
            type="password"
            autoComplete="new-password"
            aria-describedby={hintId}
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Repeat the password">
        {(id) => (
          <Input
            id={id}
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(event) => {
              setConfirm(event.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit" disabled={busy}>
        Save password
      </Button>
    </form>
  );
}

function KeyBackup({ onNext }: { onNext: () => void }) {
  const auth = useAuthStatus();
  const setup = useSetupState(true);
  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (setup.data === undefined) return <QueryFallback query={setup} label="the encryption key" />;
  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold">Encryption key</h2>
      <KeyStep setup={setup.data} totpEnabled={auth.data.totp_enabled} onNext={onNext} />
    </div>
  );
}
