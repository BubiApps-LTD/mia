// SPDX-License-Identifier: AGPL-3.0-only

import { Fragment, type ReactNode } from "react";

// The Memory tab's Markdown renderer (P19.01, docs/panel/panel.md#memory-tab). Note bodies are untrusted
// text (S-08: an agent wrote them), so this renderer builds React elements from a small, fixed subset of
// Markdown and never parses HTML: raw HTML stays visible text (React escapes it), no element ever carries
// an attribute taken from the body except an http(s) link's href, an image is never loaded (its alt text
// is shown instead) and a web link opens in a new tab without the opener. `[[slug]]`, `[[slug|label]]`
// and `[[slug#heading]]` become in-app links through the `wikilink` callback. No library: the subset
// is the one the memory templates and agents write (headings, paragraphs, lists, quotes, code, rules,
// emphasis, links), and a hand-written renderer keeps the panel bundle small and the sanitizer trivial.

export interface MarkdownOptions {
  /** The element for `[[slug]]`: an in-app link to the note. */
  wikilink: (slug: string, label: string) => ReactNode;
}

const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const HEADING = /^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$/;
const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const BULLET = /^[ \t]*[-*+][ \t]+(.*)$/;
const NUMBERED = /^[ \t]*\d{1,9}[.)][ \t]+(.*)$/;
const QUOTE = /^ {0,3}>[ \t]?(.*)$/;
const WEB = /^https?:\/\/[^\s]+$/i;

// One pass over the inline syntax, earliest match first; the groups name the construct.
const INLINE = new RegExp(
  [
    "(?<code>`+)(?<codeText>[^`]|[^`][\\s\\S]*?[^`])\\k<code>(?!`)",
    "!\\[(?<imageAlt>[^\\]]*)\\]\\([^)]*\\)",
    "\\[\\[(?<wikiSlug>[^\\[\\]|#\\n]*)(?:#(?<wikiHeading>[^\\[\\]|\\n]*))?(?:\\|(?<wikiLabel>[^\\[\\]\\n]*))?\\]\\]",
    '\\[(?<linkText>[^\\]\\n]+)\\]\\(\\s*<?(?<linkHref>[^\\s)>]*)>?(?:\\s+"[^"]*")?\\s*\\)',
    "<(?<autolink>https?:\\/\\/[^\\s<>]+)>",
    "\\*\\*(?<strongA>[^*\\n](?:[\\s\\S]*?[^*\\n])?)\\*\\*",
    "__(?<strongB>[^_\\n](?:[\\s\\S]*?[^_\\n])?)__",
    "\\*(?<emA>[^*\\s](?:[^*\\n]*?[^*\\s])?)\\*",
    "(?<![\\p{L}\\p{N}])_(?<emB>[^_\\s](?:[^_\\n]*?[^_\\s])?)_(?![\\p{L}\\p{N}])",
  ].join("|"),
  "gu",
);

function inline(text: string, options: MarkdownOptions, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index;
    if (at > last) out.push(text.slice(last, at));
    last = at + match[0].length;
    const g = match.groups ?? {};
    const k = `${key}.${String(n++)}`;
    if (g["codeText"] !== undefined) {
      out.push(<code key={k}>{g["codeText"]}</code>);
    } else if (g["imageAlt"] !== undefined) {
      const alt = g["imageAlt"].trim();
      out.push(
        <span key={k} className="text-muted-foreground italic">
          {alt === "" ? "(Image not shown)" : `(Image not shown: ${alt})`}
        </span>,
      );
    } else if (g["wikiSlug"] !== undefined) {
      const slug = g["wikiSlug"].trim();
      const label = (g["wikiLabel"] ?? "").trim() || slug;
      out.push(<Fragment key={k}>{options.wikilink(slug, label)}</Fragment>);
    } else if (g["linkText"] !== undefined) {
      const href = g["linkHref"] ?? "";
      const label = inline(g["linkText"], options, k);
      out.push(
        WEB.test(href) ? (
          <a key={k} href={href} target="_blank" rel="noopener noreferrer">
            {label}
          </a>
        ) : (
          <Fragment key={k}>{label}</Fragment>
        ),
      );
    } else if (g["autolink"] !== undefined) {
      out.push(
        <a key={k} href={g["autolink"]} target="_blank" rel="noopener noreferrer">
          {g["autolink"]}
        </a>,
      );
    } else if (g["strongA"] !== undefined || g["strongB"] !== undefined) {
      out.push(<strong key={k}>{inline(g["strongA"] ?? g["strongB"] ?? "", options, k)}</strong>);
    } else {
      out.push(<em key={k}>{inline(g["emA"] ?? g["emB"] ?? "", options, k)}</em>);
    }
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

type Block =
  | { type: "heading"; level: number; text: string }
  | { type: "paragraph"; text: string }
  | { type: "code"; text: string }
  | { type: "rule" }
  | { type: "list"; ordered: boolean; items: string[] }
  | { type: "quote"; lines: string[] };

function blocks(markdown: string): Block[] {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const out: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length > 0) out.push({ type: "paragraph", text: paragraph.join(" ") });
    paragraph = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] ?? "";
    const fence = FENCE.exec(line);
    if (fence !== null) {
      flush();
      const marker = fence[1] ?? "```";
      const code: string[] = [];
      i++;
      while (i < lines.length && !(lines[i] ?? "").trimStart().startsWith(marker)) {
        code.push(lines[i] ?? "");
        i++;
      }
      out.push({ type: "code", text: code.join("\n") });
      continue;
    }
    if (line.trim() === "") {
      flush();
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading !== null) {
      flush();
      out.push({ type: "heading", level: (heading[1] ?? "#").length, text: heading[2] ?? "" });
      continue;
    }
    if (RULE.test(line)) {
      flush();
      out.push({ type: "rule" });
      continue;
    }
    const bullet = BULLET.exec(line);
    const numbered = bullet === null ? NUMBERED.exec(line) : null;
    if (bullet !== null || numbered !== null) {
      flush();
      const ordered = numbered !== null;
      const text = (bullet ?? numbered)?.[1] ?? "";
      const previous = out.at(-1);
      if (previous?.type === "list" && previous.ordered === ordered) previous.items.push(text);
      else out.push({ type: "list", ordered, items: [text] });
      continue;
    }
    const quote = QUOTE.exec(line);
    if (quote !== null) {
      flush();
      const previous = out.at(-1);
      if (previous?.type === "quote") previous.lines.push(quote[1] ?? "");
      else out.push({ type: "quote", lines: [quote[1] ?? ""] });
      continue;
    }
    // a lazy continuation line of a list item joins the item, else the paragraph
    const previous = out.at(-1);
    if (paragraph.length === 0 && previous?.type === "list" && /^[ \t]+\S/.test(line)) {
      const at = previous.items.length - 1;
      previous.items[at] = `${previous.items[at] ?? ""} ${line.trim()}`;
      continue;
    }
    paragraph.push(line.trim());
  }
  flush();
  return out;
}

// A note's own title is the reader's h2, so the body's headings start one level below it.
const HEADING_TAGS = ["h3", "h4", "h5", "h6", "h6", "h6"] as const;

/** The note body as React elements; nothing in it is ever parsed as HTML. */
export function renderMarkdown(markdown: string, options: MarkdownOptions): ReactNode[] {
  return blocks(markdown).map((block, i) => {
    const key = String(i);
    switch (block.type) {
      case "heading": {
        const Tag = HEADING_TAGS[block.level - 1] ?? "h6";
        return <Tag key={key}>{inline(block.text, options, key)}</Tag>;
      }
      case "paragraph":
        return <p key={key}>{inline(block.text, options, key)}</p>;
      case "code":
        return (
          <pre key={key}>
            <code>{block.text}</code>
          </pre>
        );
      case "rule":
        return <hr key={key} />;
      case "list": {
        const items = block.items.map((item, j) => (
          <li key={j}>{inline(item, options, `${key}.${String(j)}`)}</li>
        ));
        return block.ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>;
      }
      case "quote":
        return <blockquote key={key}>{renderMarkdown(block.lines.join("\n"), options)}</blockquote>;
    }
  });
}
