// SPDX-License-Identifier: AGPL-3.0-only

import { useId } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { SearchPages } from "@/hooks/use-search-pages";

export const SEARCH_LABEL = "Search apps, campaigns, or IDs";

/** The always-visible search box above a discovery list (P11.28). */
export function ListSearch({
  query,
  onChange,
  label = SEARCH_LABEL,
}: {
  query: string;
  onChange: (query: string) => void;
  label?: string;
}) {
  const id = useId();
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Input
        id={id}
        type="search"
        placeholder={label}
        autoComplete="off"
        value={query}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    </div>
  );
}

/** "No matches for …" when the search filters every row out. */
export function NoMatches({ query }: { query: string }) {
  return (
    <p role="status" className="text-sm text-muted-foreground">
      No matches for “{query.trim()}”.
    </p>
  );
}

/** "Showing X–Y of Z" and Previous/Next under a searched list (P11.28). */
export function ListPager({ pages, label }: { pages: SearchPages<unknown>; label: string }) {
  const countId = useId();
  if (pages.total === 0) return null;
  return (
    <nav aria-label={label} className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <p id={countId} aria-live="polite" className="text-muted-foreground">
        Showing {pages.first}–{pages.last} of {pages.total}
      </p>
      {pages.pageCount > 1 ? (
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={pages.page === 0}
            aria-describedby={countId}
            onClick={pages.previous}
          >
            Previous
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={pages.page >= pages.pageCount - 1}
            aria-describedby={countId}
            onClick={pages.next}
          >
            Next
          </Button>
        </div>
      ) : null}
    </nav>
  );
}
