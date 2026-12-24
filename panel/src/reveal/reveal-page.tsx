// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type { components } from "@/api/schema";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, useAuthStatus } from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { CopySnippet } from "@/components/copy-snippet";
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
import { LinkGone } from "@/components/human-page";
import { LoginForm } from "@/components/login-form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  DEFAULT_EXPIRY_DAYS,
  EXPIRY_CHOICES,
  EXPIRY_HINT,
  type ExpiryDays,
  expiryFromValue,
  expiryValue,
  PERMISSION_NAMES,
  tableAccessText,
} from "@/mcp/clients";
import { useResolvedTheme } from "@/theme/theme";

type RevealForm = components["schemas"]["RevealForm"];
type Issued = components["schemas"]["McpIssuedToken"];
type Permission = RevealForm["scopes"][number];

/** Shown when the link is unknown, used or expired: the agent makes a new one. */
const GONE = "This link is unknown, used or expired. Ask your agent for a new one.";

/** Without the read scope the token may query no table, whatever allowlist the request carried (P17.45). */
const NO_READ_TABLES = "No table: without Read data the token cannot query data.";

/** The expiry choices the human may pick: the asked one or shorter; Never only when the agent asked for it. */
function expiryChoices(asked: ExpiryDays | null): typeof EXPIRY_CHOICES {
  return EXPIRY_CHOICES.filter((c) => (asked === null ? true : c.days !== null && c.days <= asked));
}

function expiryAskedText(asked: ExpiryDays | null): string {
  if (asked === null) return "Your agent asked for a token that never expires.";
  return asked === 365
    ? "Your agent asked for a token that expires in 1 year."
    : `Your agent asked for a token that expires in ${String(asked)} days.`;
}

const SNIPPET_LABELS: Record<string, string> = {
  claude_code: "Claude Code",
  cursor: "Cursor",
  codex: "Codex CLI",
  gemini_cli: "Gemini CLI",
};

/**
 * The single-use page where the human creates the agent token an agent asked for (P17.21). The link alone
 * never shows the request: without a session the panel sign-in comes first. The human may only narrow the
 * permissions and projects; the token is then shown here once and never reaches the agent's chat.
 */
export function RevealPage({ linkId }: { linkId: string }) {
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
        aria-labelledby="reveal-sign-in"
        className="mx-auto mt-8 w-full max-w-[400px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
      >
        <div className="flex flex-col items-center gap-4">
          <BrandLogo variant="plate" ground={theme} decorative className="h-10" />
          <h1 id="reveal-sign-in" className="text-xl font-semibold">
            Sign in to create the token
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
  return <RevealRequest linkId={linkId} />;
}

function RevealRequest({ linkId }: { linkId: string }) {
  const client = useApi();
  const form = useQuery({
    queryKey: ["reveal", linkId],
    retry: false,
    queryFn: async (): Promise<RevealForm> => {
      const { data, error, response } = await client.GET("/api/reveal/{link_id}", {
        params: { path: { link_id: linkId } },
      });
      if (data === undefined) throw linkFailure(response.status, errorMessage(error, GONE));
      return data;
    },
  });
  const [issued, setIssued] = useState<Issued | null>(null);
  const [gone, setGone] = useState<GoneKind | null>(null);
  useSessionEndedQuery(form.error);

  if (issued !== null) return <ShownOnce issued={issued} />;
  if (gone !== null) return <LinkGone kind={gone} headingId="reveal-gone" />;
  if (form.error instanceof LinkGoneError) {
    return <LinkGone kind={goneKind(linkId, null)} headingId="reveal-gone" />;
  }
  if (form.data === undefined) return <QueryFallback query={form} label="the request" />;
  return (
    <RevealChoice
      linkId={linkId}
      detail={form.data}
      onIssued={(created) => {
        markLinkUsed(linkId);
        setIssued(created);
      }}
      onGone={setGone}
    />
  );
}

function RevealChoice({
  linkId,
  detail,
  onIssued,
  onGone,
}: {
  linkId: string;
  detail: RevealForm;
  onIssued: (issued: Issued) => void;
  onGone: (kind: GoneKind) => void;
}) {
  const client = useApi();
  const ended = useSessionEnded();
  const [scopes, setScopes] = useState<Permission[]>(detail.scopes);
  const asked = detail.projects;
  const [selected, setSelected] = useState<string[]>(
    asked ?? detail.project_choices.map((p) => p.project_id),
  );
  const [allProjects, setAllProjects] = useState(asked === null);
  const askedExpiry = detail.expires_in_days ?? null;
  // P24.60 (OPS-03): start on the shorter of the asked lifetime and 90 days; the asked one stays offered
  const [expiry, setExpiry] = useState<ExpiryDays | null>(
    askedExpiry === null || askedExpiry > DEFAULT_EXPIRY_DAYS ? DEFAULT_EXPIRY_DAYS : askedExpiry,
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (scopes.length === 0) {
      setError("Keep at least one permission.");
      return;
    }
    if (!allProjects && selected.length === 0) {
      setError("Keep at least one project.");
      return;
    }
    setBusy(true);
    const {
      data,
      error: failure,
      response,
    } = await client.POST("/api/reveal/{link_id}", {
      params: { path: { link_id: linkId } },
      body: {
        scopes: detail.scopes.filter((s) => scopes.includes(s)),
        projects: allProjects ? null : selected,
        ...(expiry === null ? {} : { expires_in_days: expiry }),
      },
    });
    setBusy(false);
    if (data === undefined) {
      // the link died while the page was open, or the session ended: the shared single-use states
      if (response.status === 404) {
        onGone(goneKind(linkId, detail.expires_at));
        return;
      }
      if (response.status === 401) {
        ended();
        return;
      }
      setError(errorMessage(failure, "The token could not be created."));
      return;
    }
    onIssued(data);
  }

  return (
    <section
      className="mx-auto mt-8 w-full max-w-[560px] space-y-4"
      aria-labelledby="reveal-heading"
    >
      <h1 id="reveal-heading" className="text-xl font-semibold">
        Create agent token
      </h1>
      <p>
        Your agent asked for a token. You may remove permissions or projects or shorten its expiry;
        you cannot add any. The token is shown once on this page, never in your agent&apos;s chat.
      </p>
      {detail.setup_token ? (
        <p>
          Your agent asked with the setup token, so what you keep here is what the new token may do.
        </p>
      ) : null}
      <div
        className="space-y-1 rounded-md border border-border p-4"
        aria-label="Written by your agent"
      >
        <p className="text-sm font-medium">Token name (written by your agent)</p>
        <p className="break-words whitespace-pre-wrap">{detail.name}</p>
      </div>
      <div
        role="region"
        className="space-y-1 rounded-md border border-border p-4"
        aria-label="Table access"
      >
        <p className="text-sm font-medium">Tables the agent may query</p>
        <p className="break-words">
          {scopes.includes("read")
            ? tableAccessText(detail.tables, detail.user_level_tables)
            : NO_READ_TABLES}
        </p>
        <p className="text-sm text-muted-foreground">
          Set by the request; to change it, ask your agent for a new link.
        </p>
      </div>
      <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">What the agent may do</legend>
          {detail.scopes.map((scope) => (
            <label key={scope} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={scopes.includes(scope)}
                onChange={(event) => {
                  const on = event.target.checked;
                  setScopes((current) =>
                    on ? [...current, scope] : current.filter((s) => s !== scope),
                  );
                }}
              />
              {PERMISSION_NAMES[scope]}
            </label>
          ))}
        </fieldset>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Projects</legend>
          {asked === null ? (
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={allProjects}
                onChange={(event) => {
                  setAllProjects(event.target.checked);
                }}
              />
              All projects
            </label>
          ) : null}
          {allProjects ? null : (
            <ul className="space-y-1" aria-label="Projects this token may read">
              {detail.project_choices.map((project) => (
                <li key={project.project_id}>
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={selected.includes(project.project_id)}
                      onChange={(event) => {
                        const on = event.target.checked;
                        setSelected((current) =>
                          on
                            ? [...current, project.project_id]
                            : current.filter((p) => p !== project.project_id),
                        );
                      }}
                    />
                    {project.name}
                  </label>
                </li>
              ))}
            </ul>
          )}
        </fieldset>
        <p>{expiryAskedText(askedExpiry)}</p>
        <Field label="Expires" hint={EXPIRY_HINT}>
          {(fieldId, hintId) => (
            <NativeSelect
              id={fieldId}
              aria-describedby={hintId}
              value={expiryValue(expiry)}
              onChange={(event) => {
                setExpiry(expiryFromValue(event.target.value));
              }}
            >
              {expiryChoices(askedExpiry).map((choice) => (
                <NativeSelectOption key={choice.label} value={expiryValue(choice.days)}>
                  {choice.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          )}
        </Field>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <Button type="submit" disabled={busy}>
          Create and show the token
        </Button>
      </form>
    </section>
  );
}

function ShownOnce({ issued }: { issued: Issued }) {
  return (
    <section
      className="mx-auto mt-8 w-full max-w-[640px] space-y-4"
      aria-labelledby="shown-heading"
    >
      <h1 id="shown-heading" className="text-xl font-semibold">
        Copy this token now
      </h1>
      <p>
        It is shown only this once; MIA keeps only a fingerprint of it. Put it into your
        agent&apos;s configuration, never into the chat. Then go back to your agent.
      </p>
      <CopySnippet kind="secret" label="Your new token" text={issued.token} />
      {Object.entries(issued.snippets).map(([client, text]) => (
        <CopySnippet
          key={client}
          kind={client === "codex" || client === "cursor" ? "config" : "command"}
          label={SNIPPET_LABELS[client] ?? client}
          text={text}
        />
      ))}
    </section>
  );
}
