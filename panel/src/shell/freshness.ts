// SPDX-License-Identifier: AGPL-3.0-only

// The freshness pill's model (P24.01, ADR-0060, J-16, J-21). One function maps a connection's status
// (`HealthKind`, connections/state.ts) to a pill state, so a change of the mapping is one edit; the
// mapping is the default of docs/product/public-readiness-panel-readme-tasks.md. The pill counts
// connections and says so; Home's project x source counts are a different unit (P24.02).

/** The four pill states, in the order the pill lists them. */
export const FRESHNESS_STATES = ["fresh", "quiet", "failing", "off"] as const;
export type FreshnessState = (typeof FRESHNESS_STATES)[number];

/** The pill states plus the separate "Demo data" segment. */
export const FRESHNESS_BUCKETS = [...FRESHNESS_STATES, "demo"] as const;
export type FreshnessBucketKey = (typeof FRESHNESS_BUCKETS)[number];

export const FRESHNESS_WORDS: Readonly<Record<FreshnessBucketKey, string>> = {
  fresh: "Fresh",
  quiet: "Quiet",
  failing: "Failing",
  off: "Off",
  demo: "Demo data",
};

const BUCKET_OF: Readonly<Record<string, FreshnessBucketKey>> = {
  verified: "fresh",
  data: "fresh",
  syncing: "fresh",
  queued: "fresh",
  unpublished: "quiet",
  binding: "quiet",
  untested: "quiet",
  expiring: "quiet",
  failed: "failing",
  retrying: "failing",
  attention: "failing",
  needs_sign_in: "failing",
  no_credential: "off",
  demo: "demo",
};

export interface FreshnessBucket {
  bucket: FreshnessBucketKey;
  /** The bucket word, or the raw kind for a kind this panel does not know. */
  label: string;
}

/** The pill bucket of a connection status; an unknown status is Off under its own name, never Fresh. */
export function freshnessBucket(kind: string): FreshnessBucket {
  const bucket = Object.hasOwn(BUCKET_OF, kind) ? BUCKET_OF[kind] : undefined;
  if (bucket === undefined) return { bucket: "off", label: kind };
  return { bucket, label: FRESHNESS_WORDS[bucket] };
}

export interface FreshnessSegment {
  bucket: FreshnessBucketKey;
  count: number;
}

export interface FreshnessSummary {
  /** Connections counted by the pill (demo connections are not among them). */
  total: number;
  /** The pill's headline state: the worst one present; `demo` when only demo data exists. */
  state: FreshnessState | "demo" | null;
  /** The non-empty segments, in FRESHNESS_BUCKETS order. */
  segments: FreshnessSegment[];
  /** The full sentence with its unit, e.g. "12 connections · 8 fresh · 2 failing". */
  label: string;
}

const WORST_FIRST: readonly FreshnessState[] = ["failing", "quiet", "fresh", "off"];

/** "1 connection", "2 connections". */
export function plural(count: number, word: string): string {
  return `${String(count)} ${word}${count === 1 ? "" : "s"}`;
}

/** Count connection statuses into the pill's segments and its labelled sentence. */
export function summarizeFreshness(kinds: readonly string[]): FreshnessSummary {
  const counts = new Map<FreshnessBucketKey, number>();
  for (const kind of kinds) {
    const { bucket } = freshnessBucket(kind);
    counts.set(bucket, (counts.get(bucket) ?? 0) + 1);
  }
  const segments = FRESHNESS_BUCKETS.flatMap((bucket) => {
    const count = counts.get(bucket) ?? 0;
    return count === 0 ? [] : [{ bucket, count }];
  });
  const demo = counts.get("demo") ?? 0;
  const total = kinds.length - demo;
  if (total === 0) {
    if (demo === 0) return { total, state: null, segments, label: "No connections" };
    return { total, state: "demo", segments, label: plural(demo, "demo data connection") };
  }
  const state = WORST_FIRST.find((s) => (counts.get(s) ?? 0) > 0) ?? null;
  const parts = segments.map(
    (s) => `${String(s.count)} ${FRESHNESS_WORDS[s.bucket].toLowerCase()}`,
  );
  return { total, state, segments, label: [plural(total, "connection"), ...parts].join(" · ") };
}

/**
 * The text colour of each segment (tokens only). Quiet is the neutral muted token, never the warning
 * colour that Blocked and Failing use (J-21); every state also carries its own icon and word, so none
 * relies on colour (e2e/contrast-rendered.spec.ts checks the drawn pixels and colour-vision views).
 */
export const FRESHNESS_TONE_CLASS: Readonly<Record<FreshnessBucketKey, string>> = {
  fresh: "text-success",
  quiet: "text-muted-foreground",
  failing: "text-destructive",
  off: "text-muted-foreground",
  demo: "text-info",
};

/** The pill's outer class string (shared with the rendered-contrast specimen). */
export const FRESHNESS_PILL_CLASS =
  "inline-flex items-center gap-3 rounded-full border-2 border-border bg-card px-3 py-1 text-xs whitespace-nowrap";
