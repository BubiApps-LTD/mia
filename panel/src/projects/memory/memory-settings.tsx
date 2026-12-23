// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useId, useState } from "react";

import type { MemorySettingsView } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { renderMarkdown } from "@/projects/memory/markdown";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

// P19.05 (docs/panel/panel.md#settings-tab): the project Settings tab's Memory card. Memory on or off and the
// support e-mail agents can also set (`memory_settings_set`); "Review every agent write" stays with the
// owner here (panel-only, ADR-0052). The limits are MIA's constants, shown read-only, with the rules page
// agents read (`mia://memory/rules`).

function settingsKey(projectId: string) {
  return [...memoryQueryKey(projectId), "settings"] as const;
}

function useMemorySettings(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: settingsKey(projectId),
    queryFn: async (): Promise<MemorySettingsView> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/memory/settings", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The memory settings are not available."));
      return data;
    },
  });
}

export function MemorySettingsCard({ projectId }: { projectId: string }) {
  const id = useId();
  const query = useMemorySettings(projectId);
  const data = query.data;
  return (
    <section className="max-w-xl space-y-4" aria-labelledby={`${id}-memory`}>
      <h2 id={`${id}-memory`} className="text-lg font-semibold">
        Memory
      </h2>
      <QueryFallback query={query} label="Memory settings" />
      {data === undefined ? null : <MemorySettingsForm projectId={projectId} settings={data} />}
    </section>
  );
}

function MemorySettingsForm({
  projectId,
  settings,
}: {
  projectId: string;
  settings: MemorySettingsView;
}) {
  const id = useId();
  const client = useApi();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState(settings.support_email ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const path = { project_id: projectId };

  function show(next: MemorySettingsView) {
    queryClient.setQueryData(settingsKey(projectId), next);
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId), exact: true });
  }

  async function setEnabled(enabled: boolean) {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.PATCH(
      "/api/projects/{project_id}/memory/settings",
      { params: { path }, body: { enabled } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The setting could not be saved."));
      return;
    }
    show(data);
  }

  async function setReview(review: boolean) {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.PUT(
      "/api/projects/{project_id}/memory/settings/review",
      { params: { path }, body: { review_every_write: review } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The setting could not be saved."));
      return;
    }
    show(data);
  }

  async function saveEmail(event: SyntheticEvent) {
    event.preventDefault();
    setEmailError(null);
    setSaved(false);
    setBusy(true);
    const { data, error: failure } = await client.PATCH(
      "/api/projects/{project_id}/memory/settings",
      { params: { path }, body: { support_email: email.trim() === "" ? null : email } },
    );
    setBusy(false);
    if (data === undefined) {
      setEmailError(errorMessage(failure, "The e-mail could not be saved."));
      return;
    }
    setEmail(data.support_email ?? "");
    setSaved(true);
    show(data);
  }

  return (
    <div className="space-y-5">
      <div className="space-y-1">
        <div className="flex items-center gap-3">
          <Switch
            id={`${id}-enabled`}
            checked={settings.enabled}
            disabled={busy}
            onCheckedChange={(next) => void setEnabled(next)}
            aria-describedby={`${id}-enabled-hint`}
          />
          <label htmlFor={`${id}-enabled`} className="text-sm font-medium">
            Project memory
          </label>
        </div>
        <p id={`${id}-enabled-hint`} className="text-sm text-muted-foreground">
          {settings.enabled
            ? "On: agents get the brief with the project overview and can read and write notes."
            : "Memory is off: agents get no brief and the memory tools refuse this project. Your notes are kept."}
        </p>
      </div>

      <div className="space-y-1">
        <div className="flex items-center gap-3">
          <Switch
            id={`${id}-review`}
            checked={settings.review_every_write}
            disabled={busy}
            onCheckedChange={(next) => void setReview(next)}
            aria-describedby={`${id}-review-hint`}
          />
          <label htmlFor={`${id}-review`} className="text-sm font-medium">
            Review every agent write
          </label>
        </div>
        <p id={`${id}-review-hint`} className="text-sm text-muted-foreground">
          On: each note an agent writes or changes waits in the Memory tab until you decide. Off:
          only changes to notes you confirmed, decisions and conventions wait. Only you can change
          this, here.
        </p>
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}

      <form className="space-y-2" onSubmit={(event) => void saveEmail(event)} noValidate>
        <Field
          label="Support e-mail allowed in notes (optional)"
          hint="Notes refuse e-mail addresses as personal data; this one address is allowed."
        >
          {(fieldId, hintId) => (
            <Input
              id={fieldId}
              type="email"
              autoComplete="off"
              aria-describedby={hintId}
              aria-invalid={emailError !== null}
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
                setSaved(false);
              }}
            />
          )}
        </Field>
        {emailError === null ? null : <ErrorText>{emailError}</ErrorText>}
        {saved ? <p role="status">Saved.</p> : null}
        <Button type="submit" variant="outline" disabled={busy}>
          Save e-mail
        </Button>
      </form>

      <div className="space-y-2">
        <h3 className="text-base font-semibold">Limits</h3>
        <p className="text-sm text-muted-foreground">
          MIA refuses any write, yours or an agent&apos;s, that would pass these limits.
        </p>
        <Table className="w-full text-sm">
          <TableCaption className="sr-only">Memory limits</TableCaption>
          <TableHeader>
            <TableRow className="border-b border-border text-left">
              <TableHead scope="col" className="py-1 pr-3 font-medium whitespace-normal">
                Limit
              </TableHead>
              <TableHead scope="col" className="py-1 font-medium whitespace-normal">
                Value
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {settings.limits.map((row) => (
              <TableRow key={row.limit} className="border-b border-border/60 align-top">
                <TableHead
                  scope="row"
                  className="py-1 pr-3 text-left font-normal whitespace-normal"
                >
                  {row.limit}
                </TableHead>
                <TableCell className="py-1 whitespace-normal tabular-nums">{row.value}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <details className="rounded-md border border-border p-3">
        <summary className="cursor-pointer text-sm font-medium">Rules agents follow</summary>
        <p className="mt-2 text-sm text-muted-foreground">
          The same for every project; agents read it as <code>{settings.rules}</code>.
        </p>
        <div className="mt-2 space-y-2 text-sm">
          {renderMarkdown(settings.rules_page, { wikilink: (_slug, label) => label })}
        </div>
      </details>
    </div>
  );
}
