// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, useState } from "react";

import type { ConnectionDetail, StreamInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useConnection } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { expiryText, formatUtc, useConnectionUpdate } from "@/connections/shared";
import { SELECTOR_LABELS } from "@/projects/shared";

export function ConnectionPage({ connectionId }: { connectionId: string }) {
  const connection = useConnection(connectionId);
  if (connection.isError) {
    return (
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold">Connection</h1>
        <ErrorText>{connection.error.message}</ErrorText>
        <Link to="/connections" className="underline">
          All connections
        </Link>
      </section>
    );
  }
  if (connection.data === undefined) return <p>Loading the connection…</p>;
  return <ConnectionView detail={connection.data} />;
}

function ConnectionView({ detail }: { detail: ConnectionDetail }) {
  const c = detail.connection;
  return (
    <section className="space-y-8">
      <nav aria-label="Breadcrumb" className="text-sm">
        <Link to="/connections" className="underline">
          All connections
        </Link>
      </nav>
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">{c.display_name}</h1>
        <p className="text-muted-foreground">
          {c.source} · {c.level === "account" ? "account-level" : "project-level"} · status{" "}
          {c.status}
        </p>
        <p>Token expiry: {expiryText(c.expires_at)}</p>
      </header>
      <ProjectsSection detail={detail} />
      <CredentialSection detail={detail} key={`cred-${c.connection_id}`} />
      {c.writes_available && detail.connector_available ? (
        <WritesSection detail={detail} key={`writes-${c.connection_id}`} />
      ) : null}
      <StreamsSection detail={detail} />
      <ErrorsSection detail={detail} />
    </section>
  );
}

function ProjectsSection({ detail }: { detail: ConnectionDetail }) {
  return (
    <section className="space-y-2" aria-labelledby="connection-projects">
      <h2 id="connection-projects" className="text-lg font-semibold">
        Projects
      </h2>
      {detail.bindings.length === 0 ? (
        <p className="text-muted-foreground">
          No part of this connection is bound to a project yet. Bind it from a project&apos;s
          Sources tab.
        </p>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Parts of this connection and their projects</caption>
          <thead>
            <tr className="border-b border-border">
              <th scope="col" className="py-2">
                Project
              </th>
              <th scope="col">Part</th>
              <th scope="col">ID</th>
              <th scope="col">Assigned</th>
            </tr>
          </thead>
          <tbody>
            {detail.bindings.map((b) => (
              <tr
                key={`${b.project_id}/${b.selector_type}/${b.selector_value}`}
                className="border-b border-border"
              >
                <td className="py-2">
                  <Link
                    to="/projects/$projectId"
                    params={{ projectId: b.project_id }}
                    className="underline"
                  >
                    {b.project_name}
                  </Link>
                </td>
                <td>
                  {b.selector_type in SELECTOR_LABELS
                    ? SELECTOR_LABELS[b.selector_type as keyof typeof SELECTOR_LABELS]
                    : b.selector_type}
                </td>
                <td className="font-mono">{b.selector_value}</td>
                <td>{b.method === "auto" ? "Automatic" : "By you"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** The credential is never shown (U-08): the page says whether one is saved and offers to replace it. */
function CredentialSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const c = detail.connection;
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const missing = detail.credential_fields.filter(
      (f) => f.required && (values[f.name] ?? "").trim() === "",
    );
    if (missing.length > 0) {
      setError(`Fill in: ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.PUT(
      "/api/connections/{connection_id}/credential",
      { params: { path: { connection_id: c.connection_id } }, body: { values } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The credential could not be replaced."));
      return;
    }
    setValues({});
    setOpen(false);
    setNotice("The credential was replaced. It will not be shown again.");
    update(data);
  }

  return (
    <section className="space-y-2" aria-labelledby="connection-credential">
      <h2 id="connection-credential" className="text-lg font-semibold">
        Credential
      </h2>
      <p>
        {c.credential_set
          ? "A credential is saved. It is never shown again; you can only replace it."
          : "No credential is saved for this connection."}
      </p>
      {notice === null ? null : (
        <p role="status" className="text-sm">
          {notice}
        </p>
      )}
      {detail.user_oauth && c.credential_set ? (
        <SignInSection connectionId={c.connection_id} source={c.source} />
      ) : null}
      {!detail.connector_available ? (
        <p className="text-sm text-muted-foreground">
          The connector for {c.source} has not shipped yet; its credential form arrives with it.
        </p>
      ) : open ? (
        <form
          className="space-y-3 rounded-md border border-border p-4"
          onSubmit={(event) => void submit(event)}
          noValidate
          aria-label="Replace the credential"
        >
          {detail.credential_fields.map((f) => (
            <Field
              key={f.name}
              label={f.required ? f.title : `${f.title} (optional)`}
              {...(f.description === null ? {} : { hint: f.description })}
            >
              {(id, hintId) => (
                <Input
                  id={id}
                  type="password"
                  aria-describedby={hintId}
                  autoComplete="off"
                  spellCheck={false}
                  value={values[f.name] ?? ""}
                  onChange={(event) => {
                    setValues({ ...values, [f.name]: event.target.value });
                  }}
                />
              )}
            </Field>
          ))}
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <div className="flex gap-2">
            <Button type="submit">Save the new credential</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setOpen(false);
                setValues({});
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <Button
          variant="outline"
          onClick={() => {
            setOpen(true);
            setNotice(null);
          }}
        >
          {c.credential_set ? "Change the credential" : "Add a credential"}
        </Button>
      )}
    </section>
  );
}

/** Who a user-OAuth source signs in with; Google unless named here (TikTok Ads since P6.04). */
const SIGN_IN_PROVIDERS: Record<string, string> = { tiktok_ads: "TikTok" };

/** User-OAuth sources (Google Ads, TikTok Ads): the token comes from a browser sign-in, never from a form. */
function SignInSection({ connectionId, source }: { connectionId: string; source: string }) {
  const provider = SIGN_IN_PROVIDERS[source] ?? "Google";
  const client = useApi();
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/oauth/start",
      {
        params: { path: { connection_id: connectionId } },
        body: { redirect_uri: `${window.location.origin}/oauth/callback`, purpose: "read" },
      },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    window.location.assign(data.authorization_url);
  }

  return (
    <div className="space-y-2 rounded-md border border-border p-4">
      <p className="text-sm">
        This source reads with your own OAuth client. Sign in with a {provider} user that can read
        the account; MIA keeps the token sealed and never shows it.
      </p>
      <Button onClick={() => void start()}>Sign in with {provider}</Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/**
 * "Enable writes" (D-13): reading and writing use separate credentials. The write credential is asked for
 * only here, tested by MIA before it is saved, and never shown again (U-08). An OAuth source signs in a
 * second time for writing instead of a form.
 */
function WritesSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const c = detail.connection;
  const provider = SIGN_IN_PROVIDERS[c.source] ?? "Google";
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const path = { params: { path: { connection_id: c.connection_id } } };

  async function enable(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const missing = detail.credential_fields.filter(
      (f) => f.required && (values[f.name] ?? "").trim() === "",
    );
    if (missing.length > 0) {
      setError(`Fill in: ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.PUT("/api/connections/{connection_id}/writes", {
      ...path,
      body: { values },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "Writes could not be enabled."));
      return;
    }
    setValues({});
    setOpen(false);
    setNotice("Writes are enabled. The write credential will not be shown again.");
    update(data);
  }

  async function disable() {
    setError(null);
    setNotice(null);
    const { data, error: failure } = await client.DELETE(
      "/api/connections/{connection_id}/writes",
      path,
    );
    if (data === undefined) {
      setError(errorMessage(failure, "Writes could not be disabled."));
      return;
    }
    setNotice("Writes are disabled. The write credential was deleted.");
    update(data);
  }

  async function signIn() {
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/oauth/start",
      {
        ...path,
        body: { redirect_uri: `${window.location.origin}/oauth/callback`, purpose: "write" },
      },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    window.location.assign(data.authorization_url);
  }

  return (
    <section className="space-y-2" aria-labelledby="connection-writes">
      <h2 id="connection-writes" className="text-lg font-semibold">
        Writes
      </h2>
      <p>
        {c.writes_enabled
          ? "Writes are enabled: a separate write credential is saved. Every change still needs your approval on the Actions page."
          : "This connection is read-only. MIA asks for a credential that can change the ad account only when you enable writes here; reading keeps its own credential."}
      </p>
      {notice === null ? null : (
        <p role="status" className="text-sm">
          {notice}
        </p>
      )}
      {c.writes_enabled ? (
        <Button variant="outline" onClick={() => void disable()}>
          Disable writes
        </Button>
      ) : detail.user_oauth ? (
        c.credential_set ? (
          <div className="space-y-2 rounded-md border border-border p-4">
            <p className="text-sm">
              Sign in with a {provider} user that may change this account. The token is kept apart
              from the read token, sealed and never shown.
            </p>
            <Button onClick={() => void signIn()}>Sign in with {provider} for writing</Button>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">
            Save the OAuth client of this connection first.
          </p>
        )
      ) : open ? (
        <form
          className="space-y-3 rounded-md border border-border p-4"
          onSubmit={(event) => void enable(event)}
          noValidate
          aria-label="Enable writes"
        >
          <p className="text-sm">
            Enter a token or key with the write role (for example Meta ads_management or the Apple
            Ads API Read &amp; Write role). MIA tests it before saving it.
          </p>
          {detail.credential_fields.map((f) => (
            <Field
              key={f.name}
              label={`Write: ${f.required ? f.title : `${f.title} (optional)`}`}
              {...(f.description === null ? {} : { hint: f.description })}
            >
              {(id, hintId) => (
                <Input
                  id={id}
                  type="password"
                  aria-describedby={hintId}
                  autoComplete="off"
                  spellCheck={false}
                  value={values[f.name] ?? ""}
                  onChange={(event) => {
                    setValues({ ...values, [f.name]: event.target.value });
                  }}
                />
              )}
            </Field>
          ))}
          <div className="flex gap-2">
            <Button type="submit">Test and enable writes</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setOpen(false);
                setValues({});
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <Button
          variant="outline"
          onClick={() => {
            setOpen(true);
            setNotice(null);
          }}
        >
          Enable writes
        </Button>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

function StreamsSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const [error, setError] = useState<string | null>(null);
  const connectionId = detail.connection.connection_id;

  async function change(stream: string, body: { enabled?: boolean; every?: string | null }) {
    setError(null);
    const { data, error: failure } = await client.PATCH(
      "/api/connections/{connection_id}/streams/{stream}",
      { params: { path: { connection_id: connectionId, stream } }, body },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The stream could not be changed."));
      return false;
    }
    update(data);
    return true;
  }

  return (
    <section className="space-y-2" aria-labelledby="connection-streams">
      <h2 id="connection-streams" className="text-lg font-semibold">
        Streams
      </h2>
      {detail.streams.length === 0 ? (
        <p className="text-muted-foreground">
          {detail.connector_available
            ? "The connector declares no stream."
            : "No stream yet: the connector for this source has not shipped."}
        </p>
      ) : (
        <ul className="space-y-3" aria-label="Streams">
          {detail.streams.map((s) => (
            <StreamRow key={s.name} stream={s} onChange={change} />
          ))}
        </ul>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

function StreamRow({
  stream,
  onChange,
}: {
  stream: StreamInfo;
  onChange: (
    stream: string,
    body: { enabled?: boolean; every?: string | null },
  ) => Promise<boolean>;
}) {
  const [every, setEvery] = useState(stream.every);
  const b = stream.backfill;
  return (
    <li className="space-y-2 rounded-md border border-border p-4">
      <h3 className="font-mono font-semibold">{stream.name}</h3>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={stream.enabled}
          onChange={(event) => {
            void onChange(stream.name, { enabled: event.target.checked });
          }}
        />
        Pull this stream
      </label>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Schedule</dt>
        <dd>
          every {stream.every}
          {stream.overridden ? ` (the connector plans every ${stream.declared_every})` : ""}
        </dd>
        <dt className="text-muted-foreground">Restatement window</dt>
        <dd>re-reads the last {String(stream.restatement_days)} days on every pull</dd>
        <dt className="text-muted-foreground">History depth</dt>
        <dd>
          {String(stream.backfill_depth_days)} days
          {stream.retention_window_days === null
            ? ""
            : `; the source keeps ${String(stream.retention_window_days)} days`}
        </dd>
        <dt className="text-muted-foreground">Backfill</dt>
        <dd>
          {b.total === 0 ? (
            "not started"
          ) : (
            <>
              <progress
                className="mr-2 align-middle"
                max={b.total}
                value={b.done}
                aria-label={`Backfill of ${stream.name}`}
              />
              {`${String(b.done)} of ${String(b.total)} windows done`}
              {b.failed > 0 ? `, ${String(b.failed)} failed` : ""}
            </>
          )}
        </dd>
        <dt className="text-muted-foreground">Last success</dt>
        <dd>{stream.last_success_at === null ? "never" : formatUtc(stream.last_success_at)}</dd>
      </dl>
      <form
        className="flex flex-wrap items-end gap-2"
        aria-label={`Schedule of ${stream.name}`}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void onChange(stream.name, { every: every.trim() });
        }}
      >
        <Field
          label="Pull every"
          hint={`For example 12h or 1d; not more often than ${stream.declared_every}.`}
        >
          {(id, hintId) => (
            <Input
              id={id}
              className="w-32"
              aria-describedby={hintId}
              value={every}
              onChange={(event) => {
                setEvery(event.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit" variant="outline">
          Save the schedule
        </Button>
        {stream.overridden ? (
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              void onChange(stream.name, { every: null }).then((ok) => {
                if (ok) setEvery(stream.declared_every);
              });
            }}
          >
            Use the connector&apos;s schedule
          </Button>
        ) : null}
      </form>
    </li>
  );
}

function ErrorsSection({ detail }: { detail: ConnectionDetail }) {
  return (
    <section className="space-y-2" aria-labelledby="connection-errors">
      <h2 id="connection-errors" className="text-lg font-semibold">
        Recent errors
      </h2>
      {detail.errors.length === 0 ? (
        <p className="text-muted-foreground">No failed pull.</p>
      ) : (
        <ul className="space-y-2 text-sm" aria-label="Recent errors">
          {detail.errors.map((e, index) => (
            <li
              key={`${e.stream}/${String(index)}`}
              className="rounded-md border border-border p-3"
            >
              <p className="font-medium">
                {e.stream} · {e.kind}
                {e.window_start === null ? "" : ` · ${e.window_start} to ${e.window_end ?? "…"}`}
                {e.failed_at === null ? "" : ` · ${formatUtc(e.failed_at)}`}
              </p>
              <p className="font-mono break-words">{e.error}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
