// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";

/** Rows per page of a discovery list (P11.28). */
export const PAGE_SIZE = 10;

/** True when every word of the query appears, case-insensitively, in one of the texts. */
export function matchesQuery(
  query: string,
  texts: readonly (string | null | undefined)[],
): boolean {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const haystack = texts
    .filter((t): t is string => typeof t === "string")
    .join("\n")
    .toLowerCase();
  return words.every((w) => haystack.includes(w));
}

export interface SearchPages<T> {
  query: string;
  setQuery: (query: string) => void;
  /** The filtered list's size. */
  total: number;
  /** Zero-based, clamped to the last page. */
  page: number;
  pageCount: number;
  /** One-based positions of the first and last shown row; 0 and 0 when nothing matches. */
  first: number;
  last: number;
  items: T[];
  previous: () => void;
  next: () => void;
}

/**
 * Client-side search and paging of a discovery list (P11.28). A new query or a new `resetKey` (a rerun
 * discovery) goes back to page 1; a changed item (an assignment) keeps the query and the page, which is
 * only clamped when the list got shorter than it.
 */
export function useSearchPages<T>(
  all: readonly T[],
  textsOf: (item: T) => readonly (string | null | undefined)[],
  resetKey: unknown,
  pageSize: number = PAGE_SIZE,
): SearchPages<T> {
  const [query, setQueryState] = useState("");
  const [page, setPage] = useState(0);
  const [seenKey, setSeenKey] = useState(resetKey);
  if (!Object.is(seenKey, resetKey)) {
    setSeenKey(resetKey);
    setPage(0);
  }
  const filtered = all.filter((item) => matchesQuery(query, textsOf(item)));
  const total = filtered.length;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const current = Math.min(page, pageCount - 1);
  const start = current * pageSize;
  const items = filtered.slice(start, start + pageSize);
  return {
    query,
    setQuery: (value) => {
      setQueryState(value);
      setPage(0);
    },
    total,
    page: current,
    pageCount,
    first: total === 0 ? 0 : start + 1,
    last: start + items.length,
    items,
    previous: () => {
      setPage(Math.max(0, current - 1));
    },
    next: () => {
      setPage(Math.min(pageCount - 1, current + 1));
    },
  };
}
