// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheckIcon } from "lucide-react";
import { type SyntheticEvent, useEffect, useState } from "react";

import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, useAuthStatus, useSetupState } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { goneKind, LinkGoneError, linkFailure, markLinkUsed } from "@/components/human-link";
import { HumanPage, LinkGone } from "@/components/human-page";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AllowAgent } from "@/mcp/allow-agent";
import { KeyStep } from "@/setup/key-step";
import { keyClosed } from "@/setup/steps";
import { PASSWORD_MIN, TotpOffer } from "@/setup/wizard";

type Stage = "password" | "resume" | "totp" | "key" | "agent" | "done";

/** P24.07: the four steps, so a phone shows where the human is. */
const STEPS: Record<Exclude<Stage, "done" | "resume">, string> = {
  password: "Step 1 of 4: Password",
  totp: "Step 2 of 4: Two-factor sign-in",
  key: "Step 3 of 4: Encryption key",
  agent: "Step 4 of 4: Allow this agent",
};

/**
 * The single-use admin setup page an agent's `setup_admin_link` opens (P16.15, ADR-0045). The human sets the
 * admin password here, may turn on two-factor sign-in, and downloads and confirms the encryption key backup.
 * None of it passes through the agent: the agent learns only whether the step is done. The link opens the
 * page once, before any admin password exists; setting the password signs this browser in, and the rest
 * runs under that session. Last, "Allow this agent" (P21.08) lets the human allow the local agent that runs
 * `agent-header`, with at most the `setup` preset's permissions, or skip it. P24.95: a reload or a second tab
 * of the browser the page signed in keeps the page until the setup wizard is complete; it goes on at the key
 * step while the backup is not confirmed (`downloaded_at`), else at "Allow this agent".
 */
export function AdminSetupPage({ linkId }: { linkId: string }) {
  const [stage, setStage] = useState<Stage>("password");
  const [password, setPassword] = useState("");
  const [gone, setGone] = useState(false);

  let body;
  if (stage === "password") {
    body = (
      <PasswordForm
        linkId={linkId}
        onGone={() => {
          setGone(true);
        }}
        onSaved={(saved) => {
          markLinkUsed(linkId);
          setPassword(saved);
          setStage("totp");
        }}
        onKept={() => {
          setStage("resume");
        }}
      />
    );
  } else if (stage === "resume") {
    body = <Resume onStage={setStage} />;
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
          setStage("agent");
        }}
      />
    );
  } else if (stage === "agent") {
    body = (
      <AllowAgent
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
  if (gone) return <LinkGone kind={goneKind(linkId, null)} headingId="admin-setup-gone" />;
  return (
    <HumanPage labelledBy="admin-setup-heading">
      <div className="space-y-4 rounded-xl border border-border bg-card p-4 text-card-foreground shadow-sm sm:p-8">
        <h1 id="admin-setup-heading" className="text-xl font-semibold">
          Set up MIA&apos;s admin account
        </h1>
        {stage === "done" || stage === "resume" ? null : (
          <p className="text-sm font-medium text-muted-foreground">{STEPS[stage]}</p>
        )}
        {body}
      </div>
    </HumanPage>
  );
}

function PasswordForm({
  linkId,
  onSaved,
  onGone,
  onKept,
}: {
  linkId: string;
  onSaved: (password: string) => void;
  onGone: () => void;
  /** P24.95: the password is set and this browser's session keeps the page: go on where it was left. */
  onKept: () => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const state = useQuery({
    queryKey: ["admin-setup", linkId],
    retry: false,
    queryFn: async () => {
      const { data, error, response } = await client.GET("/api/admin-setup/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) {
        throw linkFailure(
          response.status,
          errorMessage(error, "The setup link could not be read."),
        );
      }
      return data;
    },
  });
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const lost = state.error instanceof LinkGoneError;
  const kept = state.data?.password_set === true;
  useEffect(() => {
    if (lost) onGone();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the link is gone
  }, [lost]);
  useEffect(() => {
    if (kept) onKept();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the session keeps the page
  }, [kept]);
  if (state.data === undefined || kept)
    return <QueryFallback query={state} label="the setup link" />;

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
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/admin-setup/{link_id}", {
      params: { path: { link_id: linkId } },
      body: { password },
    });
    setBusy(false);
    if (data === undefined) {
      if (response.status === 404) {
        onGone();
        return;
      }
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

/** P24.95: where a kept page goes on: the key step until the backup is confirmed, else the last step. */
function Resume({ onStage }: { onStage: (stage: Stage) => void }) {
  const setup = useSetupState(true);
  const next = setup.data === undefined ? null : keyClosed(setup.data) ? "agent" : "key";
  useEffect(() => {
    if (next !== null) onStage(next);
  }, [next, onStage]);
  return <QueryFallback query={setup} label="the setup state" />;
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
