// SPDX-License-Identifier: AGPL-3.0-only

import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type ReactNode, type SyntheticEvent, useId, useState } from "react";

import type {
  MemoryIndexNote,
  MemoryNoteView,
  MemoryOverview,
  MemoryProposalView,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useMemoryProposals } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { QueryFallback } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { NoteKind } from "@/projects/memory/editing";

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
        ) : held.length === 0 ? (
          <p className="text-sm text-muted-foreground">No agent write waits for you.</p>
        ) : (
          held.map((p) => <HeldWrite key={p.proposal_id} projectId={projectId} proposal={p} />)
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

/** A unified diff, one line each, added and removed lines marked by colour and their +/- sign. */
function Diff({ diff, label }: { diff: string; label: string }) {
  if (diff === "") return <p className="text-sm text-muted-foreground">No changes.</p>;
  return (
    <pre
      aria-label={label}
      tabIndex={0}
      className="max-h-80 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5"
    >
      {diff.split("\n").map((line, i) => (
        <span
          // the diff is static text: its line number is its identity
          key={i}
          className={cn(
            "block whitespace-pre-wrap",
            line.startsWith("+") && !line.startsWith("+++") && "text-success",
            line.startsWith("-") && !line.startsWith("---") && "text-destructive",
          )}
        >
          {line}
        </span>
      ))}
    </pre>
  );
}

/** The fact fields a held write changes on an existing note, old and new value each (P19.20), and the
 * verification date and review deadline its approval applies (P19.24). */
function FactChanges({ proposal }: { proposal: MemoryProposalView }) {
  if (proposal.current_revision === null || proposal.action === "delete") return null;
  const rows = [
    { label: "Fact date", before: proposal.current_as_of, after: proposal.as_of },
    { label: "Supersedes", before: proposal.current_supersedes, after: proposal.supersedes },
    { label: "Verified", before: proposal.current_verified_at, after: proposal.verified_at },
    { label: "Review by", before: proposal.current_review_by, after: proposal.review_by },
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

function HeldWrite({ projectId, proposal }: { projectId: string; proposal: MemoryProposalView }) {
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
        <p className="text-sm text-muted-foreground">Sources: {proposal.sources.join(", ")}</p>
      )}
      {proposal.conflict && proposal.action !== "create" ? (
        <p className="text-sm text-warning">
          {proposal.current_revision === null
            ? "The note is gone. Approving it will be refused; reject it."
            : `The note changed since this was written (now r${String(proposal.current_revision)}). Approving it will be refused; reject it or edit the note itself.`}
        </p>
      ) : null}
      <FactChanges proposal={proposal} />
      <Diff diff={proposal.diff} label="Changes against the note now" />
      {mode === "edit" ? (
        <EditForm
          proposal={proposal}
          busy={busy}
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
            disabled={busy}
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

/** A newer revision Still true found and the owner has not opened yet, with the revision they had read. */
interface UnreadRevision {
  reviewed: number;
  revision: number;
}

// Kept per panel session (its query client), not per card: leaving the queue and coming back remounts the
// card from the refreshed index, which must not count as having read the newer revision (P19.23). It holds
// revision numbers only, never note text: the slug may since name a different note (the old one deleted
// and another imported), so a remounted card reads the text from the server when the owner opens it.
const unreadRevisions = new WeakMap<QueryClient, Map<string, UnreadRevision>>();

function useUnreadRevisions(): Map<string, UnreadRevision> {
  const queryClient = useQueryClient();
  let found = unreadRevisions.get(queryClient);
  if (found === undefined) {
    found = new Map();
    unreadRevisions.set(queryClient, found);
  }
  return found;
}

function StaleNote({ projectId, note }: { projectId: string; note: MemoryIndexNote }) {
  const client = useApi();
  const refresh = useRefresh(projectId);
  const unreadStore = useUnreadRevisions();
  const unreadKey = `${projectId}/${note.slug}`;
  const pending = unreadStore.get(unreadKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const params = { path: { project_id: projectId, slug: note.slug } };
  // The revision the owner has read: the queued one, or a newer one only once they opened it (P19.21).
  const [reviewed, setReviewed] = useState(pending?.reviewed ?? note.revision);
  // The newer revision found and not opened yet; its text is known only when found in this card.
  const [changedRevision, setChangedRevision] = useState<number | null>(pending?.revision ?? null);
  const [changed, setChanged] = useState<MemoryNoteView | null>(null);
  const [opened, setOpened] = useState(false);
  // A remembered revision only holds while the index still shows it: otherwise the slug now names another
  // revision or another note (the old one deleted, a new one imported), and the entry is dropped (P19 review r1).
  if (changed === null && changedRevision !== null && changedRevision !== note.revision) {
    unreadStore.delete(unreadKey);
    setChangedRevision(null);
    setReviewed(note.revision);
  }
  const unread = changedRevision !== null && !opened;

  // "Still true": the owner saves the note unchanged; a person's write sets verified today (P18.09).
  async function stillTrue() {
    setBusy(true);
    setError(null);
    const read = await client.GET("/api/projects/{project_id}/memory/notes/{slug}", { params });
    const current = read.data?.notes[0];
    if (current === undefined) {
      setBusy(false);
      setError(errorMessage(read.error, "The note was not read."));
      return;
    }
    // Still true verifies the revision the owner reviewed, never a newer one (P19 review r1)
    if (current.revision !== reviewed) {
      setBusy(false);
      setChanged(current);
      setChangedRevision(current.revision);
      setOpened(false);
      unreadStore.set(unreadKey, { reviewed, revision: current.revision });
      setError(
        `The note changed since you read it (now r${String(current.revision)}); read it again before marking it as still true.`,
      );
      await refresh();
      return;
    }
    const { data, error: failure } = await client.PUT(
      "/api/projects/{project_id}/memory/notes/{slug}",
      {
        params,
        body: {
          kind: current.kind as NoteKind,
          title: current.title,
          summary: current.summary,
          body: current.body,
          base_revision: reviewed,
          reason: "still true",
          as_of: current.as_of,
          supersedes: current.supersedes,
        },
      },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The note was not marked as still true."));
      return;
    }
    await refresh();
  }

  async function archive() {
    setBusy(true);
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/projects/{project_id}/memory/notes/{slug}/archive",
      { params, body: { base_revision: note.revision, reason: "out of date" } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The note was not archived."));
      return;
    }
    unreadStore.delete(unreadKey);
    await refresh();
  }

  // Opens the newer revision: the copy found in this card, or the server's current text after a remount.
  async function showChanged() {
    let shown = changed;
    if (shown === null) {
      setBusy(true);
      setError(null);
      const read = await client.GET("/api/projects/{project_id}/memory/notes/{slug}", { params });
      setBusy(false);
      const current = read.data?.notes[0];
      if (current === undefined) {
        setError(errorMessage(read.error, "The note was not read."));
        return;
      }
      shown = current;
      setChanged(current);
    }
    setOpened(true);
    setReviewed(shown.revision);
    setError(null);
    unreadStore.delete(unreadKey);
  }

  return (
    <Card title={note.title}>
      <NoteTitle projectId={projectId} note={note} />
      <Badge variant="warning">Needs review</Badge>
      <div role="group" aria-label="Note review" className="flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy || unread}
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
          disabled={busy}
          onClick={() => {
            void archive();
          }}
        >
          Archive
        </Button>
        {unread ? (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              void showChanged();
            }}
          >
            {`Show r${String(changedRevision)}`}
          </Button>
        ) : null}
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {changed !== null && opened ? (
        <pre
          aria-label={`Note text at r${String(changed.revision)}`}
          tabIndex={0}
          className="max-h-80 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5 whitespace-pre-wrap"
        >
          {`${changed.title}\n${changed.summary}\n\n${changed.body}`}
        </pre>
      ) : null}
    </Card>
  );
}
