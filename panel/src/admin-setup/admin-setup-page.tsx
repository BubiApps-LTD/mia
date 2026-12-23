// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheckIcon } from "lucide-react";
import { type SyntheticEvent, useEffect, useState } from "react";

import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  AUTH_QUERY_KEY,
  MCP_QUERY_KEY,
  useAuthStatus,
  useMcpTab,
  useSetupState,
} from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { goneKind, LinkGoneError, linkFailure, markLinkUsed } from "@/components/human-link";
import { HumanPage, LinkGone } from "@/components/human-page";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PERMISSION_NAMES } from "@/mcp/clients";
import { KeyStep } from "@/setup/key-step";
import { PASSWORD_MIN, TotpOffer } from "@/setup/wizard";

type Stage = "password" | "totp" | "key" | "agent" | "done";

/** P24.07: the four steps, so a phone shows where the human is. */
const STEPS: Record<Exclude<Stage, "done">, string> = {
  password: "Step 1 of 4: Password",
  totp: "Step 2 of 4: Two-step sign-in",
  key: "Step 3 of 4: Encryption key",
  agent: "Step 4 of 4: Allow this agent",
};

/**
 * The single-use admin setup page an agent's `setup_admin_link` opens (P16.15, ADR-0045). The human sets the
 * admin password here, may turn on two-factor sign-in, and downloads and confirms the encryption key backup.
 * None of it passes through the agent: the agent learns only whether the step is done. The link opens the
 * page once, before any admin password exists; setting the password signs this browser in, and the rest
 * runs under that session. Last, "Allow this agent" (P21.08) lets the human allow the local agent that runs
 * `agent-header`, with at most the `setup` preset's permissions, or skip it.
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
        {stage === "done" ? null : (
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
}: {
  linkId: string;
  onSaved: (password: string) => void;
  onGone: () => void;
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
  useEffect(() => {
    if (lost) onGone();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the link is gone
  }, [lost]);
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

type Scope = keyof typeof PERMISSION_NAMES;

/**
 * "Allow this agent" (P21.08, ADR-0058): the local agent grant the `agent-header` helper mints tokens from.
 * The `setup` preset is pre-selected; a permission can be removed, never added beyond it, and Suggest ad
 * changes and Administer are never offered. The grant is listed on the Agents page, where it can be revoked.
 */
export function AllowAgent({ onNext }: { onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const tab = useMcpTab();
  const [scopes, setScopes] = useState<Scope[] | null>(null);
  const [allProjects, setAllProjects] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (tab.data === undefined) return <QueryFallback query={tab} label="the agent permissions" />;
  const offered: Scope[] = tab.data.presets.find((p) => p.id === "setup")?.scopes ?? [];
  const chosen = scopes ?? offered;
  const projects = tab.data.projects;

  async function allow(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (chosen.length === 0) {
      setError("Choose at least one permission, or skip this step.");
      return;
    }
    if (!allProjects && selected.length === 0) {
      setError("Choose at least one project, or keep all projects.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.PUT("/api/mcp/agent-grant", {
      body: { scopes: chosen, projects: allProjects ? null : selected },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The agent could not be allowed."));
      return;
    }
    queryClient.setQueryData(MCP_QUERY_KEY, data);
    onNext();
  }

  return (
    <form className="space-y-4" onSubmit={(event) => void allow(event)} noValidate>
      <h2 className="text-lg font-semibold">Allow this agent</h2>
      <p>
        The agent on this machine reaches MIA by running agent-header. Allow it once here and its
        tokens get exactly these permissions; you can revoke it on the Agents page.
      </p>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Permissions</legend>
        {offered.map((scope) => (
          <label key={scope} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={chosen.includes(scope)}
              onChange={(e) => {
                const on = e.target.checked;
                setScopes(offered.filter((s) => (s === scope ? on : chosen.includes(s))));
              }}
            />
            {PERMISSION_NAMES[scope]}
          </label>
        ))}
      </fieldset>
      {projects.length === 0 ? null : (
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Projects</legend>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="agent-projects"
              checked={allProjects}
              onChange={() => {
                setAllProjects(true);
              }}
            />
            All projects
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="agent-projects"
              checked={!allProjects}
              onChange={() => {
                setAllProjects(false);
              }}
            />
            Only some projects
          </label>
          {allProjects
            ? null
            : projects.map((project) => (
                <label key={project.project_id} className="ml-6 flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selected.includes(project.project_id)}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setSelected(
                        on
                          ? [...selected, project.project_id]
                          : selected.filter((id) => id !== project.project_id),
                      );
                    }}
                  />
                  {project.name}
                </label>
              ))}
        </fieldset>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          Allow this agent
        </Button>
        <Button type="button" variant="outline" onClick={onNext}>
          Not now
        </Button>
      </div>
    </form>
  );
}
