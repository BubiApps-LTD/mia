// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type SyntheticEvent, useId, useState } from "react";

import type { MemoryNoteView, MemoryRevisionView } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useMemoryHistory } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { QueryFallback } from "@/components/states";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { lineDiff, revisionText, sideBySide } from "@/projects/memory/editing";
import { sourceWords } from "@/projects/memory/sources";
import { parseRepoSource } from "@/projects/repo-source";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

// P19.03 (docs/panel/panel.md#memory-tab): every change to a note can be inspected and undone in two
// clicks. The history drawer (`?history=true`) lists the kept revisions newest first with who wrote them,
// why and from which sources, shows the chosen revision side by side with the one before, and "Restore
// this version" writes a new revision that copies it (a revert with a required reason; history is never
// rewritten). An archived note can be deleted for good after its slug is typed.

/** Who wrote a revision: you, the agent's client (with its token or client ID), an import or MIA. */
function revisionAuthor(r: MemoryRevisionView): string {
  if (r.author_kind === "owner") return "you";
  if (r.author_kind === "import") return "an import";
  if (r.author_kind === "agent") return r.client_name ?? r.actor ?? "an agent";
  return r.client_name ?? "MIA";
}

function when(iso: string): string {
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

/** A source as the owner can follow it: `sql:` opens the Data page's console, `repo:` the cited file on
 * the Repos tab; any other source is plain text, the default one in words (P24.69). */
export function Source({ projectId, source }: { projectId: string; source: string }) {
  const className = "text-primary underline";
  if (source.startsWith("sql:")) {
    const rest = source.slice(4).trim();
    // a bare token is an agent's query ID: its SQL is not kept, so the console shows the ID as a comment
    const sql = /\s/.test(rest)
      ? rest
      : `-- ${source}: an agent's query ID; MIA keeps no copy of its SQL\n`;
    return (
      <Link to="/data" search={{ sql, project: projectId }} className={className}>
        {source}
      </Link>
    );
  }
  const cited = parseRepoSource(source);
  if (cited !== null) {
    // P19.10: the Repos tab opens on the cited repository and file
    return (
      <Link
        to="/projects/$projectId/repos"
        params={{ projectId }}
        search={
          cited.path === undefined ? { repo: cited.repo } : { repo: cited.repo, path: cited.path }
        }
        className={className}
      >
        {source}
      </Link>
    );
  }
  // P24.69: the default source reads in words; any other stays the agent's text, verbatim (S-08)
  return <span>{sourceWords(source)}</span>;
}

function diffName(before: MemoryRevisionView | undefined, after: MemoryRevisionView): string {
  return before === undefined
    ? `Revision r${String(after.revision)}, the first one`
    : `Changes from r${String(before.revision)} to r${String(after.revision)}`;
}

/**
 * P24.05 (ux-audit X-11): the inline (unified) diff, the default: every line once, removed and added
 * lines marked with a sign and words, never by colour alone. Agent text is plain text here.
 */
function Inline({
  before,
  after,
}: {
  before: MemoryRevisionView | undefined;
  after: MemoryRevisionView;
}) {
  const lines = lineDiff(before === undefined ? "" : revisionText(before), revisionText(after));
  return (
    <ol
      aria-label={diffName(before, after)}
      className="rounded-md border py-1 font-mono text-xs leading-5"
    >
      {lines.map((line, i) => (
        <li
          key={i}
          data-op={line.op}
          className={cn(
            "flex gap-2 px-2 break-words whitespace-pre-wrap",
            line.op === "-" && "bg-destructive/15",
            line.op === "+" && "bg-success/15",
          )}
        >
          <span aria-hidden="true" className="w-3 shrink-0 text-muted-foreground">
            {line.op === " " ? "" : line.op}
          </span>
          <span className="min-w-0">
            {line.op === "-" ? <span className="sr-only">Removed: </span> : null}
            {line.op === "+" ? <span className="sr-only">Added: </span> : null}
            {line.text}
          </span>
        </li>
      ))}
    </ol>
  );
}

function SideBySide({
  before,
  after,
}: {
  before: MemoryRevisionView | undefined;
  after: MemoryRevisionView;
}) {
  const rows = sideBySide(before === undefined ? "" : revisionText(before), revisionText(after));
  const cell = "w-1/2 px-2 align-top font-mono text-xs leading-5 whitespace-pre-wrap break-words";
  return (
    <Table className="w-full table-fixed border-collapse rounded-md border">
      <TableCaption className="sr-only">{diffName(before, after)}</TableCaption>
      <TableHeader>
        <TableRow className="border-b text-left text-xs text-muted-foreground">
          <TableHead scope="col" className="px-2 py-1 font-medium whitespace-normal">
            {before === undefined ? "Before (none)" : `r${String(before.revision)}`}
          </TableHead>
          <TableHead
            scope="col"
            className="px-2 py-1 font-medium whitespace-normal"
          >{`r${String(after.revision)}`}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row, i) => (
          <TableRow key={i} data-change={row.change}>
            <TableCell
              className={cn(
                "whitespace-normal",
                cell,
                (row.change === "removed" || row.change === "changed") && "bg-destructive/15",
              )}
            >
              {row.left === null ? null : (
                <>
                  {row.change === "same" ? null : <span className="sr-only">Removed: </span>}
                  {row.left}
                </>
              )}
            </TableCell>
            <TableCell
              className={cn(
                "whitespace-normal",
                cell,
                (row.change === "added" || row.change === "changed") && "bg-success/15",
              )}
            >
              {row.right === null ? null : (
                <>
                  {row.change === "same" ? null : <span className="sr-only">Added: </span>}
                  {row.right}
                </>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function RestoreForm({
  projectId,
  slug,
  revision,
  current,
  onDone,
}: {
  projectId: string;
  slug: string;
  revision: number;
  current: number;
  onDone: (written: number) => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (reason.trim() === "") {
      setError("Say why you restore this version.");
      return;
    }
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/notes/{slug}/revert",
      {
        params: { path: { project_id: projectId, slug } },
        body: { revision, base_revision: current, reason: reason.trim() },
      },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The version was not restored."));
      return;
    }
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
    onDone(data.note.revision);
  }

  return (
    <form className="space-y-2" onSubmit={(e) => void submit(e)} noValidate>
      <Field
        label="Why restore this version?"
        hint="Required. Kept with the new revision; the newer revisions stay in the history."
      >
        {(id, hintId) => (
          <Textarea
            id={id}
            aria-describedby={hintId}
            maxLength={500}
            required
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit" disabled={busy}>
        {`Restore r${String(revision)}`}
      </Button>
    </form>
  );
}

function RevisionDetail({
  projectId,
  slug,
  revision,
  before,
  current,
  view,
  setView,
}: {
  projectId: string;
  slug: string;
  revision: MemoryRevisionView;
  before: MemoryRevisionView | undefined;
  current: number;
  /** The diff view, kept while another revision is chosen. */
  view: "inline" | "side";
  setView: (view: "inline" | "side") => void;
}) {
  const [restoring, setRestoring] = useState(false);
  const [restored, setRestored] = useState<string | null>(null);
  const id = useId();
  return (
    <section aria-labelledby={id} className="min-w-0 space-y-3">
      <h3 id={id} className="font-semibold">
        {`Revision r${String(revision.revision)}`}
      </h3>
      {restored === null ? null : (
        <p role="status" className="text-sm">
          {restored}
        </p>
      )}
      <div role="group" aria-label="Diff view" className="flex gap-1">
        {(
          [
            ["inline", "Inline"],
            ["side", "Side by side"],
          ] as const
        ).map(([key, label]) => (
          <Button
            key={key}
            variant={view === key ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={view === key}
            onClick={() => {
              setView(key);
            }}
          >
            {label}
          </Button>
        ))}
      </div>
      {view === "inline" ? (
        <Inline before={before} after={revision} />
      ) : (
        <SideBySide before={before} after={revision} />
      )}
      {revision.revision === current ? (
        <p className="text-sm text-muted-foreground">This is the current version.</p>
      ) : restoring ? (
        <RestoreForm
          projectId={projectId}
          slug={slug}
          revision={revision.revision}
          current={current}
          onDone={(written) => {
            setRestoring(false);
            setRestored(`Restored r${String(revision.revision)} as r${String(written)}.`);
          }}
        />
      ) : (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setRestoring(true);
            setRestored(null);
          }}
        >
          Restore this version
        </Button>
      )}
    </section>
  );
}

function RevisionList({
  projectId,
  revisions,
  selected,
  onSelect,
}: {
  projectId: string;
  revisions: readonly MemoryRevisionView[];
  selected: number;
  onSelect: (revision: number) => void;
}) {
  return (
    <ol aria-label="Revisions" className="space-y-1">
      {revisions.map((r) => (
        <li key={r.revision} className="rounded-md border p-2 text-sm">
          <Button
            variant={r.revision === selected ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={r.revision === selected}
            className="h-auto w-full justify-start px-1 py-0.5 text-left font-medium"
            onClick={() => {
              onSelect(r.revision);
            }}
          >
            {`r${String(r.revision)} · ${r.action}${r.reverted_from === null ? "" : ` of r${String(r.reverted_from)}`}`}
          </Button>
          <p className="px-1 text-xs text-muted-foreground">
            {`${when(r.created_at)} · by ${revisionAuthor(r)}`}
          </p>
          {r.reason === null ? null : <p className="px-1 text-xs">{`Reason: ${r.reason}`}</p>}
          {r.sources.length === 0 ? null : (
            <ul
              aria-label={`Sources of r${String(r.revision)}`}
              className="flex flex-wrap gap-x-2 px-1 text-xs"
            >
              {r.sources.map((s) => (
                <li key={s}>
                  <Source projectId={projectId} source={s} />
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ol>
  );
}

function HistoryBody({
  projectId,
  slug,
  initial,
}: {
  projectId: string;
  slug: string;
  /** P24.19: the revision to open on (from the URL); the current one when absent or not kept. */
  initial: number | undefined;
}) {
  const history = useMemoryHistory(projectId, slug, true);
  const [chosen, setChosen] = useState<number | null>(initial ?? null);
  const [view, setView] = useState<"inline" | "side">("inline");
  if (history.data === undefined) return <QueryFallback query={history} label="the history" />;
  const { revisions, current_revision: current } = history.data;
  const selected =
    chosen !== null && revisions.some((r) => r.revision === chosen) ? chosen : current;
  const index = revisions.findIndex((r) => r.revision === selected);
  const revision = revisions[index];
  if (revision === undefined)
    return (
      <p className="px-4 pb-4 text-sm text-muted-foreground">
        No revisions kept yet. Every later change by you or an agent is kept here as a revision.
      </p>
    );
  // newest first: the revision before is the next one down the list (gaps are pruned revisions)
  const before = revisions[index + 1];
  return (
    <div className="grid min-h-0 gap-4 overflow-y-auto px-4 pb-4 md:grid-cols-[minmax(0,16rem)_minmax(0,1fr)]">
      <RevisionList
        projectId={projectId}
        revisions={revisions}
        selected={selected}
        onSelect={setChosen}
      />
      <RevisionDetail
        key={selected}
        projectId={projectId}
        slug={slug}
        revision={revision}
        before={before}
        current={current}
        view={view}
        setView={setView}
      />
    </div>
  );
}

/** The note's history drawer; open while the URL says `history=true`, closing drops it from the URL. */
export function HistoryDrawer({
  projectId,
  note,
  open,
  revision,
}: {
  projectId: string;
  note: MemoryNoteView;
  open: boolean;
  /** P24.19: open on this revision (`?revision=`), e.g. from a History row's "View diff". */
  revision?: number | undefined;
}) {
  const navigate = useNavigate();
  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next)
          void navigate({
            to: "/projects/$projectId/memory",
            params: { projectId },
            search: { note: note.slug },
          });
      }}
    >
      <SheetContent className="w-full sm:max-w-4xl">
        <SheetHeader>
          <SheetTitle>{`History of ${note.title}`}</SheetTitle>
          <SheetDescription>
            Every kept revision, newest first. Choose one to compare it with the one before;
            restoring writes a new revision and keeps the history.
          </SheetDescription>
        </SheetHeader>
        {open ? (
          <HistoryBody
            projectId={projectId}
            slug={note.slug}
            initial={revision}
            key={revision ?? "current"}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

/** Delete an archived note with its revisions, for good: enabled once its slug is typed. */
export function DeleteArchivedNote({
  projectId,
  note,
}: {
  projectId: string;
  note: MemoryNoteView;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const matches = typed.trim() === note.slug;

  async function remove() {
    setError(null);
    const { error: failure, response } = await client.DELETE(
      "/api/projects/{project_id}/memory/notes/{slug}",
      {
        params: {
          path: { project_id: projectId, slug: note.slug },
          query: { base_revision: note.revision },
        },
      },
    );
    if (!response.ok) {
      setError(errorMessage(failure, "The note was not deleted."));
      return;
    }
    await navigate({ to: "/projects/$projectId/memory", params: { projectId }, search: {} });
    void queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
  }

  return (
    <>
      <AlertDialog
        onOpenChange={() => {
          setTyped("");
        }}
      >
        <AlertDialogTrigger asChild>
          <Button variant="destructive" size="sm">
            Delete
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{`Delete ${note.slug} for good?`}</AlertDialogTitle>
            <AlertDialogDescription>
              This can&apos;t be undone. MIA deletes the archived note with all its revisions, and
              closes its held agent writes as rejected. Type its slug below to confirm.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <Field label="Type the note's slug">
            {(id) => (
              <Input
                id={id}
                autoComplete="off"
                value={typed}
                onChange={(event) => {
                  setTyped(event.target.value);
                }}
              />
            )}
          </Field>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={!matches}
              onClick={() => void remove()}
            >
              Delete note
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </>
  );
}
