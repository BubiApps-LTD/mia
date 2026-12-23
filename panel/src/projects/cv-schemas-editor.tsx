// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type { AppInfo, CvEntry, CvSchemaInfo, ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { cvSchemasQueryKey, useCvSchemas } from "@/api/queries";
import { EmptyState, QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SELECT_CLASS } from "@/projects/shared";

const COARSE = ["low", "medium", "high"] as const;
type Coarse = (typeof COARSE)[number];

/**
 * Parses the entry lines of the add form: `window, fine value, coarse value, meaning` per line, the fine
 * or coarse value may be empty (`2, , medium, Second purchase`). Returns the entries or the first problem.
 */
function parseEntries(text: string): CvEntry[] | string {
  const entries: CvEntry[] = [];
  const lines = text.split("\n").filter((line) => line.trim() !== "");
  if (lines.length === 0) return "Enter at least one value, one per line.";
  for (const [index, line] of lines.entries()) {
    const where = `Line ${String(index + 1)}`;
    const parts = line.split(",");
    if (parts.length < 4) return `${where}: write window, fine value, coarse value, meaning.`;
    const [windowText = "", fineText = "", coarseText = "", ...rest] = parts.map((p) => p.trim());
    const meaning = rest.join(",").trim();
    const window = Number(windowText);
    if (window !== 1 && window !== 2 && window !== 3) return `${where}: the window is 1, 2 or 3.`;
    let fine: number | null = null;
    if (fineText !== "") {
      fine = Number(fineText);
      if (!Number.isInteger(fine) || fine < 0 || fine > 63)
        return `${where}: the fine value is a whole number from 0 to 63.`;
      if (window !== 1) return `${where}: a fine value exists only in window 1.`;
    }
    const coarse = coarseText.toLowerCase();
    if (coarse !== "" && !COARSE.includes(coarse as Coarse))
      return `${where}: the coarse value is low, medium or high.`;
    if (fine === null && coarse === "") return `${where}: enter a fine or a coarse value.`;
    if (meaning === "") return `${where}: say what the value means.`;
    entries.push({
      postback_window: window,
      fine_value: fine,
      coarse_value: coarse === "" ? null : (coarse as Coarse),
      meaning,
    });
  }
  return entries;
}

function entryLabel(entry: CvEntry): string {
  const values = [
    entry.fine_value === null || entry.fine_value === undefined
      ? null
      : `fine ${String(entry.fine_value)}`,
    entry.coarse_value === null || entry.coarse_value === undefined
      ? null
      : `coarse ${entry.coarse_value}`,
  ].filter((v) => v !== null);
  return `Window ${String(entry.postback_window)} · ${values.join(", ")}: ${entry.meaning}`;
}

/**
 * The SKAN conversion value schemas the user enters for the project's iOS apps (P6.11): what each fine or
 * coarse value meant from a start day on. Versions of one app follow each other; the agent reads them in
 * hist.conversion_value_schemas.
 */
export function CvSchemasEditor({ detail }: { detail: ProjectDetail }) {
  const projectId = detail.project.project_id;
  const schemas = useCvSchemas(projectId);
  const iosApps = detail.project.apps.filter((app) => app.platform === "ios");
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        Define your iOS apps&apos; SKAdNetwork conversion values if no connected source provides
        them. Each definition applies from its start date until the next definition starts.
      </p>
      <QueryFallback query={schemas} label="conversion value schemas" />
      {schemas.data === undefined ? null : (
        <SchemaList projectId={projectId} apps={iosApps} schemas={schemas.data} />
      )}
      {iosApps.length === 0 ? (
        <p className="text-muted-foreground">Add an iOS app on the Apps tab first.</p>
      ) : (
        <AddSchemaForm projectId={projectId} apps={iosApps} />
      )}
    </div>
  );
}

function useSchemasUpdate(projectId: string) {
  const queryClient = useQueryClient();
  return (schemas: CvSchemaInfo[]) => {
    queryClient.setQueryData(cvSchemasQueryKey(projectId), schemas);
  };
}

function SchemaList({
  projectId,
  apps,
  schemas,
}: {
  projectId: string;
  apps: AppInfo[];
  schemas: CvSchemaInfo[];
}) {
  const client = useApi();
  const update = useSchemasUpdate(projectId);
  const [error, setError] = useState<string | null>(null);
  const names = new Map(apps.map((app) => [app.app_id, app.name]));

  async function remove(schema: CvSchemaInfo) {
    setError(null);
    const { data, error: failure } = await client.DELETE(
      "/api/projects/{project_id}/cv-schemas/{schema_id}",
      { params: { path: { project_id: projectId, schema_id: schema.schema_id } } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The schema could not be removed."));
      return;
    }
    update(data);
  }

  if (schemas.length === 0) {
    return (
      <EmptyState
        compact
        title="No schemas yet"
        ask="Ask your agent to read your app's conversion value code and draft the schema."
        steps={["Or enter one yourself with the form below."]}
      >
        A schema says what each SKAdNetwork conversion value of this app means.
      </EmptyState>
    );
  }
  return (
    <>
      <ul
        className="divide-y divide-border rounded-md border border-border"
        aria-label="Conversion value schemas"
      >
        {schemas.map((schema) => {
          const app = names.get(schema.app_id) ?? schema.app_id;
          const span = `from ${schema.valid_from.slice(0, 10)}${
            schema.valid_to === null ? "" : ` until ${schema.valid_to.slice(0, 10)}`
          }`;
          return (
            <li key={schema.schema_id} className="space-y-2 p-3">
              <div className="flex items-center justify-between gap-4">
                <p className="font-medium">
                  {app} <span className="text-muted-foreground">· {span}</span>
                  {schema.note === null ? null : (
                    <span className="text-muted-foreground"> · {schema.note}</span>
                  )}
                </p>
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Remove schema for ${app} ${span}`}
                  onClick={() => void remove(schema)}
                >
                  Remove
                </Button>
              </div>
              <ul className="list-disc pl-6 text-sm">
                {schema.entries.map((entry) => (
                  <li key={entryLabel(entry)}>{entryLabel(entry)}</li>
                ))}
              </ul>
            </li>
          );
        })}
      </ul>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </>
  );
}

function AddSchemaForm({ projectId, apps }: { projectId: string; apps: AppInfo[] }) {
  const client = useApi();
  const update = useSchemasUpdate(projectId);
  const [appId, setAppId] = useState(apps[0]?.app_id ?? "");
  const [start, setStart] = useState("");
  const [note, setNote] = useState("");
  const [lines, setLines] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start)) {
      setError("Enter the first day the schema applies to.");
      return;
    }
    const entries = parseEntries(lines);
    if (typeof entries === "string") {
      setError(entries);
      return;
    }
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/cv-schemas", {
      params: { path: { project_id: projectId } },
      body: {
        app_id: appId,
        valid_from: start,
        note: note.trim() === "" ? null : note.trim(),
        entries,
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The schema could not be saved."));
      return;
    }
    setLines("");
    setNote("");
    update(data);
  }

  return (
    <form
      className="space-y-3 rounded-md border border-border p-4"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label="Enter a conversion value schema"
    >
      <h3 className="font-semibold">Enter a conversion value schema</h3>
      <Field label="iOS app">
        {(id) => (
          <select
            id={id}
            className={SELECT_CLASS}
            value={appId}
            onChange={(event) => {
              setAppId(event.target.value);
            }}
          >
            {apps.map((app) => (
              <option key={app.app_id} value={app.app_id}>
                {app.name} ({app.bundle_id})
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Start date" hint="First day the app used this schema (UTC).">
        {(id, hintId) => (
          <Input
            id={id}
            type="date"
            aria-describedby={hintId}
            value={start}
            onChange={(event) => {
              setStart(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Note" hint="Optional, for example the app version that shipped it.">
        {(id, hintId) => (
          <Input
            id={id}
            aria-describedby={hintId}
            value={note}
            onChange={(event) => {
              setNote(event.target.value);
            }}
          />
        )}
      </Field>
      <Field
        label="Values"
        hint="One per line: window, fine value, coarse value, meaning. Example: 1, 24, high, Purchase 0.99-4.99. Leave the fine or coarse value empty when it has none."
      >
        {(id, hintId) => (
          <textarea
            id={id}
            aria-describedby={hintId}
            rows={6}
            spellCheck={false}
            className="flex w-full rounded-md border-2 border-input bg-card px-3 py-2 font-mono text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            value={lines}
            onChange={(event) => {
              setLines(event.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit">Save schema</Button>
    </form>
  );
}
