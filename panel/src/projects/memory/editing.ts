// SPDX-License-Identifier: AGPL-3.0-only

// P19.02: what the note editor needs besides React: the server's limits (copies of
// backend/mia/memory/budget.py, so the counters show the bytes the server refuses at), the kinds'
// templates (copies of backend/mia/memory/kinds.py TEMPLATES), the field a refusal names, a line diff
// for the conflict view, the sessionStorage draft and the `[[` autocomplete query.

export const MAX_TITLE_BYTES = 80;
export const MIN_SUMMARY_BYTES = 20;
export const MAX_SUMMARY_BYTES = 100;
export const MAX_LINE_BYTES = 500;
export const MAX_SLUG_BYTES = 40;

export const HUB_KINDS = [
  "overview",
  "product",
  "ads",
  "revenue",
  "data-notes",
  "decisions",
  "glossary",
  "conventions",
] as const;

export type NoteKind = (typeof HUB_KINDS)[number] | "topic" | "runlog";

export function bodyLimit(kind: string): number {
  if (kind === "overview") return 2_000;
  if (kind === "runlog") return 6_000;
  return 4_000;
}

const HEADINGS: Record<string, readonly string[]> = {
  overview: ["Overview", "What the app is for", "Audience", "Business model", "Positioning"],
  product: ["Product", "Features", "Releases", "Paywall and onboarding", "Repo pointers"],
  ads: ["Ads", "Networks", "Campaign structure and naming", "What was tried and why"],
  revenue: ["Revenue", "Monetisation model", "Products and prices", "Revenue source of truth"],
  "data-notes": [
    "Data notes",
    "Missing sources",
    "Known gaps",
    "Event meanings",
    "Tracking changes",
  ],
  decisions: ["Decisions", "YYYY-MM-DD: decision"],
  glossary: ["Glossary", "Terms", "Campaign codes", "Event names"],
  conventions: ["Conventions", "Rules for agents on this project"],
  topic: ["Topic", "Facts", "Sources"],
};

/** The kind's starting Markdown, as the server's templates write it. */
export function template(kind: string): string {
  const [title, ...rest] = HEADINGS[kind] ?? HEADINGS.topic ?? ["Topic"];
  return [`# ${title ?? "Topic"}`, ...rest.map((h) => `\n## ${h}`)].join("\n") + "\n";
}

const ENCODER = new TextEncoder();

/** UTF-8 bytes, the unit of every memory limit. */
export function bytes(text: string): number {
  return ENCODER.encode(text).length;
}

/** `[line number, bytes]` of every body line over the line limit. */
export function longLines(body: string): [number, number][] {
  const out: [number, number][] = [];
  body.split("\n").forEach((line, i) => {
    const n = bytes(line);
    if (n > MAX_LINE_BYTES) out.push([i + 1, n]);
  });
  return out;
}

export type EditorField = "slug" | "title" | "summary" | "body" | "form";

/** The field a refusal names: the screen says "in summary line 1", the budget "the title of 'x'". */
export function refusalField(code: string, message: string): EditorField {
  const screened = /\bin (title|summary|body) line \d+/.exec(message);
  if (screened !== null) return screened[1] as EditorField;
  const budget = /\bthe (title|summary|body) of '/.exec(message);
  if (budget !== null) return budget[1] as EditorField;
  if (/\bline \d+ of '/.test(message) || /\brunlog entr/.test(message)) return "body";
  if (code === "memory_kind" || code === "memory_exists") return "slug";
  if (code === "memory_duplicate") return "title";
  if (code === "memory_link" || code === "memory_markdown") return "body";
  return "form";
}

/** The refusal in an error answer: `{detail: {code, message}}` or FastAPI's validation list. */
export function refusalOf(error: unknown): { code: string; message: string; field: EditorField } {
  const detail: unknown =
    typeof error === "object" && error !== null && "detail" in error ? error.detail : undefined;
  if (typeof detail === "object" && detail !== null && "message" in detail) {
    const code = "code" in detail ? String(detail.code) : "";
    const message = String(detail.message);
    return { code, message, field: refusalField(code, message) };
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first: unknown = detail[0];
    if (typeof first === "object" && first !== null && "msg" in first) {
      const loc: unknown = "loc" in first ? first.loc : [];
      const named = Array.isArray(loc) ? String(loc[loc.length - 1]) : "";
      const field: EditorField = ["title", "summary", "body"].includes(named)
        ? (named as EditorField)
        : named === "slug"
          ? "slug"
          : "form";
      return { code: "validation", message: String(first.msg), field };
    }
  }
  if (typeof detail === "string") return { code: "", message: detail, field: "form" };
  return { code: "", message: "The note was not saved.", field: "form" };
}

export interface DiffLine {
  op: " " | "-" | "+";
  text: string;
}

/** A line diff from `before` to `after` (longest common subsequence; notes are at most a few KB). */
export function lineDiff(before: string, after: string): DiffLine[] {
  const a = before.split("\n");
  const b = after.split("\n");
  const rows = a.length + 1;
  const cols = b.length + 1;
  const lcs = new Uint16Array(rows * cols);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i * cols + j] =
        a[i] === b[j]
          ? (lcs[(i + 1) * cols + j + 1] ?? 0) + 1
          : Math.max(lcs[(i + 1) * cols + j] ?? 0, lcs[i * cols + j + 1] ?? 0);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ op: " ", text: a[i] ?? "" });
      i++;
      j++;
    } else if ((lcs[(i + 1) * cols + j] ?? 0) >= (lcs[i * cols + j + 1] ?? 0)) {
      out.push({ op: "-", text: a[i] ?? "" });
      i++;
    } else {
      out.push({ op: "+", text: b[j] ?? "" });
      j++;
    }
  }
  for (; i < a.length; i++) out.push({ op: "-", text: a[i] ?? "" });
  for (; j < b.length; j++) out.push({ op: "+", text: b[j] ?? "" });
  return out;
}

/** A run of unchanged lines left out of a compact diff. */
export interface DiffGap {
  gap: number;
}

/**
 * P24.05 (ux-audit X-12): only the changed lines of a diff with `context` unchanged lines around each
 * change; every longer run of unchanged lines becomes one gap that says how many lines it holds.
 */
export function withContext(lines: readonly DiffLine[], context = 2): (DiffLine | DiffGap)[] {
  const keep = lines.map(() => false);
  lines.forEach((line, i) => {
    if (line.op === " ") return;
    for (let k = Math.max(0, i - context); k <= Math.min(lines.length - 1, i + context); k++)
      keep[k] = true;
  });
  const out: (DiffLine | DiffGap)[] = [];
  let gap = 0;
  lines.forEach((line, i) => {
    if (keep[i] === true) {
      if (gap > 0) out.push({ gap });
      gap = 0;
      out.push(line);
    } else gap++;
  });
  if (gap > 0) out.push({ gap });
  return out;
}

export interface Draft {
  kind: string;
  slug: string;
  title: string;
  summary: string;
  body: string;
  /** The revision the text was written on; null for a new note. */
  base: number | null;
}

export function draftKey(projectId: string, slug: string | undefined): string {
  return `mia.memory.draft:${projectId}:${slug ?? "+new"}`;
}

/** The saved draft, or null; storage that is blocked or full never breaks the editor. */
export function loadDraft(key: string): Draft | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (raw === null) return null;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return null;
    const d = parsed as Record<string, unknown>;
    const text = (k: string) => (typeof d[k] === "string" ? d[k] : "");
    return {
      kind: text("kind") || "topic",
      slug: text("slug"),
      title: text("title"),
      summary: text("summary"),
      body: text("body"),
      base: typeof d.base === "number" ? d.base : null,
    };
  } catch {
    return null;
  }
}

export function saveDraft(key: string, draft: Draft): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(draft));
  } catch {
    // blocked or full storage: the text stays in the form, only a reload would lose it
  }
}

export function clearDraft(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // nothing to clear
  }
}

/** The slug prefix typed after an open `[[` right before the caret, or null. */
export function linkQuery(text: string, caret: number): string | null {
  const m = /\[\[([a-z0-9-]*)$/.exec(text.slice(0, caret));
  return m === null ? null : (m[1] ?? "");
}

// P19.03: the history drawer's side-by-side diff.

/** What a revision says, as compared line by line: title, summary, status and body. */
export function revisionText(r: {
  title: string;
  summary: string;
  status: string;
  body: string;
}): string {
  return `${r.title}\n${r.summary}\nStatus: ${r.status}\n\n${r.body}`;
}

export interface SideRow {
  left: string | null;
  right: string | null;
  change: "same" | "removed" | "added" | "changed";
}

/** A line diff as side-by-side rows: unchanged lines on both sides, a removed run next to its added run. */
export function sideBySide(before: string, after: string): SideRow[] {
  const rows: SideRow[] = [];
  let removed: string[] = [];
  let added: string[] = [];
  const flush = () => {
    const n = Math.max(removed.length, added.length);
    for (let i = 0; i < n; i++) {
      const left = removed[i] ?? null;
      const right = added[i] ?? null;
      rows.push({
        left,
        right,
        change: left === null ? "added" : right === null ? "removed" : "changed",
      });
    }
    removed = [];
    added = [];
  };
  for (const line of lineDiff(before, after)) {
    if (line.op === "-") removed.push(line.text);
    else if (line.op === "+") added.push(line.text);
    else {
      flush();
      rows.push({ left: line.text, right: line.text, change: "same" });
    }
  }
  flush();
  return rows;
}

/** The Memory tab's review count (P19.04): held writes plus notes unconfirmed, changed or stale. */
export function toReview(overview: { usage: { to_review: number } } | undefined): number {
  return overview?.usage.to_review ?? 0;
}
