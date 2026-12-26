// SPDX-License-Identifier: AGPL-3.0-only

import { lazyRouteComponent } from "@tanstack/react-router";

// Pages load on demand (P24.17, ADR-0063): every page outside the first screen is its area's chunk. While a
// chunk loads, the page area shows the shared loading state; a chunk that fails to load (a tab left open
// across an upgrade asks for a file name the new build no longer has) shows the error state with Reload
// (both in page-states.tsx).

/** A page chunk that could not be fetched or evaluated. */
export class PageChunkError extends Error {
  constructor(cause: unknown) {
    super("A page of the panel could not be loaded.", { cause });
    this.name = "PageChunkError";
  }
}

/** The full reload the error state offers; an object so a test can replace it. */
export const pageReload = {
  reload(): void {
    window.location.reload();
  },
};

/**
 * One export of an area chunk as a route component with `.preload()`, so the router fetches the chunk
 * while it matches the route. The import's error is wrapped: the router's own reload-once on a missing
 * module never runs, and the reader sees the error state with Reload instead.
 */
export function lazyPage<T extends Record<string, unknown>, K extends keyof T & string>(
  importer: () => Promise<T>,
  name: K,
) {
  return lazyRouteComponent(
    () =>
      importer().catch((cause: unknown) => {
        throw new PageChunkError(cause);
      }),
    name,
  );
}

/**
 * A route component that wraps a lazy page (to pass it params or search): it preloads the page's chunk
 * as the lazy page itself would.
 */
export function preloading<C extends object>(
  component: C,
  page: { preload?: () => Promise<void> | undefined },
): C & { preload: () => Promise<void> | undefined } {
  return Object.assign(component, { preload: () => page.preload?.() });
}
