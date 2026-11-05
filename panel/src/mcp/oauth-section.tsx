// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useId, useState } from "react";

import type {
  OAuthClientInfo,
  OAuthGrantInfo,
  OAuthIssuedClient,
  OAuthSection,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { OAUTH_QUERY_KEY, useOAuthSection } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatUtc } from "@/connections/shared";
import { CopyBlock } from "@/mcp/token-flow";

const NAME_MAX = 100;
const MAX_REDIRECT_URIS = 10;
const TEXTAREA_CLASS =
  "w-full rounded-md border-2 border-input bg-card px-3 py-2 text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

function useSetSection() {
  const queryClient = useQueryClient();
  return (section: OAuthSection) => {
    queryClient.setQueryData(OAUTH_QUERY_KEY, section);
  };
}

/** Pre-register a client: name, redirect URIs (one per line), public or confidential. */
function ClientCreateForm({ onCreated }: { onCreated: (issued: OAuthIssuedClient) => void }) {
  const client = useApi();
  const [name, setName] = useState("");
  const [uris, setUris] = useState("");
  const [confidential, setConfidential] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const redirectUris = uris
      .split("\n")
      .map((u) => u.trim())
      .filter((u) => u !== "");
    if (name.trim() === "") {
      setError("Give the client a name, for example the agent it is for.");
      return;
    }
    if (redirectUris.length === 0 || redirectUris.length > MAX_REDIRECT_URIS) {
      setError(`Enter 1 to ${String(MAX_REDIRECT_URIS)} redirect URIs, one per line.`);
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/mcp/oauth/clients", {
      body: { name: name.trim(), redirect_uris: redirectUris, confidential },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The client could not be registered."));
      return;
    }
    onCreated(data);
  }

  return (
    <form className="space-y-4" onSubmit={(e) => void submit(e)} noValidate>
      <Field label="Client name">
        {(fieldId) => (
          <Input
            id={fieldId}
            maxLength={NAME_MAX}
            value={name}
            onChange={(e) => {
              setName(e.target.value);
            }}
          />
        )}
      </Field>
      <Field
        label="Redirect URIs"
        hint="One per line, exactly as the client sends them: https, or http on localhost."
      >
        {(fieldId, hintId) => (
          <textarea
            id={fieldId}
            aria-describedby={hintId}
            rows={3}
            className={TEXTAREA_CLASS}
            value={uris}
            onChange={(e) => {
              setUris(e.target.value);
            }}
          />
        )}
      </Field>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={confidential}
          onChange={(e) => {
            setConfidential(e.target.checked);
          }}
        />
        Confidential client: issue a client secret
      </label>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit" disabled={busy}>
        Register the client
      </Button>
    </form>
  );
}

/** The new client's ID and, for a confidential client, its secret: the only time the secret is shown. */
function IssuedClient({ issued }: { issued: OAuthIssuedClient }) {
  return (
    <div className="space-y-4">
      {issued.client_secret === null ? null : (
        <p role="note" className="rounded-md border border-border p-3 font-medium">
          Copy this client secret now. You cannot view it again after leaving this screen.
        </p>
      )}
      <CopyBlock label="Client ID" text={issued.client.client_id} />
      {issued.client_secret === null ? null : (
        <CopyBlock label="Client secret" text={issued.client_secret} />
      )}
    </div>
  );
}

function ClientRow({ item }: { item: OAuthClientInfo }) {
  const client = useApi();
  const setSection = useSetSection();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function revoke() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST(
      "/api/mcp/oauth/clients/{client_id}/revoke",
      { params: { path: { client_id: item.client_id } } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The client could not be revoked."));
      return;
    }
    setSection(data);
  }

  return (
    <li className="space-y-2 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{item.name}</p>
          <p className="text-sm break-all text-muted-foreground">
            {item.client_id} · {item.kind === "dynamic" ? "registered by DCR" : "pre-registered"} ·
            created {formatUtc(item.created_at)}
          </p>
        </div>
        {item.active ? (
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            aria-label={`Revoke client ${item.name}`}
            onClick={() => void revoke()}
          >
            Revoke
          </Button>
        ) : null}
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="font-medium">Status</dt>
        <dd>{item.revoked_at === null ? "Active" : `Revoked ${formatUtc(item.revoked_at)}`}</dd>
        <dt className="font-medium">Type</dt>
        <dd>{item.confidential ? "Confidential (client secret)" : "Public (PKCE only)"}</dd>
        <dt className="font-medium">Redirect URIs</dt>
        <dd className="break-all">{item.redirect_uris.join(", ")}</dd>
      </dl>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

function GrantRow({ grant, name }: { grant: OAuthGrantInfo; name: string }) {
  const client = useApi();
  const setSection = useSetSection();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function revoke() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/mcp/oauth/grants/{grant_id}/revoke", {
      params: { path: { grant_id: grant.grant_id } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The access could not be revoked."));
      return;
    }
    setSection(data);
  }

  return (
    <li className="space-y-1 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium break-all">{name}</p>
          <p className="text-sm text-muted-foreground">
            Permissions: {grant.scopes.join(", ")} · allowed {formatUtc(grant.created_at)}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          aria-label={`Revoke access for ${name}`}
          onClick={() => void revoke()}
        >
          Revoke
        </Button>
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

function DcrSwitch({ enabled }: { enabled: boolean }) {
  const client = useApi();
  const setSection = useSetSection();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function toggle(next: boolean) {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.PUT("/api/mcp/oauth/dcr", {
      body: { enabled: next },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The setting could not be saved."));
      return;
    }
    setSection(data);
  }

  return (
    <div className="space-y-1">
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={(e) => void toggle(e.target.checked)}
        />
        Allow apps to register themselves (advanced)
      </label>
      <p className="text-sm text-muted-foreground">
        Off by default. Turn it on only for a client that can neither publish a client metadata
        document nor be registered here; anyone can then register a client, but every client still
        needs your panel password to get access.
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/** The MCP tab's OAuth section (P10.02): registration paths, stored clients and live grants. */
export function OAuthClientsSection() {
  const id = useId();
  const section = useOAuthSection();
  const queryClient = useQueryClient();
  const [issued, setIssued] = useState<OAuthIssuedClient | null>(null);
  const data = section.data;
  const names = new Map((data?.clients ?? []).map((c) => [c.client_id, c.name]));
  return (
    <section className="space-y-4" aria-labelledby={`${id}-oauth`}>
      <h2 id={`${id}-oauth`} className="text-lg font-semibold">
        Remote clients (OAuth)
      </h2>
      <QueryFallback query={section} label="OAuth clients" />
      {data === undefined ? null : (
        <>
          <p className="text-sm text-muted-foreground">
            {data.issuer === null
              ? "OAuth is off: set a public HTTPS URL in Settings so claude.ai and ChatGPT can connect."
              : `OAuth is on at ${data.issuer}. A client that publishes a client metadata document needs no registration; you approve each connection with the panel password.`}
          </p>
          <section className="space-y-3" aria-labelledby={`${id}-register`}>
            <h3 id={`${id}-register`} className="font-semibold">
              Register a client
            </h3>
            {issued === null ? (
              <ClientCreateForm
                onCreated={(created) => {
                  setIssued(created);
                  void queryClient.invalidateQueries({ queryKey: OAUTH_QUERY_KEY });
                }}
              />
            ) : (
              <>
                <IssuedClient issued={issued} />
                <Button
                  variant="outline"
                  onClick={() => {
                    setIssued(null);
                  }}
                >
                  Done, hide the client details
                </Button>
              </>
            )}
          </section>
          <section className="space-y-2" aria-labelledby={`${id}-clients`}>
            <h3 id={`${id}-clients`} className="font-semibold">
              Registered clients ({data.clients.length})
            </h3>
            {data.clients.length === 0 ? (
              <p className="text-sm text-muted-foreground">No registered client.</p>
            ) : (
              <ul className="space-y-2" aria-label="Registered clients">
                {data.clients.map((item) => (
                  <ClientRow key={item.client_id} item={item} />
                ))}
              </ul>
            )}
          </section>
          <section className="space-y-2" aria-labelledby={`${id}-grants`}>
            <h3 id={`${id}-grants`} className="font-semibold">
              Connected clients ({data.grants.length})
            </h3>
            {data.grants.length === 0 ? (
              <p className="text-sm text-muted-foreground">No client has access.</p>
            ) : (
              <ul className="space-y-2" aria-label="Connected clients">
                {data.grants.map((grant) => (
                  <GrantRow
                    key={grant.grant_id}
                    grant={grant}
                    name={names.get(grant.client_id) ?? grant.client_id}
                  />
                ))}
              </ul>
            )}
          </section>
          <DcrSwitch enabled={data.dcr_enabled} />
        </>
      )}
    </section>
  );
}
