// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The agent's evidence in words (P24.53, GROWTH-10): per query its label, the SQL and the rows the agent saw,
 * on the proposal page and the review page. Every label, query and cell is the agent's or the source's text:
 * untrusted, rendered as plain text only (S-08). Nothing is derived from the rows (U-01), and a snapshot MIA
 * withholds stays withheld (S-10).
 */

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

/** Shown in place of the rows of a snapshot MIA keeps only for the agent that read it (S-10). */
export const WITHHELD_ROWS_TEXT = "MIA keeps these rows only for the agent that read them.";

type Item = Record<string, unknown>;

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** One result cell as plain text: strings as they are, null as "null", anything else as JSON. */
function cellText(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

function RowsTable({ columns, rows }: { columns: readonly unknown[]; rows: readonly unknown[][] }) {
  return (
    <Table className="font-mono text-xs">
      <TableHeader>
        <TableRow>
          {columns.map((c, i) => (
            <TableHead key={String(i)} scope="col">
              {cellText(c)}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row, r) => (
          <TableRow key={String(r)}>
            {row.map((cell, i) => (
              <TableCell key={String(i)} className="break-all">
                {cellText(cell)}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function EvidenceRows({ item }: { item: Item }) {
  if (item.withheld !== undefined) {
    return <p className="text-sm text-muted-foreground">{WITHHELD_ROWS_TEXT}</p>;
  }
  if (!Array.isArray(item.rows)) return null;
  const rows = item.rows.filter((r): r is unknown[] => Array.isArray(r));
  const columns = Array.isArray(item.columns) ? item.columns : [];
  return (
    <details className="text-sm">
      <summary className="cursor-pointer">Rows the agent saw</summary>
      {rows.length === 0 ? (
        <p className="mt-1 text-muted-foreground">The query returned no rows.</p>
      ) : (
        <div className="mt-1 space-y-1">
          <RowsTable columns={columns} rows={rows} />
          {item.truncated === true ? (
            <p className="text-muted-foreground">MIA kept the first {rows.length} rows.</p>
          ) : null}
        </div>
      )}
    </details>
  );
}

/** The evidence section body: one card per query with its label, its SQL and its rows. */
export function EvidenceList({ evidence }: { evidence: readonly Item[] }) {
  return (
    <ol className="space-y-2">
      {evidence.map((item, n) => {
        const label = text(item.label);
        const sql = text(item.sql);
        return (
          <li
            key={String(n)}
            aria-label={`Evidence ${String(n + 1)}`}
            className="space-y-2 rounded-md border border-border bg-card p-3"
          >
            <p className="text-sm font-medium break-words whitespace-pre-wrap">
              {label ?? `Query ${String(n + 1)}`}
            </p>
            {sql === null ? null : (
              <pre
                tabIndex={0}
                aria-label={`Query ${String(n + 1)}`}
                className="overflow-x-auto rounded-md bg-muted p-2 font-mono text-xs break-all whitespace-pre-wrap"
              >
                {sql}
              </pre>
            )}
            <EvidenceRows item={item} />
          </li>
        );
      })}
    </ol>
  );
}
