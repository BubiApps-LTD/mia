// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import type { MemoryNoteView, MemoryOverview } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useMemoryNote } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import {
  bodyLimit,
  bytes,
  clearDraft,
  type Draft,
  draftKey,
  type EditorField,
  HUB_KINDS,
  linkQuery,
  loadDraft,
  lineDiff,
  withContext,
  longLines,
  MAX_LINE_BYTES,
  MAX_SLUG_BYTES,
  MAX_SUMMARY_BYTES,
  MAX_TITLE_BYTES,
  MIN_SUMMARY_BYTES,
  type NoteKind,
  refusalOf,
  saveDraft,
  template,
} from "@/projects/memory/editing";
import { renderMarkdown } from "@/projects/memory/markdown";

// P19.02 (docs/panel/panel.md#memory-tab): the owner writes and edits notes with the same limits and
// refusals agents get, without losing text. A plain textarea with a small Markdown toolbar and a Preview
// tab (the P19.01 renderer; no editor library); live byte counters at the server's limits; `[[`
// autocomplete of the project's slugs; the kind's template; Save sends `base_revision`, a
// `memory_conflict` opens yours / current / diff with "Keep mine" and "Take theirs"; a refusal shows next
// to the field it names; the unsaved text is a sessionStorage draft that survives a reload.

const MAX_OPTIONS = 8;
const fmt = (n: number) => n.toLocaleString("en-US");

/** Editor for an existing note (`slug`) or a new one (`slug` undefined, `kind` from "Start with…"). */
export function NoteEditor({
  projectId,
  slug,
  kind,
  overview,
}: {
  projectId: string;
  slug: string | undefined;
  kind: string | undefined;
  overview: MemoryOverview;
}) {
  const read = useMemoryNote(projectId, slug);
  if (slug === undefined) {
    const taken = new Set(overview.notes.map((n) => n.kind));
    const kinds = ["topic", ...HUB_KINDS.filter((k) => !taken.has(k))];
    const start = kind !== undefined && kinds.includes(kind) ? kind : "topic";
    const original: Draft = {
      kind: start,
      slug: start === "topic" ? "" : start,
      title: "",
      summary: "",
      body: start === "topic" ? "" : template(start),
      base: null,
    };
    return (
      <Editor
        projectId={projectId}
        slug={undefined}
        original={original}
        facts={NO_FACTS}
        kinds={kinds}
        overview={overview}
        heading="New note"
      />
    );
  }
  if (read.data === undefined)
    return <QueryFallback query={read} label="the note" shape="detail" />;
  const note = read.data.notes[0];
  if (note === undefined) return null;
  return (
    <Editor
      key={`${slug}:${String(note.revision)}`}
      projectId={projectId}
      slug={slug}
      original={fromNote(note)}
      facts={factsOf(note)}
      kinds={[note.kind]}
      overview={overview}
      heading={`Edit ${note.title}`}
    />
  );
}

/** Fields the editor does not show; a save sends them back unchanged (a PUT replaces the whole note). */
interface Facts {
  as_of: string | null;
  supersedes: string | null;
}

const NO_FACTS: Facts = { as_of: null, supersedes: null };

function factsOf(note: MemoryNoteView): Facts {
  return { as_of: note.as_of, supersedes: note.supersedes };
}

function fromNote(note: MemoryNoteView): Draft {
  return {
    kind: note.kind,
    slug: note.slug,
    title: note.title,
    summary: note.summary,
    body: note.body,
    base: note.revision,
  };
}

function same(a: Draft, b: Draft): boolean {
  return (
    a.kind === b.kind &&
    a.slug === b.slug &&
    a.title === b.title &&
    a.summary === b.summary &&
    a.body === b.body &&
    a.base === b.base
  );
}

type Errors = Partial<Record<EditorField, string>>;

function Editor({
  projectId,
  slug,
  original,
  facts,
  kinds,
  overview,
  heading,
}: {
  projectId: string;
  slug: string | undefined;
  original: Draft;
  facts: Facts;
  kinds: string[];
  overview: MemoryOverview;
  heading: string;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const key = draftKey(projectId, slug);
  const [restored, setRestored] = useState(() => loadDraft(key) !== null);
  const [draft, setDraft] = useState<Draft>(() => loadDraft(key) ?? original);
  const [errors, setErrors] = useState<Errors>({});
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<MemoryNoteView | null>(null);
  const [kept, setKept] = useState<Facts>(facts);
  const [tab, setTab] = useState("write");
  const headingId = useId();

  useEffect(() => {
    if (same(draft, original)) clearDraft(key);
    else saveDraft(key, draft);
  }, [draft, original, key]);

  const update = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }));
  };

  const isNew = slug === undefined;
  const hub = (HUB_KINDS as readonly string[]).includes(draft.kind);
  const target = isNew ? (hub ? draft.kind : draft.slug.trim()) : slug;

  async function save(base: number | null) {
    setBusy(true);
    setErrors({});
    const payload = {
      kind: draft.kind as NoteKind,
      title: draft.title,
      summary: draft.summary,
      body: draft.body,
      as_of: kept.as_of,
      supersedes: kept.supersedes,
      base_revision: base,
    };
    const { data, error } = await client.PUT("/api/projects/{project_id}/memory/notes/{slug}", {
      params: { path: { project_id: projectId, slug: target } },
      body: payload,
    });
    if (data !== undefined) {
      clearDraft(key);
      setBusy(false);
      await queryClient.invalidateQueries({ queryKey: memoryQueryKey(projectId) });
      void navigate({
        to: "/projects/$projectId/memory",
        params: { projectId },
        search: { note: data.note.slug },
      });
      return;
    }
    const refusal = refusalOf(error);
    if (refusal.code === "memory_conflict" && !isNew) {
      const current = await client.GET("/api/projects/{project_id}/memory/notes/{slug}", {
        params: { path: { project_id: projectId, slug: target } },
      });
      const note = current.data?.notes[0];
      setBusy(false);
      if (note !== undefined) {
        setConflict(note);
        setKept(factsOf(note));
        return;
      }
      setErrors({ form: errorMessage(current.error, refusal.message) });
      return;
    }
    setBusy(false);
    setErrors({ [refusal.field]: refusal.message });
  }

  function cancel() {
    clearDraft(key);
    void navigate({
      to: "/projects/$projectId/memory",
      params: { projectId },
      search: slug === undefined ? {} : { note: slug },
    });
  }

  const titleBytes = bytes(draft.title);
  const summaryBytes = bytes(draft.summary);
  const limit = bodyLimit(draft.kind);
  const bodyBytes = bytes(draft.body);
  const long = longLines(draft.body);
  const slugs = overview.notes.map((n) => n.slug).filter((s) => s !== target);

  return (
    <form
      aria-label={heading}
      className="min-w-0 space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void save(conflict?.revision ?? draft.base);
      }}
    >
      <h2 id={headingId} className="text-xl font-semibold">
        {heading}
      </h2>
      {restored ? (
        <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 p-3 text-sm">
          <span>Unsaved text from earlier was restored.</span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              clearDraft(key);
              setDraft(original);
              setRestored(false);
            }}
          >
            Discard draft
          </Button>
        </div>
      ) : null}
      {conflict === null ? null : (
        <ConflictView
          mine={draft}
          current={conflict}
          busy={busy}
          onKeepMine={() => {
            void save(conflict.revision);
          }}
          onTakeTheirs={() => {
            setDraft(fromNote(conflict));
            setConflict(null);
            setErrors({});
          }}
        />
      )}
      {isNew ? (
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor={`${headingId}-kind`}>Kind</Label>
            <NativeSelect
              id={`${headingId}-kind`}
              value={draft.kind}
              onChange={(e) => {
                const next = e.target.value;
                const nextHub = (HUB_KINDS as readonly string[]).includes(next);
                update({ kind: next, slug: nextHub ? next : "" });
              }}
            >
              {kinds.map((k) => (
                <NativeSelectOption key={k} value={k}>
                  {k}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
          <Counted
            label="Slug"
            count={`${fmt(bytes(draft.slug))} / ${fmt(MAX_SLUG_BYTES)} B`}
            countId="slug-count"
            invalid={bytes(draft.slug) > MAX_SLUG_BYTES}
            error={errors.slug}
            hint={
              hub
                ? "A hub's slug is its kind."
                : "Lowercase words joined by hyphens, e.g. aso-keywords."
            }
          >
            {(props) => (
              <Input
                {...props}
                value={hub ? draft.kind : draft.slug}
                readOnly={hub}
                autoComplete="off"
                spellCheck={false}
                onChange={(e) => {
                  update({ slug: e.target.value });
                }}
              />
            )}
          </Counted>
        </div>
      ) : null}
      <Counted
        label="Title"
        count={`${fmt(titleBytes)} / ${fmt(MAX_TITLE_BYTES)} B`}
        countId="title-count"
        invalid={titleBytes > MAX_TITLE_BYTES || draft.title.includes("\n")}
        error={errors.title}
      >
        {(props) => (
          <Input
            {...props}
            value={draft.title}
            onChange={(e) => {
              update({ title: e.target.value });
            }}
          />
        )}
      </Counted>
      <Counted
        label="Summary"
        count={`${fmt(summaryBytes)} / ${fmt(MAX_SUMMARY_BYTES)} B`}
        countId="summary-count"
        invalid={summaryBytes > MAX_SUMMARY_BYTES || summaryBytes < MIN_SUMMARY_BYTES}
        error={errors.summary}
        hint={`One line of ${String(MIN_SUMMARY_BYTES)} to ${String(MAX_SUMMARY_BYTES)} B: the note's line in the index agents read.`}
      >
        {(props) => (
          <Input
            {...props}
            value={draft.summary}
            onChange={(e) => {
              update({ summary: e.target.value });
            }}
          />
        )}
      </Counted>
      <BodyField
        draft={draft}
        limit={limit}
        bodyBytes={bodyBytes}
        long={long}
        slugs={slugs}
        error={errors.body}
        tab={tab}
        onTab={setTab}
        onBody={(body) => {
          update({ body });
        }}
      />
      <div className="flex items-start gap-2">
        <Checkbox
          id={`${headingId}-verified`}
          checked
          disabled
          aria-describedby={`${headingId}-verified-hint`}
          className="mt-0.5"
        />
        <div className="space-y-1">
          <Label htmlFor={`${headingId}-verified`}>Verified today</Label>
          <p id={`${headingId}-verified-hint`} className="text-sm text-muted-foreground">
            Saving here marks the note verified today and confirmed: a person's write is checked by
            that person. Agents set this per edit.
          </p>
        </div>
      </div>
      {errors.form === undefined ? null : <ErrorText>{errors.form}</ErrorText>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy || target === ""}>
          Save
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={cancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

interface ControlProps {
  id: string;
  "aria-describedby": string;
  "aria-invalid": boolean;
}

function Counted({
  label,
  count,
  countId,
  invalid,
  error,
  hint,
  children,
}: {
  label: string;
  count: string;
  countId: string;
  invalid: boolean;
  error: string | undefined;
  hint?: string;
  children: (props: ControlProps) => ReactNode;
}) {
  const id = useId();
  const described = [
    `${id}-count`,
    hint === undefined ? null : `${id}-hint`,
    error === undefined ? null : `${id}-error`,
  ]
    .filter((x) => x !== null)
    .join(" ");
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="block text-sm font-medium">
          {label}
        </label>
        <span
          id={`${id}-count`}
          data-testid={countId}
          className={cn(
            "text-xs tabular-nums",
            invalid ? "font-medium text-destructive" : "text-muted-foreground",
          )}
        >
          {count}
        </span>
      </div>
      {children({
        id,
        "aria-describedby": described,
        "aria-invalid": invalid || error !== undefined,
      })}
      {hint === undefined ? null : (
        <p id={`${id}-hint`} className="text-sm text-muted-foreground">
          {hint}
        </p>
      )}
      {error === undefined ? null : (
        <p id={`${id}-error`} role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

const TOOLS: { label: string; before: string; after: string; line?: boolean }[] = [
  { label: "Heading", before: "## ", after: "", line: true },
  { label: "Bold", before: "**", after: "**" },
  { label: "Italic", before: "*", after: "*" },
  { label: "List", before: "- ", after: "", line: true },
  { label: "Link", before: "[", after: "](https://)" },
  { label: "Note link", before: "[[", after: "]]" },
];

function BodyField({
  draft,
  limit,
  bodyBytes,
  long,
  slugs,
  error,
  tab,
  onTab,
  onBody,
}: {
  draft: Draft;
  limit: number;
  bodyBytes: number;
  long: [number, number][];
  slugs: string[];
  error: string | undefined;
  tab: string;
  onTab: (tab: string) => void;
  onBody: (body: string) => void;
}) {
  const id = useId();
  const area = useRef<HTMLTextAreaElement>(null);
  const caret = useRef<number | null>(null);
  const [query, setQuery] = useState<string | null>(null);
  const [active, setActive] = useState(0);
  const options =
    query === null ? [] : slugs.filter((s) => s.startsWith(query)).slice(0, MAX_OPTIONS);
  const open = options.length > 0;
  const over = bodyBytes > limit;

  useLayoutEffect(() => {
    const el = area.current;
    if (caret.current !== null && el !== null) {
      el.setSelectionRange(caret.current, caret.current);
      caret.current = null;
    }
  });

  function change(value: string, at: number) {
    onBody(value);
    setQuery(linkQuery(value, at));
    setActive(0);
  }

  function pick(slug: string) {
    const el = area.current;
    const at = el?.selectionStart ?? draft.body.length;
    const before = draft.body.slice(0, at).replace(/\[\[[a-z0-9-]*$/, `[[${slug}]]`);
    caret.current = before.length;
    onBody(before + draft.body.slice(at));
    setQuery(null);
    el?.focus();
  }

  function wrap(tool: (typeof TOOLS)[number]) {
    const el = area.current;
    const start = el?.selectionStart ?? draft.body.length;
    const end = el?.selectionEnd ?? start;
    const text = draft.body;
    if (tool.line === true) {
      const lineStart = text.lastIndexOf("\n", start - 1) + 1;
      onBody(text.slice(0, lineStart) + tool.before + text.slice(lineStart));
      caret.current = end + tool.before.length;
    } else {
      onBody(
        text.slice(0, start) + tool.before + text.slice(start, end) + tool.after + text.slice(end),
      );
      caret.current = end + tool.before.length;
    }
    el?.focus();
  }

  function insertTemplate() {
    const el = area.current;
    const at = el?.selectionStart ?? draft.body.length;
    const text = template(draft.kind);
    onBody(draft.body.slice(0, at) + text + draft.body.slice(at));
    caret.current = at + text.length;
  }

  function keyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (!open) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => (i + 1) % options.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => (i - 1 + options.length) % options.length);
    } else if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      pick(options[active] ?? options[0] ?? "");
    } else if (e.key === "Escape") {
      e.preventDefault();
      setQuery(null);
    }
  }

  const described = [
    `${id}-count`,
    long.length > 0 ? `${id}-long` : null,
    error === undefined ? null : `${id}-error`,
  ]
    .filter((x) => x !== null)
    .join(" ");

  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="block text-sm font-medium">
          Body
        </label>
        <span
          id={`${id}-count`}
          data-testid="body-count"
          className={cn(
            "text-xs tabular-nums",
            over ? "font-medium text-destructive" : "text-muted-foreground",
          )}
        >
          {`${fmt(bodyBytes)} / ${fmt(limit)} B`}
        </span>
      </div>
      <Tabs value={tab} onValueChange={onTab}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <TabsList>
            <TabsTrigger value="write">Write</TabsTrigger>
            <TabsTrigger value="preview">Preview</TabsTrigger>
          </TabsList>
          {tab === "write" ? (
            <div role="toolbar" aria-label="Formatting" className="flex flex-wrap gap-1">
              {TOOLS.map((tool) => (
                <Button
                  key={tool.label}
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    wrap(tool);
                  }}
                >
                  {tool.label}
                </Button>
              ))}
              <Button type="button" variant="ghost" size="sm" onClick={insertTemplate}>
                {`Insert the ${draft.kind} template`}
              </Button>
            </div>
          ) : null}
        </div>
        <TabsContent value="write" className="relative">
          <Textarea
            ref={area}
            id={id}
            rows={16}
            value={draft.body}
            spellCheck
            className="font-mono text-sm"
            aria-describedby={described}
            aria-invalid={over || long.length > 0 || error !== undefined}
            aria-autocomplete="list"
            aria-controls={open ? `${id}-links` : undefined}
            aria-activedescendant={open ? `${id}-link-${String(active)}` : undefined}
            onChange={(e) => {
              change(e.target.value, e.target.selectionStart);
            }}
            onKeyDown={keyDown}
            onBlur={() => {
              setQuery(null);
            }}
          />
          {open ? (
            <ul
              id={`${id}-links`}
              role="listbox"
              aria-label="Link a note"
              className="absolute left-2 z-10 mt-1 max-h-60 min-w-48 overflow-auto rounded-md border bg-popover p-1 text-sm text-popover-foreground shadow-md"
            >
              {options.map((s, i) => (
                <li
                  key={s}
                  id={`${id}-link-${String(i)}`}
                  role="option"
                  aria-selected={i === active}
                  className="cursor-pointer rounded px-2 py-1 font-mono aria-selected:bg-accent"
                  onMouseDown={(e) => {
                    e.preventDefault();
                  }}
                  onClick={() => {
                    pick(s);
                  }}
                >
                  {s}
                </li>
              ))}
            </ul>
          ) : null}
        </TabsContent>
        <TabsContent
          value="preview"
          className="memory-prose min-h-40 max-w-prose space-y-3 rounded-md border p-3 text-sm leading-6 [&_a]:text-primary [&_a]:underline [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_code]:font-mono [&_h3]:text-lg [&_h3]:font-semibold [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_ul]:list-disc [&_ul]:pl-5"
        >
          {renderMarkdown(draft.body, {
            wikilink: (_slug, label) => <span className="text-primary underline">{label}</span>,
          })}
        </TabsContent>
      </Tabs>
      {long.length === 0 ? null : (
        <div id={`${id}-long`} className="text-sm text-destructive">
          <p>{`A body line is at most ${String(MAX_LINE_BYTES)} B; break these into a list or shorter paragraphs:`}</p>
          <ul aria-label={`Lines over ${String(MAX_LINE_BYTES)} B`} className="list-disc pl-5">
            {long.map(([line, n]) => (
              <li key={line}>{`Line ${String(line)}: ${fmt(n)} B`}</li>
            ))}
          </ul>
        </div>
      )}
      {error === undefined ? null : (
        <p id={`${id}-error`} role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

function authorOf(note: MemoryNoteView): string {
  if (note.author_kind === "owner") return "you";
  if (note.author_kind === "agent") return note.client_name ?? "an agent";
  if (note.author_kind === "import") return "an import";
  return note.client_name ?? "MIA";
}

function snapshot(d: { title: string; summary: string; body: string }): string {
  return `${d.title}\n${d.summary}\n\n${d.body}`;
}

function ConflictView({
  mine,
  current,
  busy,
  onKeepMine,
  onTakeTheirs,
}: {
  mine: Draft;
  current: MemoryNoteView;
  busy: boolean;
  onKeepMine: () => void;
  onTakeTheirs: () => void;
}) {
  const id = useId();
  // P24.05 (X-12): the changed lines with two lines of context; the full texts wait in a disclosure
  const diff = withContext(lineDiff(snapshot(current), snapshot(mine)));
  return (
    <section
      aria-labelledby={`${id}-title`}
      className="space-y-3 rounded-lg border border-warning bg-card p-4"
    >
      <h3 id={`${id}-title`} className="font-semibold">
        The note changed while you edited it
      </h3>
      <p className="text-sm text-muted-foreground">
        {`Current: revision r${String(current.revision)} by ${authorOf(current)}, updated ${current.updated_at.slice(0, 10)}. `}
        Your text is still in the editor below. Keep mine saves it as a new revision on top; Take
        theirs replaces your text with the current one.
      </p>
      <div role="group" aria-labelledby={`${id}-diff`} className="space-y-1">
        <h4 id={`${id}-diff`} className="text-sm font-medium">
          Changes from current to yours
        </h4>
        <pre className="max-h-72 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5">
          {diff.map((line, i) =>
            "gap" in line ? (
              <span key={i} className="block text-muted-foreground italic">
                {`… ${String(line.gap)} unchanged ${line.gap === 1 ? "line" : "lines"}`}
              </span>
            ) : (
              <span
                key={i}
                className={cn(
                  "block",
                  line.op === "+" && "bg-success/15",
                  line.op === "-" && "bg-destructive/15",
                )}
              >
                {`${line.op} ${line.text}`}
              </span>
            ),
          )}
        </pre>
      </div>
      <details className="rounded-md border p-2">
        <summary className="cursor-pointer text-sm font-medium">
          Show yours and current side by side
        </summary>
        <div className="mt-2 grid gap-3 lg:grid-cols-2">
          <Snapshot label="Yours" text={snapshot(mine)} />
          <Snapshot label="Current" text={snapshot(current)} />
        </div>
      </details>
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={busy} onClick={onKeepMine}>
          Keep mine
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onTakeTheirs}>
          Take theirs
        </Button>
      </div>
    </section>
  );
}

function Snapshot({ label, text }: { label: string; text: string }) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id} className="min-w-0 space-y-1">
      <h4 id={id} className="text-sm font-medium">
        {label}
      </h4>
      <pre className="max-h-72 overflow-auto rounded-md border p-3 font-mono text-xs leading-5 whitespace-pre-wrap">
        {text}
      </pre>
    </div>
  );
}
