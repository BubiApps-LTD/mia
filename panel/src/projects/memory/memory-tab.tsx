// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type ReactNode, useDeferredValue, useId, useState } from "react";

import type {
  MemoryIndexNote,
  MemoryNoteView,
  MemoryOverview,
  MemorySearchHit,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useMemoryNote, useMemorySearch, useProjectMemory } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { ListSearch, NoMatches } from "@/components/list-search";
import { QueryFallback } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { renderMarkdown } from "@/projects/memory/markdown";
import { NoteEditor } from "@/projects/memory/memory-editor";
import { DeleteArchivedNote, HistoryDrawer } from "@/projects/memory/memory-history";
import { MemoryImport } from "@/projects/memory/memory-import";
import { MemoryReview } from "@/projects/memory/memory-review";

// P19.01 (docs/panel/panel.md#memory-tab): the project's Memory tab. At a glance: what the memory holds
// (the index grouped by kind), who wrote each note, what needs the owner's attention (badges) and how
// full it is (the usage line); the reader shows one note, `?note=<slug>` in the URL. The editor
// (P19.02, `?edit=true`), history (P19.03, `?history=true`), confirm and the review queue (P19.04,
// `?review=true`, memory-review.tsx) add their actions here.

/** The eight hubs in their fixed order, with what each one holds (the backend's templates). */
const HUBS = [
  { kind: "overview", label: "Overview", holds: "What the app is for, audience, business model" },
  { kind: "product", label: "Product", holds: "Features, releases, paywall and onboarding" },
  { kind: "ads", label: "Ads", holds: "Networks, campaign naming, what was tried and why" },
  {
    kind: "revenue",
    label: "Revenue",
    holds: "Monetisation, products and prices, source of truth",
  },
  { kind: "data-notes", label: "Data notes", holds: "Missing sources, known gaps, event meanings" },
  { kind: "decisions", label: "Decisions", holds: "Dated decisions and why they were taken" },
  { kind: "glossary", label: "Glossary", holds: "Terms, campaign codes and event names" },
  { kind: "conventions", label: "Conventions", holds: "Your own rules for agents on this project" },
] as const;

const HUB_ORDER: readonly string[] = HUBS.map((h) => h.kind);
const WARN_RATIO = 0.8;

type BadgeVariant = "muted" | "warning" | "info";

/** A flag of the generated index as the badge the owner reads. */
function flagBadge(flag: string): { label: string; variant: BadgeVariant } {
  if (flag === "unconfirmed") return { label: "Unconfirmed", variant: "muted" };
  if (flag === "changed since confirmed")
    return { label: "Changed since confirmed", variant: "warning" };
  if (flag === "stale") return { label: "Needs review", variant: "warning" };
  if (flag === "pending review") return { label: "Pending review", variant: "info" };
  const superseded = /^superseded by \[\[(.+)\]\]$/.exec(flag);
  if (superseded !== null)
    return { label: `Superseded by ${superseded[1] ?? ""}`, variant: "muted" };
  return { label: flag, variant: "muted" };
}

/** Who wrote the current revision: you (a person in the panel), the agent's client, an import or MIA. */
function authorMark(note: { author_kind: string; client_name: string | null }): string {
  if (note.author_kind === "owner") return "you";
  if (note.author_kind === "import") return "an import";
  if (note.author_kind === "agent") return note.client_name ?? "an agent";
  return note.client_name ?? "MIA";
}

function Badges({ flags }: { flags: readonly string[] }) {
  if (flags.length === 0) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {flags.map((flag) => {
        const { label, variant } = flagBadge(flag);
        return (
          <Badge key={flag} variant={variant}>
            {label}
          </Badge>
        );
      })}
    </span>
  );
}

function NoteLink({
  projectId,
  slug,
  children,
  className,
}: {
  projectId: string;
  slug: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <Link
      to="/projects/$projectId/memory"
      params={{ projectId }}
      search={{ note: slug }}
      // the open note's row is the current page (aria-current, set by the router)
      activeOptions={{ exact: true, includeSearch: true }}
      className={className}
    >
      {children}
    </Link>
  );
}

export function MemoryTab({
  projectId,
  note,
  edit = false,
  kind,
  history = false,
  review = false,
}: {
  projectId: string;
  note: string | undefined;
  edit?: boolean;
  kind?: string | undefined;
  history?: boolean;
  review?: boolean;
}) {
  const memory = useProjectMemory(projectId);
  const [query, setQuery] = useState("");
  const [importing, setImporting] = useState(false);
  const deferred = useDeferredValue(query);
  if (memory.data === undefined) return <QueryFallback query={memory} label="the memory" />;
  const overview = memory.data;
  // a held first write counts too: the owner reviews it here before any note is saved (P19 review r1)
  const empty =
    overview.notes.length === 0 && overview.archived.length === 0 && overview.usage.to_review === 0;
  const editor = edit ? (
    <NoteEditor
      projectId={projectId}
      slug={note}
      kind={kind}
      overview={overview}
      key={`${note ?? "+new"}:${kind ?? ""}`}
    />
  ) : null;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-end gap-4">
        <div className="flex flex-wrap gap-2">
          {empty ? null : (
            // P19.04: the review queue (held agent writes, unconfirmed and stale notes)
            <Link
              to="/projects/$projectId/memory"
              params={{ projectId }}
              search={{ review: true }}
              activeOptions={{ exact: true, includeSearch: true }}
              className={cn(
                buttonVariants({ variant: "outline", size: "sm" }),
                "aria-[current=page]:bg-accent",
              )}
            >
              {`Review (${String(overview.usage.to_review)})`}
            </Link>
          )}
          {importing ? null : (
            // P19.07: bring in Markdown or an Obsidian vault (the same import as memory_import)
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setImporting(true);
              }}
            >
              Import Markdown
            </Button>
          )}
          {empty ? null : (
            // P19.06: the memory as an Obsidian vault (the same files as memory_export)
            <a
              href={`/api/projects/${encodeURIComponent(projectId)}/memory/export`}
              download
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              Export as Obsidian vault
            </a>
          )}
          {edit ? null : (
            <Link
              to="/projects/$projectId/memory"
              params={{ projectId }}
              search={{ edit: true }}
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              New note
            </Link>
          )}
        </div>
      </div>
      {importing ? (
        <MemoryImport
          projectId={projectId}
          onClose={() => {
            setImporting(false);
          }}
        />
      ) : null}
      {empty && editor === null ? (
        <StartCards projectId={projectId} />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <div className="space-y-4">
            <ListSearch query={query} onChange={setQuery} label="Search notes" />
            {deferred.trim() === "" ? (
              <NoteIndex projectId={projectId} overview={overview} />
            ) : (
              <SearchResults projectId={projectId} query={deferred} />
            )}
          </div>
          {editor ??
            (review ? (
              <MemoryReview projectId={projectId} overview={overview} />
            ) : note === undefined ? (
              <p className="text-sm text-muted-foreground">
                Choose a note to read it. Agents get the overview, this index and the latest runlog
                lines at the start of every conversation; the rest they read when they need it.
              </p>
            ) : (
              <Reader projectId={projectId} slug={note} history={history} key={note} />
            ))}
        </div>
      )}
      <Usage usage={overview.usage} />
    </div>
  );
}

/**
 * The byte and note budget in the tab footer (P24.05, ux-audit X-13): an operational limit, useful only
 * near the cap, so the bar and a warning appear only past `WARN_RATIO`.
 */
function Usage({ usage }: { usage: MemoryOverview["usage"] }) {
  const ratio = Math.max(
    usage.bytes_limit > 0 ? usage.bytes_used / usage.bytes_limit : 0,
    usage.note_limit > 0 ? usage.notes / usage.note_limit : 0,
  );
  const near = ratio > WARN_RATIO;
  const fmt = (n: number) => n.toLocaleString("en-US");
  return (
    <section aria-label="Memory usage" className="max-w-md space-y-1.5 border-t border-border pt-3">
      {near ? (
        <p role="status" className="text-sm font-medium">
          The memory is almost full. Archive notes you no longer need, or ask your agent to shorten
          them.
        </p>
      ) : null}
      <p className="text-sm text-muted-foreground">
        {`${fmt(usage.bytes_used)} of ${fmt(usage.bytes_limit)} bytes · ${fmt(usage.notes)} of ${fmt(usage.note_limit)} notes`}
      </p>
      {near ? (
        <div className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
          <div
            data-testid="memory-usage-bar"
            data-level="warning"
            className="h-full rounded-full bg-warning"
            style={{ width: `${String(Math.min(100, Math.round(ratio * 100)))}%` }}
          />
        </div>
      ) : null}
    </section>
  );
}

function StartCards({ projectId }: { projectId: string }) {
  const id = useId();
  return (
    <section className="space-y-3" aria-labelledby={id}>
      <div className="space-y-1">
        <h2 id={id} className="text-lg font-semibold">
          No notes yet
        </h2>
        <p className="max-w-prose text-sm text-muted-foreground">
          Agents with the memory permission write what they learn about this project here, so the
          next conversation starts with it. A project's memory has these eight pages, plus topic
          notes and a runlog of what each conversation did.
        </p>
      </div>
      <ul aria-label="Start with…" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {HUBS.map((hub) => (
          <li key={hub.kind} className="rounded-lg border bg-card p-4">
            <h3 className="text-sm font-semibold">
              <Link
                to="/projects/$projectId/memory"
                params={{ projectId }}
                search={{ edit: true, kind: hub.kind }}
                className="hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              >
                Start with {hub.label}
              </Link>
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">{hub.holds}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

const ROW_CLASS =
  "block rounded-md px-3 py-2 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:bg-accent";

function IndexRow({ projectId, row }: { projectId: string; row: MemoryIndexNote }) {
  return (
    <li>
      <NoteLink projectId={projectId} slug={row.slug} className={ROW_CLASS}>
        <span className="block font-medium">{row.title}</span>
        <span className="block text-sm text-muted-foreground">{row.summary}</span>
        <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
          <span>
            Updated {row.updated} · by {authorMark(row)}
          </span>
          <Badges flags={row.flags} />
        </span>
      </NoteLink>
    </li>
  );
}

function NoteIndex({ projectId, overview }: { projectId: string; overview: MemoryOverview }) {
  const hubs = overview.notes
    .filter((n) => HUB_ORDER.includes(n.kind))
    .sort((a, b) => HUB_ORDER.indexOf(a.kind) - HUB_ORDER.indexOf(b.kind));
  const groups = [
    { label: "Hubs", rows: hubs },
    { label: "Topics", rows: overview.notes.filter((n) => n.kind === "topic") },
    { label: "Runlog", rows: overview.notes.filter((n) => n.kind === "runlog") },
    { label: "Archived", rows: overview.archived },
  ].filter((g) => g.rows.length > 0);
  return (
    <nav aria-label="Memory notes" className="space-y-4">
      {groups.map((group) => (
        <div key={group.label} className="space-y-1">
          <h3 className="px-3 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            {group.label}
          </h3>
          <ul aria-label={group.label} className="space-y-0.5">
            {group.rows.map((row) => (
              <IndexRow key={row.slug} projectId={projectId} row={row} />
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function SearchResults({ projectId, query }: { projectId: string; query: string }) {
  const search = useMemorySearch(projectId, query);
  if (search.data === undefined) return <QueryFallback query={search} label="the search" />;
  if (search.data.hits.length === 0) return <NoMatches query={query} />;
  return (
    <nav aria-label="Memory notes">
      <ul aria-label="Search results" className="space-y-0.5">
        {search.data.hits.map((hit: MemorySearchHit) => (
          <li key={hit.slug}>
            <NoteLink projectId={projectId} slug={hit.slug} className={ROW_CLASS}>
              <span className="flex items-center gap-2 font-medium">
                {hit.title}
                {hit.status === "archived" ? <Badge variant="muted">Archived</Badge> : null}
              </span>
              <span className="block text-sm text-muted-foreground">{hit.line}</span>
            </NoteLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function provenance(note: MemoryNoteView): string {
  const parts = [
    `Revision r${String(note.revision)}`,
    `updated ${note.updated_at.slice(0, 10)}`,
    `by ${authorMark(note)}`,
    note.confirmed ? "confirmed" : "not confirmed",
  ];
  if (note.as_of !== null) parts.push(`facts as of ${note.as_of}`);
  if (note.verified_at !== null) parts.push(`verified ${note.verified_at.slice(0, 10)}`);
  return parts.join(" · ");
}

function Reader({
  projectId,
  slug,
  history,
}: {
  projectId: string;
  slug: string;
  history: boolean;
}) {
  const read = useMemoryNote(projectId, slug);
  const titleId = useId();
  if (read.data === undefined)
    return <QueryFallback query={read} label="the note" shape="detail" />;
  const note = read.data.notes[0];
  if (note === undefined) return null;
  const wikilink = (target: string, label: string) => (
    <NoteLink projectId={projectId} slug={target} className="text-primary underline">
      {label}
    </NoteLink>
  );
  return (
    <article aria-labelledby={titleId} className="min-w-0 space-y-4">
      <header className="space-y-2">
        <h2 id={titleId} className="text-xl font-semibold">
          {note.title}
        </h2>
        <p className="text-muted-foreground">{note.summary}</p>
        <p className="text-xs text-muted-foreground">{provenance(note)}</p>
        <Badges flags={note.flags} />
        <NoteActions projectId={projectId} note={note} />
        <HistoryDrawer projectId={projectId} note={note} open={history} />
      </header>
      <div className="memory-prose max-w-prose space-y-3 text-sm leading-6 [&_a]:text-primary [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_code]:font-mono [&_h3]:text-lg [&_h3]:font-semibold [&_h4]:font-semibold [&_h5]:font-medium [&_h6]:font-medium [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_ul]:list-disc [&_ul]:pl-5">
        {renderMarkdown(note.body, { wikilink })}
      </div>
      {note.backlinks.length === 0 ? null : (
        <footer className="space-y-1 border-t pt-3">
          <h3 className="text-sm font-semibold">Linked from</h3>
          <ul aria-label="Linked from" className="flex flex-wrap gap-x-3 text-sm">
            {note.backlinks.map((from) => (
              <li key={from}>{wikilink(from, from)}</li>
            ))}
          </ul>
        </footer>
      )}
    </article>
  );
}

/**
 * Edit, History (P19.03), Confirm (P19.04: an active note no person confirmed at this revision), archive or
 * restore (both reversible, so no confirm step) and, for an archived note, Delete after its slug is typed.
 */
function NoteActions({ projectId, note }: { projectId: string; note: MemoryNoteView }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const action = note.status === "active" ? "archive" : "restore";
  const confirmable = note.status === "active" && note.kind !== "runlog" && !note.confirmed;

  async function confirm() {
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/notes/{slug}/confirm",
      {
        params: { path: { project_id: projectId, slug: note.slug } },
        body: { base_revision: note.revision },
      },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The note was not confirmed."));
      return;
    }
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
  }

  async function run() {
    setBusy(true);
    setError(null);
    const params = { path: { project_id: projectId, slug: note.slug } };
    const body = { base_revision: note.revision };
    const { data, error: failure } =
      action === "archive"
        ? await client.POST("/api/projects/{project_id}/memory/notes/{slug}/archive", {
            params,
            body,
          })
        : await client.POST("/api/projects/{project_id}/memory/notes/{slug}/restore", {
            params,
            body,
          });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, `The note was not ${action}d.`));
      return;
    }
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
  }

  return (
    <div className="space-y-2">
      <div role="group" aria-label="Note actions" className="flex flex-wrap gap-2">
        {note.status === "active" && note.kind !== "runlog" ? (
          <Link
            to="/projects/$projectId/memory"
            params={{ projectId }}
            search={{ note: note.slug, edit: true }}
            className={buttonVariants({ variant: "outline", size: "sm" })}
          >
            Edit
          </Link>
        ) : null}
        <Link
          to="/projects/$projectId/memory"
          params={{ projectId }}
          search={{ note: note.slug, history: true }}
          className={buttonVariants({ variant: "outline", size: "sm" })}
        >
          History
        </Link>
        {confirmable ? (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => {
              void confirm();
            }}
          >
            Confirm
          </Button>
        ) : null}
        {note.kind === "runlog" ? null : (
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => {
              void run();
            }}
          >
            {action === "archive" ? "Archive" : "Restore"}
          </Button>
        )}
        {note.status === "archived" ? (
          <DeleteArchivedNote projectId={projectId} note={note} />
        ) : null}
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}
