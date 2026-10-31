// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useId, useState } from "react";

import type {
  CardError,
  ConnectionTestResult,
  CredentialField,
  DiscoveredPartInfo,
  SourceCard,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { CONNECTIONS_QUERY_KEY, SOURCES_QUERY_KEY, useSourceCards } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SELECT_CLASS, SELECTOR_LABELS, useProjectUpdate } from "@/projects/shared";
import { CARD_CATEGORIES } from "@/sources/shared";

const NEW_CONNECTION = "";

/**
 * Every shipped source as a card, grouped in category order: the guide to the official console, the
 * credential form generated from the connector's schema, the connection test and discovery (J-02).
 */
export function SourceCards({ projectId }: { projectId: string }) {
  const cards = useSourceCards(projectId);
  if (cards.isError) return <ErrorText>{cards.error.message}</ErrorText>;
  if (cards.data === undefined) return <p>Loading the sources…</p>;
  const all = cards.data;
  return (
    <ol className="space-y-6" aria-label="Source categories">
      {CARD_CATEGORIES.map((category) => {
        const inCategory = all.filter((card) => card.category === category.id);
        return (
          <li key={category.id} className="space-y-3">
            <h2 className="text-lg font-semibold">{category.label}</h2>
            {inCategory.length === 0 ? (
              <p className="text-sm text-muted-foreground">No connector in this build yet.</p>
            ) : (
              inCategory.map((card) => (
                <SourceCardView key={card.source} card={card} projectId={projectId} />
              ))
            )}
          </li>
        );
      })}
    </ol>
  );
}

function useSourcesRefresh() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: SOURCES_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
  };
}

export function SourceCardView({ card, projectId }: { card: SourceCard; projectId: string }) {
  const headingId = useId();
  const [connectionId, setConnectionId] = useState<string>(
    card.connections[0]?.connection_id ?? NEW_CONNECTION,
  );
  const account = card.connection_level === "account";
  return (
    <article aria-labelledby={headingId} className="space-y-4 rounded-md border border-border p-4">
      <header className="space-y-1">
        <h3 id={headingId} className="text-base font-semibold">
          {card.display_name}
        </h3>
        <p className="text-sm text-muted-foreground">
          {account
            ? "Account-level: connected once, then the part that belongs to this project is marked."
            : "Project-level: this project's own key."}
        </p>
      </header>
      {card.notice === null ? null : (
        <p className="rounded-md border border-border bg-muted p-3 text-sm">
          <strong>Before you start:</strong> {card.notice}
        </p>
      )}
      <Guide card={card} />
      {card.connections.length === 0 ? null : (
        <Field label="Connection">
          {(id) => (
            <select
              id={id}
              className={SELECT_CLASS}
              value={connectionId}
              onChange={(event) => {
                setConnectionId(event.target.value);
              }}
            >
              {card.connections.map((c) => (
                <option key={c.connection_id} value={c.connection_id}>
                  {c.display_name}
                  {c.credential_set ? "" : " (no credential)"}
                </option>
              ))}
              <option value={NEW_CONNECTION}>New connection</option>
            </select>
          )}
        </Field>
      )}
      {connectionId === NEW_CONNECTION ? (
        <CredentialForm card={card} projectId={projectId} onCreated={setConnectionId} />
      ) : (
        <ConnectionChecks
          key={connectionId}
          card={card}
          connectionId={connectionId}
          projectId={projectId}
        />
      )}
    </article>
  );
}

function Guide({ card }: { card: SourceCard }) {
  return (
    <section className="space-y-2" aria-label={`How to get the ${card.display_name} credential`}>
      <h4 className="font-medium">Get the credential</h4>
      {card.guide.length === 0 ? null : (
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          {card.guide.map((step, index) => (
            <li key={index}>
              {step.text}{" "}
              {step.url === null ? null : (
                <a href={step.url} target="_blank" rel="noreferrer noopener" className="underline">
                  Open the console<span className="sr-only"> for step {String(index + 1)}</span>
                </a>
              )}
            </li>
          ))}
        </ol>
      )}
      <p className="text-sm">
        {card.guides.map((url, index) => (
          <a
            key={url}
            href={url}
            target="_blank"
            rel="noreferrer noopener"
            className="mr-3 underline"
          >
            Official setup guide{card.guides.length > 1 ? ` ${String(index + 1)}` : ""}
          </a>
        ))}
      </p>
    </section>
  );
}

function CredentialInput({
  field,
  id,
  hintId,
  value,
  onChange,
}: {
  field: CredentialField;
  id: string;
  hintId: string | undefined;
  value: string;
  onChange: (value: string) => void;
}) {
  if (field.options !== null) {
    return (
      <select
        id={id}
        aria-describedby={hintId}
        className={SELECT_CLASS}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        <option value="">Choose…</option>
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  if (field.multiline) {
    return (
      <textarea
        id={id}
        aria-describedby={hintId}
        rows={5}
        autoComplete="off"
        spellCheck={false}
        className="flex w-full rounded-md border border-border bg-background px-3 py-2 font-mono text-xs focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    );
  }
  return (
    <Input
      id={id}
      type={field.secret ? "password" : "text"}
      aria-describedby={hintId}
      autoComplete="off"
      spellCheck={false}
      value={value}
      onChange={(event) => {
        onChange(event.target.value);
      }}
    />
  );
}

/** The form generated from the connector's credential schema; the values are never shown again (U-08). */
function CredentialForm({
  card,
  projectId,
  onCreated,
}: {
  card: SourceCard;
  projectId: string;
  onCreated: (connectionId: string) => void;
}) {
  const client = useApi();
  const refresh = useSourcesRefresh();
  const [name, setName] = useState(card.display_name);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const missing = card.credential_fields.filter(
      (f) => f.required && (values[f.name] ?? "").trim() === "",
    );
    const empty = [
      ...(name.trim() === "" ? ["Connection name"] : []),
      ...missing.map((f) => f.title),
    ];
    if (empty.length > 0) {
      setError(`Fill in: ${empty.join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.POST("/api/sources/{source}/connections", {
      params: { path: { source: card.source } },
      body: {
        display_name: name.trim(),
        values,
        ...(card.connection_level === "project" ? { project_id: projectId } : {}),
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The connection could not be saved."));
      return;
    }
    setValues({});
    onCreated(data.connection.connection_id);
    refresh();
  }

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label={`Connect ${card.display_name}`}
    >
      <Field label="Connection name" hint="How the panel and your agent refer to this connection.">
        {(id, hintId) => (
          <Input
            id={id}
            aria-describedby={hintId}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        )}
      </Field>
      {card.credential_fields.map((f) => (
        <Field
          key={f.name}
          label={f.required ? f.title : `${f.title} (optional)`}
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
      <p className="text-sm text-muted-foreground">
        The credential is stored encrypted and never shown again; you can only replace it.
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit">Save the connection</Button>
    </form>
  );
}

function FailureText({ error }: { error: CardError }) {
  return (
    <div role="alert" className="space-y-1 text-sm">
      <p className="font-medium text-destructive">{error.reason}</p>
      {error.fix_url === null ? null : (
        <a href={error.fix_url} target="_blank" rel="noreferrer noopener" className="underline">
          How to fix this
        </a>
      )}
    </div>
  );
}

/** Test, discovery and marking the project's parts for a saved connection. */
function ConnectionChecks({
  card,
  connectionId,
  projectId,
}: {
  card: SourceCard;
  connectionId: string;
  projectId: string;
}) {
  const client = useApi();
  const refresh = useSourcesRefresh();
  const updateProject = useProjectUpdate();
  const [test, setTest] = useState<ConnectionTestResult | null>(null);
  const [parts, setParts] = useState<DiscoveredPartInfo[] | null>(null);
  const [discoveryError, setDiscoveryError] = useState<CardError | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function runTest() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/connections/{connection_id}/test", {
      params: { path: { connection_id: connectionId } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The connection could not be tested."));
      return;
    }
    setTest(data);
    refresh();
  }

  async function discover() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/discover",
      { params: { path: { connection_id: connectionId } } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "Discovery could not run."));
      return;
    }
    setParts(data.ok ? data.parts : null);
    setDiscoveryError(data.error);
  }

  async function mark(part: DiscoveredPartInfo) {
    setError(null);
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/bindings", {
      params: { path: { project_id: projectId } },
      body: {
        connection_id: connectionId,
        selector_type: part.selector_type as keyof typeof SELECTOR_LABELS,
        selector_value: part.selector_value,
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The part could not be marked for this project."));
      return;
    }
    updateProject(data);
    setParts(
      (parts ?? []).map((p) =>
        p === part ? { ...p, project_id: projectId, project_name: data.project.name } : p,
      ),
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" disabled={busy} onClick={() => void runTest()}>
          Test the connection
        </Button>
        <Button variant="outline" disabled={busy} onClick={() => void discover()}>
          Discover accounts and apps
        </Button>
      </div>
      {test === null ? null : test.ok ? (
        <p role="status" className="text-sm">
          Connection works. {test.message}
        </p>
      ) : test.error === null ? null : (
        <FailureText error={test.error} />
      )}
      {discoveryError === null ? null : <FailureText error={discoveryError} />}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {parts === null ? null : parts.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {card.display_name} shows nothing to this credential yet.
        </p>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">What the {card.display_name} credential sees</caption>
          <thead>
            <tr className="border-b border-border">
              <th scope="col" className="py-2">
                Name
              </th>
              <th scope="col">Part</th>
              <th scope="col">ID</th>
              <th scope="col">Project</th>
            </tr>
          </thead>
          <tbody>
            {parts.map((part) => (
              <tr
                key={`${part.selector_type}/${part.selector_value}`}
                className="border-b border-border"
              >
                <td className="py-2">{part.label}</td>
                <td>
                  {part.selector_type in SELECTOR_LABELS
                    ? SELECTOR_LABELS[part.selector_type as keyof typeof SELECTOR_LABELS]
                    : part.selector_type}
                </td>
                <td className="font-mono">{part.selector_value}</td>
                <td>
                  {part.project_id === projectId ? (
                    "This project"
                  ) : part.project_id !== null ? (
                    (part.project_name ?? part.project_id)
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Mark ${part.label} for this project`}
                      onClick={() => void mark(part)}
                    >
                      Mark for this project
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
