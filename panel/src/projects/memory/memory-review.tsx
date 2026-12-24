// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type ReactNode, type SyntheticEvent, useId, useRef, useState } from "react";

import type {
  MemoryIndexNote,
  MemoryNoteView,
  MemoryOverview,
  MemoryProposalView,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useMemoryProposals } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { ErrorState, QueryFallback } from "@/components/states";
import { useOverflows } from "@/hooks/use-overflows";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ContinuesFade, ContinuesNote, UnifiedDiff } from "@/projects/memory/diff-view";
import { type NoteKind, refusalOf } from "@/projects/memory/editing";
import { sourceWords } from "@/projects/memory/sources";

// P19.04 (docs/panel/panel.md#memory-tab): the review queue, the Memory tab's Review filter
// (`?review=true`). Three groups from one place: the agent writes held for the owner (ADR-0052: a change to
// a confirmed note, to decisions or conventions, every delete, or every write when "Review every agent
// write" is on), the notes no person has confirmed or that changed since, and the stale notes whose facts
// are due for a check. Confirm, approve and reject are panel-only: no memory tool does them.

const ACTIONS: Record<MemoryProposalView["action"], string> = {
  create: "New note",
  update: "Change to",
  archive: "Archive of",
  restore: "Restore of",
  revert: "Revert of",
  delete: "Delete of",
};

/** Who wrote a held write or a note: the agent's client name, else the token or "an agent". */
function by(item: { author_kind: string; client_name: string | null }): string {
  if (item.author_kind === "owner") return "you";
  if (item.author_kind === "import") return "an import";
  if (item.author_kind === "agent") return item.client_name ?? "an agent";
  return item.client_name ?? "MIA";
}

const CONFIRM_FLAGS = new Set(["unconfirmed", "changed since confirmed"]);

function useRefresh(projectId: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
}

export function MemoryReview({
  projectId,
  overview,
}: {
  projectId: string;
  overview: MemoryOverview;
}) {
  const proposals = useMemoryProposals(projectId);
  const unconfirmed = overview.notes.filter((n) => n.flags.some((f) => CONFIRM_FLAGS.has(f)));
  const stale = overview.notes.filter((n) => n.flags.includes("stale"));
  const held = proposals.data?.proposals ?? [];
  // P19.32: while a failed read retries, TanStack Query keeps the older queue in a success state; a
  // failure count above zero counts as unread too, so the error shows and approval stays off meanwhile.
  // P19 review r1: Retry (or any refetch) cancels that retry and starts a read with the count back at zero
  // while the older queue is still on screen; the failure is remembered against the data it found on screen
  // (its `dataUpdatedAt`) and only a successful read, which moves `dataUpdatedAt`, clears it.
  const [failed, setFailed] = useState<{ dataAt: number; reason: Error } | null>(null);
  const failure = proposals.error ?? proposals.failureReason;
  if (failure !== null && failed?.dataAt !== proposals.dataUpdatedAt)
    setFailed({ dataAt: proposals.dataUpdatedAt, reason: failure });
  const unreadSinceFailure = failed !== null && failed.dataAt === proposals.dataUpdatedAt;
  const unread = proposals.isError || proposals.failureCount > 0 || unreadSinceFailure;
  const empty =
    proposals.data !== undefined &&
    held.length === 0 &&
    unconfirmed.length === 0 &&
    stale.length === 0;
  return (
    <div className="min-w-0 space-y-8">
      <p className="max-w-prose text-sm text-muted-foreground">
        Agents write new knowledge at once; it stays unconfirmed until you confirm it. A change to a
        note you confirmed, to Decisions or Conventions, and every delete wait here for you.
      </p>
      {empty ? <p className="text-sm">Nothing to review.</p> : null}
      <Group title="Held agent writes" hint="Agents do not see these until you approve them.">
        {proposals.data === undefined ? (
          <QueryFallback query={proposals} label="the held agent writes" />
        ) : (
          <>
            {/* P19.31: a failed refetch keeps the older queue on screen, but its dates may be
                yesterday's: the error shows and every approval stays off until a read succeeds */}
            {unread ? (
              <ErrorState
                title="The held agent writes could not be read again"
                error={failure ?? (unreadSinceFailure ? failed.reason : null)}
                failedAt={proposals.errorUpdatedAt}
                onRetry={() => void proposals.refetch()}
              />
            ) : null}
            {held.length === 0 ? (
              <p className="text-sm text-muted-foreground">No agent write waits for you.</p>
            ) : (
              held.map((p) => (
                <HeldWrite key={p.proposal_id} projectId={projectId} proposal={p} unread={unread} />
              ))
            )}
          </>
        )}
      </Group>
      <Group
        title="Not confirmed yet"
        hint="Text an agent or an import wrote, or changed after you confirmed it."
      >
        {unconfirmed.length === 0 ? (
          <p className="text-sm text-muted-foreground">Every note is confirmed.</p>
        ) : (
          unconfirmed.map((n) => <ConfirmNote key={n.slug} projectId={projectId} note={n} />)
        )}
      </Group>
      <Group title="Facts to check" hint="Notes past their review date. Still true moves it on.">
        {stale.length === 0 ? (
          <p className="text-sm text-muted-foreground">No note is past its review date.</p>
        ) : (
          stale.map((n) => <StaleNote key={n.slug} projectId={projectId} note={n} />)
        )}
      </Group>
    </div>
  );
}

function Group({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div className="space-y-1">
        <h2 id={id} className="text-lg font-semibold">
          {title}
        </h2>
        <p className="text-sm text-muted-foreground">{hint}</p>
      </div>
      <div className="space-y-3">{children}</div>
    </section>
  );
}

/** A note body in a scroll box; a body longer than the box says it continues (P24.69). */
function BodyBox({ label, body }: { label: string; body: string }) {
  const ref = useRef<HTMLPreElement>(null);
  const noteId = useId();
  const overflows = useOverflows(ref, body);
  return (
    <div className="space-y-1">
      <div className="relative">
        <pre
          ref={ref}
          tabIndex={0}
          aria-label={label}
          aria-describedby={overflows ? noteId : undefined}
          className="max-h-80 overflow-auto font-mono text-xs leading-5 whitespace-pre-wrap"
        >
          {body}
        </pre>
        {overflows ? <ContinuesFade /> : null}
      </div>
      {overflows ? <ContinuesNote id={noteId} /> : null}
    </div>
  );
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <article aria-labelledby={id} className="space-y-3 rounded-lg border bg-card p-4">
      <h3 id={id} className="font-semibold">
        {title}
      </h3>
      {children}
    </article>
  );
}

/** The fact fields a held write changes on an existing note, old and new value each (P19.20), and the
 * verification date and review deadline its approval applies (P19.24). While the owner edits it (`owned`),
 * the dates are the ones the owner's own revision gets: verified on the day it is saved (P19.26). */
function FactChanges({ proposal, owned }: { proposal: MemoryProposalView; owned: boolean }) {
  if (proposal.current_revision === null || proposal.action === "delete") return null;
  const verified = owned ? proposal.owner_verified_at : proposal.verified_at;
  const due = owned ? proposal.owner_review_by : proposal.review_by;
  const rows = [
    { label: "Fact date", before: proposal.current_as_of, after: proposal.as_of },
    { label: "Supersedes", before: proposal.current_supersedes, after: proposal.supersedes },
    { label: "Facts checked", before: proposal.current_verified_at, after: verified },
    { label: "Review by", before: proposal.current_review_by, after: due },
  ].filter((row) => row.before !== row.after);
  if (rows.length === 0) return null;
  return (
    <ul aria-label="Fact changes" className="space-y-1 text-sm">
      {rows.map((row) => (
        <li key={row.label}>
          <span className="font-medium">{row.label}: </span>
          {`${row.before ?? "none"} → ${row.after ?? "none"}`}
        </li>
      ))}
    </ul>
  );
}

type Mode = "idle" | "edit" | "reject";

function HeldWrite({
  projectId,
  proposal,
  unread,
}: {
  projectId: string;
  proposal: MemoryProposalView;
  /** the last read of the queue failed: what is shown may be out of date, so nothing is approved */
  unread: boolean;
}) {
  const client = useApi();
  const refresh = useRefresh(projectId);
  const [mode, setMode] = useState<Mode>("idle");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const editable = proposal.action === "create" || proposal.action === "update";
  const params = { path: { project_id: projectId, proposal_id: proposal.proposal_id } };

  async function approve(note?: { title: string; summary: string; body: string }) {
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/proposals/{proposal_id}/approve",
      { params, body: note === undefined ? {} : { note } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The held write was not approved."));
      return;
    }
    await refresh();
  }

  async function reject(reason: string) {
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/proposals/{proposal_id}/reject",
      { params, body: { reason } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The held write was not rejected."));
      return;
    }
    await refresh();
  }

  return (
    <Card title={`${ACTIONS[proposal.action]} ${proposal.title}`}>
      <p className="text-sm text-muted-foreground">
        {`${proposal.created_at.slice(0, 10)} · by ${by(proposal)} · note ${proposal.slug}`}
      </p>
      {proposal.reason === null ? null : (
        <p className="text-sm">
          <span className="font-medium">Reason: </span>
          {proposal.reason}
        </p>
      )}
      {proposal.sources.length === 0 ? null : (
        <p className="text-sm text-muted-foreground">
          Sources: {proposal.sources.map(sourceWords).join(", ")}
        </p>
      )}
      {proposal.conflict && proposal.action !== "create" ? (
        <p className="text-sm text-warning">
          {proposal.current_revision === null
            ? "The note is gone. Approving it will be refused; reject it."
            : `The note changed since this was written (now r${String(proposal.current_revision)}). Approving it will be refused; reject it or edit the note itself.`}
        </p>
      ) : null}
      <FactChanges proposal={proposal} owned={mode === "edit"} />
      {/* the held diff is what plain approval applies; while the owner edits, the form is the new text */}
      {mode === "edit" ? null : (
        <UnifiedDiff diff={proposal.diff} label="Changes against the note now" />
      )}
      {mode === "edit" ? (
        <EditForm
          proposal={proposal}
          busy={busy || unread}
          onApprove={(note) => void approve(note)}
          onCancel={() => {
            setMode("idle");
          }}
        />
      ) : mode === "reject" ? (
        <RejectForm
          busy={busy}
          onReject={(reason) => void reject(reason)}
          onCancel={() => {
            setMode("idle");
          }}
        />
      ) : (
        <div role="group" aria-label="Decide" className="flex flex-wrap gap-2">
          <Button
            size="sm"
            disabled={busy || unread}
            onClick={() => {
              void approve();
            }}
          >
            Approve
          </Button>
          {editable ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setMode("edit");
              }}
            >
              Edit and approve
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setMode("reject");
            }}
          >
            Reject
          </Button>
        </div>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </Card>
  );
}

function EditForm({
  proposal,
  busy,
  onApprove,
  onCancel,
}: {
  proposal: MemoryProposalView;
  busy: boolean;
  onApprove: (note: { title: string; summary: string; body: string }) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(proposal.title);
  const [summary, setSummary] = useState(proposal.summary);
  const [body, setBody] = useState(proposal.body);
  function submit(event: SyntheticEvent) {
    event.preventDefault();
    // as_of and supersedes are left out: the approval keeps the held write's values (P19.19)
    onApprove({ title, summary, body });
  }
  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <Field label="Title">
        {(id) => (
          <Input
            id={id}
            value={title}
            maxLength={200}
            onChange={(e) => {
              setTitle(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Summary">
        {(id) => (
          <Input
            id={id}
            value={summary}
            maxLength={300}
            onChange={(e) => {
              setSummary(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Body" hint="Your version is saved as your own revision, confirmed.">
        {(id, hintId) => (
          <Textarea
            id={id}
            aria-describedby={hintId}
            rows={10}
            className="font-mono text-xs"
            value={body}
            onChange={(e) => {
              setBody(e.target.value);
            }}
          />
        )}
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" disabled={busy}>
          Approve my version
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function RejectForm({
  busy,
  onReject,
  onCancel,
}: {
  busy: boolean;
  onReject: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (reason.trim() === "") {
      setMissing(true);
      return;
    }
    onReject(reason.trim());
  }
  return (
    <form className="space-y-2" onSubmit={submit} noValidate>
      <Field label="Why reject it?" hint="Required. Kept with the held write.">
        {(id, hintId) => (
          <Textarea
            id={id}
            aria-describedby={hintId}
            aria-invalid={missing}
            maxLength={500}
            required
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              setMissing(false);
            }}
          />
        )}
      </Field>
      {missing ? <ErrorText>Say why you reject it.</ErrorText> : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" variant="destructive" disabled={busy}>
          Reject this write
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function NoteTitle({ projectId, note }: { projectId: string; note: MemoryIndexNote }) {
  return (
    <p className="text-sm text-muted-foreground">
      <Link
        to="/projects/$projectId/memory"
        params={{ projectId }}
        search={{ note: note.slug }}
        className="text-primary underline-offset-4 hover:underline"
      >
        {`Read ${note.title}`}
      </Link>
      {` · r${String(note.revision)} · updated ${note.updated} · by ${by(note)}`}
    </p>
  );
}

function EditLink({ projectId, slug }: { projectId: string; slug: string }) {
  return (
    <Link
      to="/projects/$projectId/memory"
      params={{ projectId }}
      search={{ note: slug, edit: true }}
      className={buttonVariants({ variant: "outline", size: "sm" })}
    >
      Edit
    </Link>
  );
}

function ConfirmNote({ projectId, note }: { projectId: string; note: MemoryIndexNote }) {
  const client = useApi();
  const refresh = useRefresh(projectId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed = note.flags.includes("changed since confirmed");
  const confirmed = note.confirmed_revision;
  const params = { path: { project_id: projectId, slug: note.slug } };

  async function run(what: "confirm" | "revert") {
    setBusy(true);
    setError(null);
    const { data, error: failure } =
      what === "confirm"
        ? await client.POST("/api/projects/{project_id}/memory/notes/{slug}/confirm", {
            params,
            body: { base_revision: note.revision },
          })
        : await client.POST("/api/projects/{project_id}/memory/notes/{slug}/revert", {
            params,
            body: {
              revision: confirmed ?? 1,
              base_revision: note.revision,
              reason: `back to the confirmed version r${String(confirmed ?? 1)}`,
            },
          });
    setBusy(false);
    if (data === undefined) {
      setError(
        errorMessage(failure, `The note was not ${what === "confirm" ? "confirmed" : "reverted"}.`),
      );
      return;
    }
    await refresh();
  }

  return (
    <Card title={note.title}>
      <NoteTitle projectId={projectId} note={note} />
      <Badge variant={changed ? "warning" : "muted"}>
        {changed ? "Changed since confirmed" : "Unconfirmed"}
      </Badge>
      <div role="group" aria-label="Note review" className="flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy}
          onClick={() => {
            void run("confirm");
          }}
        >
          Confirm
        </Button>
        <EditLink projectId={projectId} slug={note.slug} />
        {changed && confirmed !== null ? (
          <>
            <Link
              to="/projects/$projectId/memory"
              params={{ projectId }}
              search={{ note: note.slug, history: true }}
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              Show changes
            </Link>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => {
                void run("revert");
              }}
            >
              {`Revert to r${String(confirmed)}`}
            </Button>
          </>
        ) : null}
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </Card>
  );
}

// P19.25 (docs/product/project-memory-tasks.md#p1925-review): the card shows the text it verifies and
// remembers nothing between mounts. It reads the note when it mounts, shows its summary and body, and Still
// true sends exactly the shown revision as `base_revision` with the shown fields, with no read of its own.
// A `memory_conflict`, or an index refetch naming a newer revision than the one on screen, reads the note
// again and shows the new text before Still true applies to it. A failed read, a refetch included, turns
// Still true and Archive off and shows the error with Retry (P19.28).
function StaleNote({ projectId, note }: { projectId: string; note: MemoryIndexNote }) {
  const client = useApi();
  const refresh = useRefresh(projectId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const params = { path: { project_id: projectId, slug: note.slug } };
  // Read from the server when the card mounts (never a copy kept across mounts), again when the index names
  // another revision (the key holds it) and after every refresh of the project's memory.
  const read = useQuery({
    queryKey: [...memoryQueryKey(projectId), "stale-check", note.slug, note.revision] as const,
    gcTime: 0,
    staleTime: 0,
    refetchOnMount: "always",
    retry: false,
    queryFn: async (): Promise<MemoryNoteView> => {
      const { data, error: failure } = await client.GET(
        "/api/projects/{project_id}/memory/notes/{slug}",
        { params },
      );
      const current = data?.notes[0];
      if (current === undefined) throw new Error(errorMessage(failure, "The note was not read."));
      return current;
    },
  });
  // A text is on screen only once read for at least the revision the index names.
  const shown =
    read.data !== undefined && read.data.revision >= note.revision ? read.data : undefined;
  // The first note this card showed (its creation time and revision): another revision on screen, or another
  // note created under the slug since (P19 review r1), means the note changed meanwhile.
  const [first, setFirst] = useState<{ createdAt: string; revision: number } | null>(null);
  if (first === null && shown !== undefined)
    setFirst({ createdAt: shown.created_at, revision: shown.revision });
  const changed =
    shown !== undefined &&
    first !== null &&
    (shown.revision !== first.revision || shown.created_at !== first.createdAt);

  // A failed read, even a refetch while an older text is still on screen (React Query keeps the loaded data
  // next to the error, P19.28), turns both actions off and shows the error until a read succeeds.
  const ready = shown !== undefined && !read.isError && !busy;

  /** After a refused write: a conflict reads the note again and shows the new text; else the refusal. */
  async function refused(failure: unknown, fallback: string) {
    if (refusalOf(failure).code === "memory_conflict") {
      await refresh();
      setBusy(false);
      return;
    }
    setBusy(false);
    setError(errorMessage(failure, fallback));
  }

  // "Still true": the owner saves the shown text unchanged; a person's write sets verified today (P18.09).
  async function stillTrue() {
    if (shown === undefined) return;
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.PUT(
      "/api/projects/{project_id}/memory/notes/{slug}",
      {
        params,
        body: {
          kind: shown.kind as NoteKind,
          title: shown.title,
          summary: shown.summary,
          body: shown.body,
          base_revision: shown.revision,
          // names the very note shown: one deleted and created again under the slug also starts at r1
          base_created_at: shown.created_at,
          reason: "still true",
          as_of: shown.as_of,
          supersedes: shown.supersedes,
        },
      },
    );
    if (data === undefined) {
      await refused(failure, "The note was not marked as still true.");
      return;
    }
    setBusy(false);
    await refresh();
  }

  async function archive() {
    if (shown === undefined) return;
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/notes/{slug}/archive",
      {
        params,
        body: {
          base_revision: shown.revision,
          base_created_at: shown.created_at,
          reason: "out of date",
        },
      },
    );
    if (data === undefined) {
      await refused(failure, "The note was not archived.");
      return;
    }
    setBusy(false);
    await refresh();
  }

  return (
    <Card title={note.title}>
      <NoteTitle projectId={projectId} note={note} />
      <Badge variant="warning">Needs review</Badge>
      {changed ? (
        <p className="text-sm font-medium">
          {`The note changed (now r${String(shown.revision)}); read it again.`}
        </p>
      ) : null}
      {shown === undefined ? (
        read.isError ? null : (
          <p className="text-sm text-muted-foreground">Reading the note…</p>
        )
      ) : (
        <section
          aria-label={`Note text at r${String(shown.revision)}`}
          className="space-y-2 rounded-md bg-muted p-3"
        >
          <p className="text-xs font-medium text-muted-foreground">
            {`${shown.title} · r${String(shown.revision)}`}
          </p>
          <p className="text-sm">{shown.summary}</p>
          <BodyBox label={`Body at r${String(shown.revision)}`} body={shown.body} />
        </section>
      )}
      <div role="group" aria-label="Note review" className="flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={!ready}
          onClick={() => {
            void stillTrue();
          }}
        >
          Still true
        </Button>
        <EditLink projectId={projectId} slug={note.slug} />
        <Button
          size="sm"
          variant="outline"
          disabled={!ready}
          onClick={() => {
            void archive();
          }}
        >
          Archive
        </Button>
      </div>
      {read.isError ? (
        <ErrorState
          title="The note was not read"
          error={read.error}
          failedAt={read.errorUpdatedAt}
          onRetry={() => {
            void read.refetch();
          }}
        />
      ) : null}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </Card>
  );
}
