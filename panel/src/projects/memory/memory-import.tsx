// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useId, useRef, useState } from "react";

import type { MemoryImportReport, MemoryImportRow } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

// P19.07 (docs/panel/panel.md#memory-tab): import Markdown or an Obsidian vault as a zip. The owner checks
// the zip first (a dry run: nothing is written) and reads the table of what each file would become, then
// imports it. Every file runs the same checks as any other memory write (`memory_import` for agents); the
// imported notes come in unconfirmed.

const MAX_BYTES = 2_000_000;

const OUTCOME: Record<
  MemoryImportRow["outcome"],
  { label: string; variant: "muted" | "warning" | "info" }
> = {
  create: { label: "New note", variant: "info" },
  update: { label: "New revision", variant: "info" },
  append: { label: "Runlog entry", variant: "info" },
  skip: { label: "Skipped", variant: "muted" },
  refuse: { label: "Refused", variant: "warning" },
};

function why(row: MemoryImportRow): string {
  if (row.outcome === "refuse") {
    const where = row.line === null ? "" : ` (line ${String(row.line)})`;
    return `${row.rule ?? "refused"}${where}: ${row.message ?? ""}`;
  }
  const parts: string[] = [];
  if (row.renamed && row.slug !== null) parts.push(`renamed to ${row.slug}`);
  if (row.held) parts.push("waits for your review");
  if (row.outcome === "append" && row.line !== null) parts.push(`line ${String(row.line)}`);
  if (row.outcome === "skip") parts.push(row.message ?? "already in memory");
  return parts.join("; ");
}

export function MemoryImport({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const id = useId();
  const client = useApi();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  // The zip the shown report is about: Apply sends exactly that zip, never one picked meanwhile
  const [checked, setChecked] = useState<File | null>(null);
  const selected = useRef<File | null>(null);
  const [report, setReport] = useState<MemoryImportReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(file: File, dryRun: boolean): Promise<MemoryImportReport | null> {
    if (file.size > MAX_BYTES) {
      setError("The zip is larger than 2 MB: import the vault in parts.");
      return null;
    }
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/memory/import", {
      params: { path: { project_id: projectId }, query: { dry_run: dryRun } },
      body: file as unknown as string,
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "application/zip" },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The zip could not be imported."));
      return null;
    }
    return data;
  }

  function pick(next: File | null) {
    selected.current = next;
    setFile(next);
    setChecked(null);
    setReport(null);
  }

  async function check(event: SyntheticEvent) {
    event.preventDefault();
    if (file === null) return;
    const target = file;
    const result = await send(target, true);
    if (selected.current !== target) return; // another zip was picked meanwhile: this report is not about it
    setReport(result);
    setChecked(result === null ? null : target);
  }

  async function apply() {
    if (checked === null || checked !== selected.current) return;
    const done = await send(checked, false);
    if (done === null) return;
    setReport(done);
    selected.current = null;
    setFile(null);
    setChecked(null);
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
  }

  return (
    <section
      className="space-y-4 rounded-lg border border-border p-4"
      aria-labelledby={`${id}-title`}
    >
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <h2 id={`${id}-title`} className="text-lg font-semibold">
            Import Markdown
          </h2>
          <p className="text-sm text-muted-foreground">
            An Obsidian vault, a CLAUDE.md or a folder of notes as one zip (up to 2 MB and 200 .md
            files). Check it first: nothing is written until you apply. Every file passes the same
            limits and checks as a note you write; imported notes come in unconfirmed.
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => void check(e)}>
        <Field label="Zip file">
          {(fieldId) => (
            <Input
              id={fieldId}
              type="file"
              accept=".zip,application/zip"
              disabled={busy}
              onChange={(e) => {
                pick(e.target.files?.[0] ?? null);
              }}
            />
          )}
        </Field>
        <Button type="submit" variant="outline" disabled={file === null || busy}>
          Check
        </Button>
      </form>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {report === null ? null : (
        <ImportReport
          report={report}
          canApply={
            report.dry_run && report.accepted > 0 && checked !== null && checked === file && !busy
          }
          onApply={() => void apply()}
        />
      )}
    </section>
  );
}

function ImportReport({
  report,
  canApply,
  onApply,
}: {
  report: MemoryImportReport;
  canApply: boolean;
  onApply: () => void;
}) {
  const verb = report.dry_run ? "would be imported" : "imported";
  return (
    <div className="space-y-3">
      <p role="status" className="text-sm">
        {report.accepted} {verb}, {report.refused} refused, {report.skipped} skipped,{" "}
        {report.renamed} renamed.
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>File</TableHead>
            <TableHead>Note</TableHead>
            <TableHead>Result</TableHead>
            <TableHead>Why</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {report.rows.map((row) => {
            const outcome = OUTCOME[row.outcome];
            return (
              <TableRow key={`${row.path}:${String(row.line ?? 0)}`}>
                <TableCell className="font-mono text-xs break-all">{row.path}</TableCell>
                <TableCell className="font-mono text-xs">{row.slug ?? "—"}</TableCell>
                <TableCell>
                  <Badge variant={outcome.variant}>{outcome.label}</Badge>
                </TableCell>
                <TableCell className="text-sm whitespace-normal">{why(row)}</TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {report.dry_run ? (
        <Button onClick={onApply} disabled={!canApply}>
          Apply
        </Button>
      ) : null}
    </div>
  );
}
