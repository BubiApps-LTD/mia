// SPDX-License-Identifier: AGPL-3.0-only

import { Link, useNavigate } from "@tanstack/react-router";
import { DatabaseIcon } from "lucide-react";
import { Fragment, type ReactNode, type SyntheticEvent, useId, useState } from "react";

import type {
  CatalogTable,
  ConnectionSummary,
  DataCatalog,
  DataFreshness,
  QueryRows,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  useConnections,
  useDataCatalog,
  useDataFreshness,
  useDataTable,
  useSettings,
  useSetupState,
  useTablePreview,
} from "@/api/queries";
import { PublishBanner } from "@/components/publish-banner";
import { EmptyState, QueryFallback } from "@/components/states";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { UtcTime } from "@/components/utc-time";
import { ageTitle, utcInText } from "@/lib/time";
import { cn } from "@/lib/utils";
import { FILTER_CHIP_CLASS, FILTER_CHIP_PRESSED_CLASS } from "@/theme/controls";
import { DEMO_FEED_TEXT } from "@/connections/feeds";
import { StatusBadge } from "@/connections/parts";
import { publishedText } from "@/connections/shared";
import { STATUS_WORDS } from "@/connections/state";
import { ProviderMark } from "@/sources/provider-mark";
import { demoWindowLabel } from "@/setup/steps";
import { isProviderId } from "@/sources/shared";
import {
  type DataSearch,
  type DataTab,
  isOneOf,
  type Layer,
  LAYERS,
  parseDataSearch,
  type SearchPatch,
  TABS,
} from "@/data/search";

const PORTFOLIO = "portfolio";
const DEFAULT_SQL = "SELECT * FROM core.projects";
/** The preview's row limit, sent with every preview request so the SQL line is what ran (J-19 a). */
const PREVIEW_LIMIT = 50;
/** Tree entries shown per layer before "Show more" (P20.05: 320 tables never render at once). */
const TREE_PAGE = 50;
/** A cell longer than this is clamped to three lines and shows in full on hover or focus (J-19 b). */
const LONG_CELL = 120;
// The catalog's own source markers (state, lake, warehouse tables) are not connections (mcp/reader.py).
const STATE_SOURCES = [
  "state/",
  "lake/",
  "warehouse/",
  "connectors/",
  "core.",
  "link.",
  "meta.",
  "hist.",
];
const DEMO_PREFIX = "demo/";

/** A sync time in UTC with the reader's time on hover (P24.22). */
function When({ value }: { value: string }) {
  return <UtcTime value={value} />;
}

// Compact tables (P13.12): short rows, small headers, identifiers (tables, columns, types, streams) in mono.
const FRAME = "rounded-md border border-border";
const HEAD = "h-8 px-2 text-xs text-muted-foreground whitespace-nowrap";
const CELL = "px-2 py-1 align-top";
// Every pane scrolls inside itself at desktop width, so the page stays within two screens (X-14).
const PANE_BODY =
  "space-y-3 p-3 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none lg:min-h-0 lg:flex-1 lg:overflow-y-auto";
const PANE =
  "flex min-w-0 flex-col rounded-md border border-border bg-card lg:h-[calc(100svh-17rem)] lg:min-h-96";

function cellText(value: QueryRows["rows"][number][number]): string {
  if (value === null) return "NULL";
  return String(value);
}

/** The chosen project scope as a chip; source text, rendered as plain text (S-08). */
function ScopeChip({ label }: { label: string }) {
  return (
    <span
      data-testid="scope-chip"
      title="Chosen project"
      className="inline-flex max-w-full items-center rounded-full border border-border bg-muted px-2 py-0.5 text-xs break-words text-foreground"
    >
      {label}
    </span>
  );
}

/**
 * Whether the demo's dates belong in the header under this scope (P20.11): under All projects, and under a
 * project a demo connection serves (its owner or a project bound to one of its parts). A real project's
 * scope never shows them, nor any project before the connections have answered. P20.13: a disconnected demo
 * connection keeps its bindings and rows, so `demo_data` (registered by the demo) counts, not only the
 * `demo` state.
 */
function showsDemoWindow(
  connections: readonly ConnectionSummary[] | undefined,
  project: string,
): boolean {
  if (project === PORTFOLIO) return true;
  return (connections ?? []).some(
    (c) =>
      (c.demo || c.demo_data) &&
      (c.owner_project_id === project || c.projects.some((p) => p.project_id === project)),
  );
}

function scopeLabel(projects: DataCatalog["projects"], project: string): string {
  if (project === PORTFOLIO) return "All projects";
  return projects.find((p) => p.project_id === project)?.name ?? project;
}

/**
 * A query result: its provenance first (U-03), then the rows. Cells are source data and render as plain
 * text, never markup (S-08). Column names are never cut: the frame scrolls sideways (J-19 b).
 */
function ResultTable({ result, label }: { result: QueryRows; label: string }) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">{utcInText(result.provenance)}</p>
      {result.rows.length === 0 ? (
        <p className="text-muted-foreground">No rows.</p>
      ) : (
        <div
          role="region"
          aria-label={`${label}, scrollable`}
          tabIndex={0}
          className={`${FRAME} max-h-[calc(100svh-22rem)] min-h-40 overflow-auto focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none [&>[data-slot=table-container]]:overflow-visible`}
        >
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
                  {row.map((value, c) => {
                    const text = cellText(value);
                    const long = text.length > LONG_CELL;
                    return (
                      <TableCell
                        key={c}
                        title={text}
                        tabIndex={long ? 0 : undefined}
                        className={`${CELL} group max-w-md min-w-24 break-words whitespace-pre-wrap ${value === null ? "text-muted-foreground" : ""}`}
                      >
                        {long ? (
                          <span className="line-clamp-3 group-hover:line-clamp-none group-focus:line-clamp-none">
                            {text}
                          </span>
                        ) : (
                          text
                        )}
                      </TableCell>
                    );
                  })}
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

/**
 * P24.68 (XF-12): a table name that may break only after an underscore, never inside a word. Each '_'
 * is followed by a <wbr>, so the text (and what a copy picks up) stays the exact name; overflow-wrap
 * anywhere on the element is the fallback for one segment wider than its column.
 */
function breakAtUnderscores(name: string): ReactNode {
  const parts = name.split("_");
  return parts.map((part, i) => (
    <Fragment key={i}>
      {part}
      {i < parts.length - 1 ? (
        <>
          _<wbr />
        </>
      ) : null}
    </Fragment>
  ));
}

function PaneHeader({ title, scope, id }: { title: string; scope: string; id?: string }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
      <h2 id={id} className="font-mono text-sm font-semibold [overflow-wrap:anywhere]">
        {breakAtUnderscores(title)}
      </h2>
      <ScopeChip label={scope} />
    </div>
  );
}

/** The providers a catalog entry reads from (`meta_ads/campaigns` → `meta_ads`), demo prefix removed. */
function providersOf(table: CatalogTable): string[] {
  return table.sources
    .filter((s) => s.includes("/") && !STATE_SOURCES.some((p) => s.startsWith(p)))
    .map((s) => s.replace(DEMO_PREFIX, "").split("/")[0] ?? "")
    .filter((s) => s !== "");
}

/** The built-in ECB source, whose rates the demo seeds itself (P24.85). */
const ECB_SOURCE = "ecb_fx";

/**
 * The sources whose rows are the demo's sample data (P24.96): every connection of the source is the demo's
 * (`demo` or `demo_data`), and the ECB rates while only demo data is here (its Outbound calls row is off
 * for "demo", P24.85), with or without the built-in connection. `undefined` until the connections load.
 */
function sampleSources(
  connections: readonly ConnectionSummary[] | undefined,
  outbound: readonly { source: string; off_reason?: string | null }[] | undefined,
): ReadonlySet<string> | undefined {
  if (connections === undefined) return undefined;
  const real = new Set(connections.filter((c) => !(c.demo || c.demo_data)).map((c) => c.source));
  const out = new Set(
    connections.filter((c) => (c.demo || c.demo_data) && !real.has(c.source)).map((c) => c.source),
  );
  if (outbound?.some((row) => row.source === ECB_SOURCE && row.off_reason === "demo") === true) {
    out.add(ECB_SOURCE);
  }
  return out;
}

/** A table every provider of which serves only the demo's sample data (P24.96). */
function isSampleTable(table: CatalogTable | undefined, sample: ReadonlySet<string> | undefined) {
  if (table === undefined || sample === undefined) return false;
  const providers = providersOf(table);
  return providers.length > 0 && providers.every((p) => sample.has(p));
}

/** The restated window as a short field; the prose is in the notes pane (X-16). */
function restatedShort(window: string | null): string {
  if (window === null) return "none";
  const days = /(\d+)\s*day/i.exec(window)?.[1];
  return days === undefined ? "see notes" : `last ${days} days`;
}

/**
 * The sync line of one tree entry: last sync and restated window; "First sync pending" when a saved
 * connection feeds it but no pull has landed, built or not (P20.10); else "No source connected" (X-16).
 */
function SyncFields({
  table,
  connected,
  sample,
}: {
  table: CatalogTable;
  connected: ReadonlySet<string> | undefined;
  sample: ReadonlySet<string> | undefined;
}) {
  if (isSampleTable(table, sample)) {
    // P24.96: the demo's rows were loaded once and never sync; the load time is the title
    return (
      <dl className="grid grid-cols-[max-content_1fr] gap-x-2 text-xs text-muted-foreground">
        <dt>Data</dt>
        <dd
          data-field="last-sync"
          className="whitespace-nowrap"
          {...(table.last_pull === null ? {} : { title: `Loaded ${ageTitle(table.last_pull)}` })}
        >
          Sample data
        </dd>
        <dt>Refresh window</dt>
        <dd data-field="restated">{restatedShort(table.restatement_window)}</dd>
      </dl>
    );
  }
  if (table.last_pull === null) {
    // P24.34: before the connection list loads, MIA cannot say no source is connected
    const linked = providersOf(table).some((p) => connected?.has(p) === true);
    return (
      <p className="text-xs text-muted-foreground">
        {linked
          ? "First sync pending"
          : connected === undefined
            ? "Connection not loaded"
            : "No source connected"}
      </p>
    );
  }
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-2 text-xs text-muted-foreground">
      <dt>Last sync</dt>
      <dd data-field="last-sync" className="whitespace-nowrap">
        <When value={table.last_pull} />
      </dd>
      <dt>Refresh window</dt>
      <dd data-field="restated">{restatedShort(table.restatement_window)}</dd>
    </dl>
  );
}

function SchemaTree({
  tables,
  selected,
  search,
  scope,
  connected,
  sample,
  onSearch,
}: {
  tables: CatalogTable[];
  selected: string | undefined;
  search: DataSearch;
  scope: string;
  connected: ReadonlySet<string> | undefined;
  sample: ReadonlySet<string> | undefined;
  onSearch: (patch: SearchPatch) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set(["core"]));
  const [pages, setPages] = useState<Readonly<Record<string, number>>>({});
  const query = search.q ?? "";
  const needle = query.trim().toLowerCase();
  const filtering = needle !== "" || search.layer !== undefined;
  const shown = tables.filter(
    (t) =>
      (search.layer === undefined || t.layer === search.layer) &&
      (needle === "" ||
        t.table.toLowerCase().includes(needle) ||
        t.description.toLowerCase().includes(needle)),
  );
  const groups = LAYERS.map((layer) => ({
    layer,
    tables: shown.filter((t) => t.layer === layer),
  })).filter((g) => g.tables.length > 0);

  function chip(layer: Layer | undefined, text: string, name: string) {
    const pressed = search.layer === layer;
    return (
      <Button
        key={text}
        type="button"
        size="sm"
        variant="outline"
        className={cn(
          "h-7 px-2 text-xs",
          // P24.68: 'All' is a word in the sans font; the schema chips stay mono and lowercase
          layer !== undefined && "font-mono",
          pressed ? FILTER_CHIP_PRESSED_CLASS : FILTER_CHIP_CLASS,
        )}
        aria-pressed={pressed}
        aria-label={name}
        onClick={() => {
          onSearch({ layer });
        }}
      >
        {text}
      </Button>
    );
  }

  return (
    <section aria-label="Tables" data-testid="data-pane" className={PANE}>
      <PaneHeader title="Tables" scope={scope} />
      <div className={PANE_BODY} role="region" aria-label="Table list, scrollable" tabIndex={0}>
        <div className="space-y-1">
          <label htmlFor={`${id}-search`} className="block text-sm font-medium">
            Search tables
          </label>
          <Input
            id={`${id}-search`}
            type="search"
            value={query}
            onChange={(e) => {
              onSearch({ q: e.target.value === "" ? undefined : e.target.value });
            }}
          />
        </div>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Layer">
          {chip(undefined, "All", "All layers")}
          {LAYERS.map((l) => chip(l, l, `Only ${l}`))}
        </div>
        {groups.length === 0 ? (
          <p className="text-sm text-muted-foreground">No table matches.</p>
        ) : (
          <ul className="space-y-1">
            {groups.map(({ layer, tables: rows }) => {
              const expanded = filtering || open.has(layer);
              const limit = pages[layer] ?? TREE_PAGE;
              const listId = `${id}-${layer}`;
              return (
                <li key={layer}>
                  <button
                    type="button"
                    aria-expanded={expanded}
                    aria-controls={expanded ? listId : undefined}
                    className="flex w-full items-center justify-between rounded px-1 py-1 text-left font-mono text-sm font-semibold hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                    onClick={() => {
                      setOpen((prev) => {
                        const next = new Set(prev);
                        if (next.has(layer)) next.delete(layer);
                        else next.add(layer);
                        return next;
                      });
                    }}
                  >
                    <span>
                      {layer} ({rows.length})
                    </span>
                    <span aria-hidden="true">{expanded ? "−" : "+"}</span>
                  </button>
                  {expanded ? (
                    <ul id={listId} aria-label={`${layer} tables`} className="space-y-0.5 pl-2">
                      {rows.slice(0, limit).map((t) => (
                        <li
                          key={t.table}
                          data-table={t.table}
                          className={
                            selected === t.table
                              ? "rounded bg-muted px-1.5 py-1"
                              : "rounded px-1.5 py-1"
                          }
                        >
                          <button
                            type="button"
                            className="text-left font-mono text-xs [overflow-wrap:anywhere] underline"
                            aria-pressed={selected === t.table}
                            onClick={() => {
                              onSearch({ table: t.table });
                            }}
                          >
                            {breakAtUnderscores(t.table)}
                          </button>
                          <SyncFields table={t} connected={connected} sample={sample} />
                        </li>
                      ))}
                      {rows.length > limit ? (
                        <li>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            className="h-7 text-xs"
                            onClick={() => {
                              setPages((prev) => ({ ...prev, [layer]: limit + TREE_PAGE }));
                            }}
                          >
                            Show more ({rows.length - limit} left)
                          </Button>
                        </li>
                      ) : null}
                    </ul>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}

/** The statement a preview request runs: its table, scope and limit (J-19 a). */
function previewStatement(table: string): string {
  return `SELECT * FROM ${table} LIMIT ${String(PREVIEW_LIMIT)}`;
}

function PreviewPane({
  table,
  project,
  scope,
  publishedAt,
  sample,
}: {
  table: string;
  project: string;
  scope: string;
  publishedAt: string | null;
  /** P24.96: the table holds only the demo's sample data. */
  sample: boolean;
}) {
  const detail = useDataTable(table);
  const preview = useTablePreview(table, project, PREVIEW_LIMIT);
  const statement = previewStatement(table);
  // P24.91: the same count as the provenance line, generated and source caveats included
  const caveats = detail.data?.caveats.length;
  const lastPull = detail.data?.last_pull;
  return (
    <section aria-labelledby="data-preview-heading" data-testid="data-pane" className={PANE}>
      <PaneHeader id="data-preview-heading" title={table} scope={scope} />
      <div className={PANE_BODY} role="region" aria-label="Preview, scrollable" tabIndex={0}>
        <div
          data-testid="preview-sql"
          className="flex flex-wrap items-center gap-2 rounded-md bg-muted/50 px-2 py-1.5"
        >
          <code className="font-mono text-xs break-all">{statement}</code>
          <ScopeChip label={scope} />
          <Link
            to="/data"
            search={{
              tab: "sql",
              sql: statement,
              table,
              ...(project === PORTFOLIO ? {} : { project }),
            }}
            className="ml-auto text-sm font-medium underline"
          >
            Open in SQL
          </Link>
        </div>
        <p data-testid="preview-provenance" className="text-xs text-muted-foreground">
          {publishedText(publishedAt)}
          {sample ? (
            ` · ${DEMO_FEED_TEXT}`
          ) : lastPull === undefined ? null : lastPull === null ? (
            " · Not synced yet"
          ) : (
            <>
              {" · Last sync "}
              <When value={lastPull} />
            </>
          )}
          {caveats === undefined
            ? null
            : ` · ${String(caveats)} ${caveats === 1 ? "caveat" : "caveats"}`}
        </p>
        <QueryFallback query={preview} label="the preview" />
        {preview.data === undefined ? null : (
          <ResultTable result={preview.data} label={`Preview of ${table}`} />
        )}
      </div>
    </section>
  );
}

function NotesPane({ table, scope, sample }: { table: string; scope: string; sample: boolean }) {
  const detail = useDataTable(table);
  const d = detail.data;
  return (
    <section aria-label="Notes" data-testid="data-pane" className={PANE}>
      <PaneHeader title="Column notes" scope={scope} />
      <div className={PANE_BODY} role="region" aria-label="Column notes, scrollable" tabIndex={0}>
        <QueryFallback query={detail} label="the table" shape="detail" />
        {d === undefined ? null : (
          <>
            <p className="text-xs text-muted-foreground">{utcInText(d.provenance)}</p>
            {d.description === null ? null : <p className="text-sm">{d.description}</p>}
            <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-xs">
              <dt className="font-medium">Grain</dt>
              <dd>{d.grain ?? "not documented"}</dd>
              <dt className="font-medium">Keys</dt>
              <dd className={d.keys.length === 0 ? undefined : "font-mono break-all"}>
                {d.keys.length === 0 ? "not documented" : d.keys.join(", ")}
              </dd>
              <dt className="font-medium">Sources</dt>
              <dd className={d.sources.length === 0 ? undefined : "font-mono break-all"}>
                {d.sources.length === 0 ? "not documented" : d.sources.join(", ")}
              </dd>
              {sample ? (
                // P24.96: the demo's rows, loaded once; the load time is the title
                <>
                  <dt className="font-medium">Data</dt>
                  <dd
                    {...(d.last_pull === null ? {} : { title: `Loaded ${ageTitle(d.last_pull)}` })}
                  >
                    {DEMO_FEED_TEXT}
                  </dd>
                </>
              ) : (
                <>
                  <dt className="font-medium">Last sync</dt>
                  <dd>{d.last_pull === null ? "Not synced yet" : <When value={d.last_pull} />}</dd>
                </>
              )}
              <dt className="font-medium">Recent data refresh window</dt>
              <dd>{d.restatement_window ?? "none documented"}</dd>
            </dl>
            {d.caveats.length === 0 ? null : (
              <div className="space-y-1">
                <h3 id="data-caveats-heading" className="text-sm font-semibold">
                  Caveats
                </h3>
                {/* every caveat the provenance counts (P24.91); source text stays plain text (S-08) */}
                <ul
                  aria-labelledby="data-caveats-heading"
                  className="list-disc space-y-1 pl-5 text-xs"
                >
                  {d.caveats.map((c, i) => (
                    <li key={`${String(i)}-${c.text}`} className="break-words">
                      {c.origin === "source" ? (
                        <span className="mr-1 text-muted-foreground">Source text, untrusted:</span>
                      ) : null}
                      {c.text}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {d.join_recipes.length === 0 ? null : (
              <div className="space-y-1">
                <h3 className="text-sm font-semibold">Joins</h3>
                <ul className="list-disc space-y-1 pl-5 font-mono text-xs break-all">
                  {d.join_recipes.map((j) => (
                    <li key={j}>{j}</li>
                  ))}
                </ul>
              </div>
            )}
            <h3 className="text-sm font-semibold">Columns</h3>
            <ul aria-label="Column notes" className="divide-y divide-border text-xs">
              {d.columns.map((c) => (
                <li key={c.name} className="space-y-0.5 py-1.5">
                  <p className="font-mono font-semibold break-all">{c.name}</p>
                  <p className="text-muted-foreground">
                    {[
                      c.type,
                      c.unit,
                      c.vendor_computed === true ? "computed by the source" : null,
                      `pii ${c.pii_class ?? "none"}`,
                      `agents: ${c.mcp_exposure ?? "show"}`,
                    ]
                      .filter((part): part is string => part !== null && part !== "")
                      .join(" · ")}
                  </p>
                  <p>{c.description ?? "not documented"}</p>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </section>
  );
}

/**
 * P24.68 (XF-12): before a table is chosen, one compact pane across the preview and notes columns
 * instead of two near-empty full-height panes. Nothing is selected for the visitor, so no preview runs.
 */
function ChooseTable({ scope }: { scope: string }) {
  const title = "Preview and column notes";
  return (
    <section
      aria-label={title}
      data-testid="data-pane"
      className="flex min-w-0 flex-col self-start rounded-md border border-border bg-card lg:col-span-2"
    >
      <PaneHeader title={title} scope={scope} />
      <p className="p-3 text-sm text-muted-foreground">
        Choose a table on the left to see its first 50 rows and its column notes.
      </p>
    </section>
  );
}

type Stream = DataFreshness["streams"][number];

interface FeedGroup {
  key: string;
  label: string;
  name: string;
  project: string;
  source: string;
  /** P24.32: the demo's connection, on sample data that never syncs. */
  demo: boolean;
  streams: Stream[];
}

/** Feeds grouped by connection (X-15): mark, display name and project, so same-source connections differ. */
function feedGroups(
  streams: readonly Stream[],
  connections: readonly ConnectionSummary[] | undefined,
  projects: DataCatalog["projects"],
  sample: ReadonlySet<string> | undefined,
): FeedGroup[] {
  const groups = new Map<string, FeedGroup>();
  for (const s of streams) {
    const key = s.connection_id ?? `source:${s.source}`;
    let group = groups.get(key);
    if (group === undefined) {
      const c = connections?.find((x) => x.connection_id === s.connection_id);
      const owner =
        c?.owner_project_id === null || c?.owner_project_id === undefined
          ? undefined
          : (projects.find((p) => p.project_id === c.owner_project_id)?.name ?? c.owner_project_id);
      const bound = c?.projects.map((p) => p.name).join(", ");
      const project =
        c === undefined
          ? // P24.34: before the connection list loads, MIA cannot say a feed has no connection
            connections === undefined
            ? "connection not loaded"
            : "no connection"
          : (owner ?? (bound !== undefined && bound !== "" ? bound : "no project"));
      const name = c?.display_name ?? s.connection_id ?? s.source;
      group = {
        key,
        name,
        project,
        label: `${name} · ${project}`,
        source: c?.source ?? s.source,
        // P24.96: also a demo connection kept after Disconnect and the demo's own ECB rates
        demo: c?.demo === true || c?.demo_data === true || sample?.has(s.source) === true,
        streams: [],
      };
      groups.set(key, group);
    }
    group.streams.push(s);
  }
  return [...groups.values()];
}

function FreshnessPanel({
  project,
  scope,
  projects,
}: {
  project: string;
  scope: string;
  projects: DataCatalog["projects"];
}) {
  const freshness = useDataFreshness(project);
  const connections = useConnections();
  const settings = useSettings();
  const sample = sampleSources(connections.data, settings.data?.outbound);
  const f = freshness.data;
  const groups = f === undefined ? [] : feedGroups(f.streams, connections.data, projects, sample);
  return (
    <section aria-label="Freshness" data-testid="data-pane" className={PANE}>
      <PaneHeader title="Freshness" scope={scope} />
      <div
        className={PANE_BODY}
        role="region"
        aria-label="Freshness by connection, scrollable"
        tabIndex={0}
      >
        <QueryFallback query={freshness} label="freshness" />
        {f === undefined ? null : (
          <>
            <p className="text-xs text-muted-foreground">{utcInText(f.provenance)}</p>
            {groups.length === 0 ? (
              <EmptyState
                compact
                title="No data feed has synced here yet"
                ask="Ask your agent to read the sync status and tell you when the first sync ends."
                steps={[
                  <Link
                    key="connections"
                    to="/connections"
                    className="font-medium text-primary underline"
                  >
                    View sync status
                  </Link>,
                ]}
              />
            ) : (
              groups.map((g) => (
                <section key={g.key} aria-label={g.label} className="space-y-1">
                  <h3 className="flex items-center gap-2 text-sm font-semibold">
                    {isProviderId(g.source) ? (
                      <ProviderMark provider={g.source} className="size-6" />
                    ) : null}
                    <span>{g.name}</span>
                    <span className="font-normal text-muted-foreground">· {g.project}</span>
                    {g.demo ? (
                      <StatusBadge health={{ kind: "demo", text: STATUS_WORDS.demo }} />
                    ) : null}
                  </h3>
                  {g.demo ? (
                    <p className="text-xs text-muted-foreground">{DEMO_FEED_TEXT}</p>
                  ) : null}
                  <div className={FRAME}>
                    <Table aria-label={`Data feeds of ${g.label}`}>
                      <TableHeader className="bg-muted/50">
                        <TableRow>
                          {[
                            "Data feed",
                            "Last complete sync",
                            "Covered through",
                            "Next sync",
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
                        {g.streams.map((s) => (
                          <TableRow key={`${s.source}/${s.stream}`}>
                            <TableCell className={`${CELL} font-mono text-xs`}>
                              {s.stream}
                            </TableCell>
                            {g.demo ? (
                              // P24.32: loaded once, never synced; the load time is the title
                              <TableCell
                                className={CELL}
                                {...(s.last_complete_pull === null
                                  ? {}
                                  : { title: `Loaded ${ageTitle(s.last_complete_pull)}` })}
                              >
                                Sample data
                              </TableCell>
                            ) : (
                              <TableCell className={CELL}>
                                {s.last_complete_pull === null ? (
                                  "not yet"
                                ) : (
                                  <When value={s.last_complete_pull} />
                                )}
                              </TableCell>
                            )}
                            <TableCell className={CELL}>{s.covered_through ?? ""}</TableCell>
                            <TableCell className={CELL}>
                              {g.demo ? (
                                "Never"
                              ) : s.next_due === null ? (
                                ""
                              ) : (
                                <When value={s.next_due} />
                              )}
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
                </section>
              ))
            )}
            <h3 className="text-sm font-semibold">
              Gaps (<span className="font-mono">meta.gaps</span>)
            </h3>
            {f.gaps.length === 0 ? (
              <p className="text-sm text-muted-foreground">No gap is recorded here.</p>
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
      </div>
    </section>
  );
}

/** A SQL console run's result or refusal, and the project it ran on. */
interface Outcome {
  project: string;
  result: QueryRows | null;
  error: string | null;
}

function SqlConsole({
  project,
  scope,
  initialSql,
}: {
  project: string;
  scope: string;
  initialSql?: string | undefined;
}) {
  const client = useApi();
  const id = useId();
  const [sql, setSql] = useState(initialSql ?? DEFAULT_SQL);
  const [maxRows, setMaxRows] = useState("200");
  // P20 review r2: the outcome belongs to the project it ran on. The console stays mounted on the other
  // tabs, so a project chosen there (or a query that ends after the change) must not leave another
  // project's rows or refusal under the new scope chip.
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [busy, setBusy] = useState(false);
  const shown = outcome?.project === project ? outcome : null;
  const result = shown?.result ?? null;
  const error = shown?.error ?? null;

  async function run(event: SyntheticEvent) {
    event.preventDefault();
    const ranOn = project;
    setOutcome(null);
    const rows = Number(maxRows);
    if (!Number.isInteger(rows) || rows < 1 || rows > 1000) {
      setOutcome({
        project: ranOn,
        result: null,
        error: "Max rows must be a whole number from 1 to 1000.",
      });
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/data/sql", {
      body: { project: ranOn, sql, max_rows: rows },
    });
    setBusy(false);
    if (data === undefined) {
      setOutcome({
        project: ranOn,
        result: null,
        error: errorMessage(failure, "The query could not be run."),
      });
      return;
    }
    setOutcome({ project: ranOn, result: data, error: null });
  }

  return (
    <section aria-labelledby={`${id}-heading`} data-testid="data-pane" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={`${id}-heading`} className="text-lg font-semibold">
          SQL console
        </h2>
        <ScopeChip label={scope} />
      </div>
      <p className="text-sm text-muted-foreground">
        Read-only: the query runs in the same sandbox as an agent&apos;s, on the published snapshot
        and filtered to the chosen project.
      </p>
      <form className="space-y-2" onSubmit={(e) => void run(e)}>
        <div className="space-y-1">
          <label htmlFor={`${id}-sql`} className="block text-sm font-medium">
            SQL
          </label>
          <textarea
            id={`${id}-sql`}
            className="min-h-28 w-full rounded-md border-2 border-input bg-card p-2 font-mono text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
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
 * The empty Data page (P13.18, V-01): with a connected source it says the first sync hasn't finished
 * and links to its sync status; "Connect a source" only when nothing is connected.
 */
function NoDataYet({ connections }: { connections: readonly ConnectionSummary[] | undefined }) {
  if (connections === undefined) return null;
  const connected = connections.filter((c) => c.credential_set);
  const [first] = connected;
  if (first === undefined) {
    return (
      <EmptyState
        icon={DatabaseIcon}
        title="No data yet"
        ask="Ask your agent to connect your first source."
        steps={[
          <Button key="connect" asChild>
            <Link to="/connections">Connect a source</Link>
          </Button>,
          <Link key="agent" to="/agents" className="font-medium text-primary underline">
            Connect your agent
          </Link>,
        ]}
      >
        No data yet. Connect a source and MIA starts the first sync; tables appear here after it.
      </EmptyState>
    );
  }
  return (
    <EmptyState
      icon={DatabaseIcon}
      title="The first sync is running"
      ask="Ask your agent to read the sync status and tell you when the first tables arrive."
      steps={[
        <Button key="status" asChild>
          {connected.length === 1 ? (
            <Link to="/connections/$connectionId" params={{ connectionId: first.connection_id }}>
              View sync status
            </Link>
          ) : (
            <Link to="/connections">View sync status</Link>
          )}
        </Button>,
      ]}
    >
      {connected.length === 1
        ? `${first.display_name} is connected. Its first sync hasn't finished yet; tables appear here when it does.`
        : `${String(connected.length)} sources are connected. Their first sync hasn't finished yet; tables appear here when it does.`}
    </EmptyState>
  );
}

/**
 * The Data page (P20.05): a three-pane explorer on the Tables tab (schema tree, the selected table's
 * preview with the statement it ran and its provenance, the column notes), the freshness of every feed
 * grouped by connection on the Freshness tab, and a read-only SQL console on the SQL tab. The tab, the
 * scope and the selection live in the URL. It shows what the warehouse holds and computes nothing (U-01).
 */
export function DataPage({ search: given = {} }: { search?: DataSearch } = {}) {
  // The router keeps unknown raw values next to the validated ones (a root without validateSearch), so
  // the page reads only what parseDataSearch accepts: `?tab=bogus` opens Tables.
  const search = parseDataSearch({ ...given });
  const catalog = useDataCatalog();
  const connections = useConnections();
  // P20.06: the dates the demo covers, once a demo load fixed them
  const demoDates = demoWindowLabel(useSetupState(true).data?.demo);
  const navigate = useNavigate();
  const data = catalog.data;
  const project = search.project ?? PORTFOLIO;
  // P20.11: only under All projects or a demo project's scope, never a real project's
  const demoWindow = showsDemoWindow(connections.data, project) ? demoDates : null;
  const tab: DataTab = search.tab ?? (search.sql === undefined ? "tables" : "sql");
  const scope = scopeLabel(data?.projects ?? [], project);
  const connected =
    connections.data === undefined
      ? undefined
      : new Set(connections.data.filter((c) => c.credential_set).map((c) => c.source));
  // P24.96: the demo's tables read Sample data, never a last sync
  const sample = sampleSources(connections.data, useSettings().data?.outbound);
  const chosenSample = isSampleTable(
    data?.tables.find((t) => t.table === search.table),
    sample,
  );

  function update(patch: SearchPatch) {
    // from the router's current search, not this render's: two quick changes both land
    void navigate({
      to: "/data",
      search: (prev: Record<string, unknown>) => parseDataSearch({ ...prev, ...patch }),
      replace: true,
    });
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold">Data explorer</h1>
          <p className="text-sm text-muted-foreground">
            Browse tables, check how fresh each source is, and run read-only SQL: exactly what your
            agent sees.
          </p>
          {demoWindow === null ? null : (
            <p className="text-xs text-muted-foreground" data-demo-window="">
              {demoWindow}
            </p>
          )}
          {data?.generation === null || data === undefined ? null : (
            <p className="text-xs text-muted-foreground">{publishedText(data.published_at)}.</p>
          )}
        </div>
      </div>
      <PublishBanner warehouse={connections.data?.[0]?.warehouse} />
      <QueryFallback query={catalog} label="the data catalog" />
      {data === undefined ? null : data.generation === null ? (
        <NoDataYet connections={connections.data} />
      ) : (
        <Tabs
          value={tab}
          onValueChange={(value) => {
            if (isOneOf(TABS, value)) update({ tab: value });
          }}
        >
          <TabsList variant="line" aria-label="Data views">
            <TabsTrigger value="tables">Tables</TabsTrigger>
            <TabsTrigger value="freshness">Freshness</TabsTrigger>
            <TabsTrigger value="sql">SQL</TabsTrigger>
          </TabsList>
          <TabsContent value="tables">
            <div className="grid gap-3 lg:grid-cols-[minmax(0,18rem)_minmax(0,1fr)_minmax(0,17rem)]">
              <SchemaTree
                tables={data.tables}
                selected={search.table}
                search={search}
                scope={scope}
                connected={connected}
                sample={sample}
                onSearch={update}
              />
              {search.table === undefined ? (
                <ChooseTable scope={scope} />
              ) : (
                <>
                  <PreviewPane
                    table={search.table}
                    project={project}
                    scope={scope}
                    publishedAt={data.published_at}
                    sample={chosenSample}
                  />
                  <NotesPane table={search.table} scope={scope} sample={chosenSample} />
                </>
              )}
            </div>
          </TabsContent>
          <TabsContent value="freshness">
            <FreshnessPanel project={project} scope={scope} projects={data.projects} />
          </TabsContent>
          {/* P20 review r1: the console stays mounted (hidden) on the other tabs, so a look at Tables or
              Freshness keeps the draft, the row limit and the result */}
          <TabsContent value="sql" forceMount hidden={tab !== "sql"}>
            <SqlConsole
              key={search.sql ?? ""}
              project={project}
              scope={scope}
              initialSql={search.sql}
            />
          </TabsContent>
        </Tabs>
      )}
    </section>
  );
}
