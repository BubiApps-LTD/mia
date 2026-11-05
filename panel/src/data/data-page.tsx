// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, useId, useState } from "react";

import type { CatalogTable, DataCatalog, QueryRows } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useDataCatalog, useDataFreshness, useDataTable, useTablePreview } from "@/api/queries";
import { ErrorText } from "@/components/form";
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
import { formatUtc } from "@/connections/shared";
import { SELECT_CLASS } from "@/projects/shared";

const PORTFOLIO = "portfolio";
const LAYERS = ["core", "link", "hist", "meta", "raw"] as const;
const DEFAULT_SQL = "SELECT * FROM core.projects";

function when(value: string | null | undefined): string {
  return value === null || value === undefined ? "never" : formatUtc(value);
}

// Compact tables (P13.12): short rows, small headers, identifiers (tables, columns, types, streams) in mono.
const FRAME = "rounded-md border-2 border-border";
const HEAD = "h-8 px-2 text-xs text-muted-foreground";
const CELL = "px-2 py-1 align-top";

function cellText(value: QueryRows["rows"][number][number]): string {
  if (value === null) return "NULL";
  return String(value);
}

/**
 * A query result: its provenance first (U-03), then the rows. Cells are source data and render as plain
 * text, never markup (S-08).
 */
function ResultTable({ result, label }: { result: QueryRows; label: string }) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">{result.provenance}</p>
      {result.rows.length === 0 ? (
        <p className="text-muted-foreground">No rows.</p>
      ) : (
        <div className={FRAME}>
          <Table aria-label={label}>
            <TableHeader className="bg-muted/50">
              <TableRow>
                {result.columns.map((column, i) => (
                  <TableHead key={i} scope="col" className={`${HEAD} font-mono`}>
                    {column}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.rows.map((row, r) => (
                <TableRow key={r}>
                  {row.map((value, c) => (
                    <TableCell
                      key={c}
                      className={value === null ? `${CELL} text-muted-foreground` : CELL}
                    >
                      {cellText(value)}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <p className="text-sm text-muted-foreground">
        {result.row_count} {result.row_count === 1 ? "row" : "rows"}
        {result.truncated ? "; more rows exist, filter or aggregate in SQL to see them." : "."}
      </p>
    </div>
  );
}

function ScopeSelect({
  projects,
  value,
  onChange,
}: {
  projects: DataCatalog["projects"];
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="max-w-xs space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        Scope
      </label>
      <select
        id={id}
        className={SELECT_CLASS}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      >
        <option value={PORTFOLIO}>Portfolio (all projects and unassigned data)</option>
        {projects.map((p) => (
          <option key={p.project_id} value={p.project_id}>
            {p.name}
          </option>
        ))}
      </select>
    </div>
  );
}

function CatalogList({
  tables,
  selected,
  onSelect,
}: {
  tables: CatalogTable[];
  selected: string | null;
  onSelect: (table: string) => void;
}) {
  const id = useId();
  const [search, setSearch] = useState("");
  const [layer, setLayer] = useState("");
  const needle = search.trim().toLowerCase();
  const shown = tables.filter(
    (t) =>
      (layer === "" || t.layer === layer) &&
      (needle === "" ||
        t.table.toLowerCase().includes(needle) ||
        t.description.toLowerCase().includes(needle)),
  );
  return (
    <section className="space-y-3" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="text-lg font-semibold">
        Catalog
      </h2>
      <div className="flex flex-wrap gap-3">
        <div className="space-y-1">
          <label htmlFor={`${id}-search`} className="block text-sm font-medium">
            Search tables
          </label>
          <Input
            id={`${id}-search`}
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
            }}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-layer`} className="block text-sm font-medium">
            Layer
          </label>
          <select
            id={`${id}-layer`}
            className={SELECT_CLASS}
            value={layer}
            onChange={(e) => {
              setLayer(e.target.value);
            }}
          >
            <option value="">All layers</option>
            {LAYERS.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="text-muted-foreground">No table matches.</p>
      ) : (
        <ul className={`divide-y divide-border ${FRAME}`} aria-label="Tables">
          {shown.map((t) => (
            <li
              key={t.table}
              className={selected === t.table ? "bg-muted/50 px-2 py-1.5" : "px-2 py-1.5"}
            >
              <button
                type="button"
                className="text-left font-mono text-sm underline"
                aria-pressed={selected === t.table}
                onClick={() => {
                  onSelect(t.table);
                }}
              >
                {t.table}
              </button>
              <p className="line-clamp-2 text-xs text-muted-foreground">{t.description}</p>
              <p className="text-xs text-muted-foreground">
                Last pull {when(t.last_pull)}
                {t.restatement_window === null ? null : ` · restated ${t.restatement_window}`}
                {t.in_generation ? null : " · not built yet (no source connected)"}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function TablePanel({ table, project }: { table: string; project: string }) {
  const detail = useDataTable(table);
  const preview = useTablePreview(table, project);
  const d = detail.data;
  return (
    <section className="space-y-4" aria-labelledby="data-table-heading">
      <h2 id="data-table-heading" className="font-mono text-lg font-semibold">
        {table}
      </h2>
      {detail.isError ? <ErrorText>{detail.error.message}</ErrorText> : null}
      {d === undefined ? null : (
        <>
          <p className="text-sm text-muted-foreground">{d.provenance}</p>
          {d.description === null ? null : <p>{d.description}</p>}
          <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="font-medium">Grain</dt>
            <dd>{d.grain ?? "not documented"}</dd>
            <dt className="font-medium">Keys</dt>
            <dd className={d.keys.length === 0 ? undefined : "font-mono text-xs"}>
              {d.keys.length === 0 ? "not documented" : d.keys.join(", ")}
            </dd>
            <dt className="font-medium">Sources</dt>
            <dd className={d.sources.length === 0 ? undefined : "font-mono text-xs"}>
              {d.sources.length === 0 ? "not documented" : d.sources.join(", ")}
            </dd>
            <dt className="font-medium">Last pull</dt>
            <dd>{when(d.last_pull)}</dd>
            <dt className="font-medium">Restatement window</dt>
            <dd>{d.restatement_window ?? "none documented"}</dd>
          </dl>
          {d.pitfalls.length === 0 ? null : (
            <div className="space-y-1">
              <h3 className="font-semibold">Caveats</h3>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {d.pitfalls.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            </div>
          )}
          {d.join_recipes.length === 0 ? null : (
            <div className="space-y-1">
              <h3 className="font-semibold">Joins</h3>
              <ul className="list-disc space-y-1 pl-5 font-mono text-xs">
                {d.join_recipes.map((j) => (
                  <li key={j}>{j}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="space-y-1">
            <h3 className="font-semibold">Column dictionary</h3>
            <div className={FRAME}>
              <Table aria-label="Column dictionary">
                <TableHeader className="bg-muted/50">
                  <TableRow>
                    <TableHead scope="col" className={HEAD}>
                      Column
                    </TableHead>
                    <TableHead scope="col" className={HEAD}>
                      Type
                    </TableHead>
                    <TableHead scope="col" className={HEAD}>
                      Description
                    </TableHead>
                    <TableHead scope="col" className={HEAD}>
                      Unit
                    </TableHead>
                    <TableHead scope="col" className={HEAD}>
                      Agent exposure
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {d.columns.map((c) => (
                    <TableRow key={c.name}>
                      <TableCell className={`${CELL} font-mono text-xs`}>{c.name}</TableCell>
                      <TableCell className={`${CELL} font-mono text-xs`}>{c.type ?? ""}</TableCell>
                      <TableCell className={`${CELL} whitespace-normal`}>
                        {c.description ?? "not documented"}
                        {c.vendor_computed === true ? " (computed by the source)" : null}
                      </TableCell>
                      <TableCell className={CELL}>{c.unit ?? ""}</TableCell>
                      <TableCell className={CELL}>{c.mcp_exposure ?? "show"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>
        </>
      )}
      <div className="space-y-1">
        <h3 className="font-semibold">Preview</h3>
        {preview.isError ? <ErrorText>{preview.error.message}</ErrorText> : null}
        {preview.data === undefined ? null : (
          <ResultTable result={preview.data} label={`Preview of ${table}`} />
        )}
      </div>
    </section>
  );
}

function FreshnessPanel({ project }: { project: string }) {
  const freshness = useDataFreshness(project);
  const f = freshness.data;
  return (
    <section className="space-y-3" aria-labelledby="data-freshness-heading">
      <h2 id="data-freshness-heading" className="text-lg font-semibold">
        Freshness
      </h2>
      {freshness.isError ? <ErrorText>{freshness.error.message}</ErrorText> : null}
      {f === undefined ? null : (
        <>
          <p className="text-sm text-muted-foreground">{f.provenance}</p>
          {f.streams.length === 0 ? (
            <p className="text-muted-foreground">No stream has been pulled in this scope yet.</p>
          ) : (
            <div className={FRAME}>
              <Table aria-label="Streams">
                <TableHeader className="bg-muted/50">
                  <TableRow>
                    {[
                      "Stream",
                      "Last complete pull",
                      "Covered through",
                      "Next pull",
                      "Gaps",
                      "Last error",
                    ].map((name) => (
                      <TableHead key={name} scope="col" className={HEAD}>
                        {name}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {f.streams.map((s) => (
                    <TableRow key={`${s.source}/${s.stream}`}>
                      <TableCell className={`${CELL} font-mono text-xs`}>
                        {s.source}/{s.stream}
                      </TableCell>
                      <TableCell className={CELL}>{when(s.last_complete_pull)}</TableCell>
                      <TableCell className={CELL}>{s.covered_through ?? ""}</TableCell>
                      <TableCell className={CELL}>
                        {s.next_due === null ? "" : when(s.next_due)}
                      </TableCell>
                      <TableCell className={CELL}>
                        {s.open_gaps === 0 && s.permanent_gaps === 0
                          ? "none"
                          : `${String(s.open_gaps)} open, ${String(s.permanent_gaps)} permanent`}
                      </TableCell>
                      <TableCell className={`${CELL} whitespace-normal`}>
                        {s.last_error ?? ""}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          <h3 className="font-semibold">
            Gaps (<span className="font-mono">meta.gaps</span>)
          </h3>
          {f.gaps.length === 0 ? (
            <p className="text-muted-foreground">No gap is recorded in this scope.</p>
          ) : (
            <ul className="space-y-1 text-sm" aria-label="Gaps">
              {f.gaps.map((g) => (
                <li key={`${g.source}/${g.stream}/${g.source_date}`}>
                  <span className="font-mono text-xs">
                    {g.source}/{g.stream}
                  </span>{" "}
                  {g.source_date} · {g.status === "permanent" ? "permanent" : "open, retried"} ·{" "}
                  {g.reason}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function SqlConsole({ project }: { project: string }) {
  const client = useApi();
  const id = useId();
  const [sql, setSql] = useState(DEFAULT_SQL);
  const [maxRows, setMaxRows] = useState("200");
  const [result, setResult] = useState<QueryRows | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const rows = Number(maxRows);
    if (!Number.isInteger(rows) || rows < 1 || rows > 1000) {
      setError("Max rows must be a whole number from 1 to 1000.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/data/sql", {
      body: { project, sql, max_rows: rows },
    });
    setBusy(false);
    if (data === undefined) {
      setResult(null);
      setError(errorMessage(failure, "The query could not be run."));
      return;
    }
    setResult(data);
  }

  return (
    <section className="space-y-3" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="text-lg font-semibold">
        SQL console
      </h2>
      <p className="text-sm text-muted-foreground">
        Read-only: the query runs through the same sandbox as an agent&apos;s, on the published
        warehouse generation and filtered to the chosen scope.
      </p>
      <form className="space-y-2" onSubmit={(e) => void run(e)}>
        <div className="space-y-1">
          <label htmlFor={`${id}-sql`} className="block text-sm font-medium">
            SQL
          </label>
          <textarea
            id={`${id}-sql`}
            className="min-h-32 w-full rounded-md border-2 border-input bg-card p-2 font-mono text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            spellCheck={false}
            value={sql}
            onChange={(e) => {
              setSql(e.target.value);
            }}
          />
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <div className="space-y-1">
            <label htmlFor={`${id}-rows`} className="block text-sm font-medium">
              Max rows
            </label>
            <Input
              id={`${id}-rows`}
              type="number"
              min={1}
              max={1000}
              className="w-28"
              value={maxRows}
              onChange={(e) => {
                setMaxRows(e.target.value);
              }}
            />
          </div>
          <Button type="submit" disabled={busy || sql.trim() === ""}>
            Run query
          </Button>
        </div>
      </form>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {result === null ? null : <ResultTable result={result} label="Query result" />}
    </section>
  );
}

/**
 * The Data page: the catalog of the published warehouse generation, a table's column dictionary, caveats
 * and preview, the freshness of every stream with its gaps, and a read-only SQL console. It shows what the
 * warehouse holds and computes nothing (U-01).
 */
export function DataPage() {
  const catalog = useDataCatalog();
  const [project, setProject] = useState(PORTFOLIO);
  const [table, setTable] = useState<string | null>(null);
  const data = catalog.data;
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Data</h1>
      <p className="text-muted-foreground">
        What the warehouse holds: tables and their columns, how fresh each source is, recorded gaps,
        and a read-only SQL console that reads exactly what an agent would.
      </p>
      {catalog.isError ? <ErrorText>{catalog.error.message}</ErrorText> : null}
      {data === undefined ? null : data.generation === null ? (
        <div className="space-y-3 rounded-lg border-2 border-dashed border-border p-6 text-center">
          <p className="text-muted-foreground">
            No data yet. Connect a source and MIA starts the first sync; tables appear here after
            it.
          </p>
          <Button asChild>
            <Link to="/connections">Connect a source</Link>
          </Button>
        </div>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            As of warehouse generation {data.generation}
            {data.published_at === null ? null : `, published ${formatUtc(data.published_at)}`}.
          </p>
          <ScopeSelect projects={data.projects} value={project} onChange={setProject} />
          <div className="grid gap-6 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
            <CatalogList tables={data.tables} selected={table} onSelect={setTable} />
            {table === null ? (
              <p className="text-muted-foreground">
                Choose a table to see its columns and a preview.
              </p>
            ) : (
              <TablePanel table={table} project={project} />
            )}
          </div>
          <FreshnessPanel project={project} />
          <SqlConsole project={project} />
        </>
      )}
    </section>
  );
}
