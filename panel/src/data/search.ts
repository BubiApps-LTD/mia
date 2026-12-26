// SPDX-License-Identifier: AGPL-3.0-only

// The Data page's URL state (P20.05), shared by the route's validateSearch and the page.

export const LAYERS = ["core", "link", "hist", "meta", "raw"] as const;
export type Layer = (typeof LAYERS)[number];
export const TABS = ["tables", "freshness", "sql"] as const;
export type DataTab = (typeof TABS)[number];
const TABLE_NAME = /^[a-z_]+\.[a-z0-9_]+$/;

/** The Data page's URL state (P20.05): tab, scope, the selected table, the tree's layer chip and search. */
export interface DataSearch {
  tab?: DataTab;
  sql?: string;
  project?: string;
  table?: string;
  layer?: Layer;
  q?: string;
}

/** A change to the URL state; `undefined` removes a value. */
export type SearchPatch = { [K in keyof DataSearch]?: DataSearch[K] | undefined };

export function isOneOf<T extends string>(values: readonly T[], value: unknown): value is T {
  return typeof value === "string" && (values as readonly string[]).includes(value);
}

/** Keeps the known, well-formed search values; anything else is dropped (`?tab=bogus` opens Tables). */
export function parseDataSearch(search: Record<string, unknown>): DataSearch {
  const { tab, sql, project, table, layer, q } = search;
  return {
    ...(isOneOf(TABS, tab) ? { tab } : {}),
    ...(typeof sql === "string" && sql.trim() !== "" && sql.length <= 20_000 ? { sql } : {}),
    ...(typeof project === "string" && project !== "" && project.length <= 200 ? { project } : {}),
    ...(typeof table === "string" && table.length <= 200 && TABLE_NAME.test(table)
      ? { table }
      : {}),
    ...(isOneOf(LAYERS, layer) ? { layer } : {}),
    ...(typeof q === "string" && q !== "" && q.length <= 200 ? { q } : {}),
  };
}
