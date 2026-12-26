// SPDX-License-Identifier: AGPL-3.0-only

// Home's one selector (P24.02, ADR-0060, J-20, J-40): what needs the owner, the per project x source
// freshness and the agent activity count. The Home headline, the Needs you rows and the sidebar badges
// all read `needsYou`: the headline counts the rows Home shows (P24.94), and each badge counts the items
// its own page lists, so they are the same number unless one row stands for several items (the
// unassigned row, the ad changes past the list's page). A badge is only given once every query it counts
// has answered (no badge while loading). Counts only: MIA computes no business number here (U-01).

import type {
  ActionsList,
  ActivityEvent,
  ConnectionSummary,
  McpTokenInfo,
  OpenRequests,
  ProjectInfo,
  UnassignedList,
} from "@/api/client";
import type { HeldWrites } from "@/api/queries";
import { actionTitle, type CampaignNames, platformLabel } from "@/actions/shared";
import { connectionHealth } from "@/connections/state";
import { expiresSoonText, utcText } from "@/lib/time";
import { unassignedText } from "@/projects/overview-state";
import {
  type FreshnessBucketKey,
  freshnessBucket,
  FRESHNESS_WORDS,
  plural,
} from "@/shell/freshness";

/** The connection statuses Home lists as needing the owner: failing keys and keys about to expire. */
const NEEDS_KEY: ReadonlySet<string> = new Set([
  "failed",
  "retrying",
  "attention",
  "needs_sign_in",
  "expiring",
]);

export type NeedsYouKind = "ad" | "memory" | "connection" | "request" | "unassigned" | "token";

/** The sidebar items that carry a Needs you badge. */
export type BadgeNav = "approvals" | "connections" | "agents";

/** The sidebar item each kind of row counts towards. */
export const BADGE_OF: Readonly<Record<NeedsYouKind, BadgeNav>> = {
  ad: "approvals",
  memory: "approvals",
  connection: "connections",
  request: "connections",
  unassigned: "connections",
  token: "agents",
};

/**
 * How far ahead an access token's end becomes a Needs you row (P24.94, was a week in P24.60): 3 days, or the
 * last quarter of the token's lifetime when that is shorter, so a 7-day token is no warning when it is made.
 */
const TOKEN_WARN_MS = 3 * 86_400_000;

function tokenWarnMs(createdAt: string, ends: number): number {
  const made = Date.parse(createdAt);
  if (Number.isNaN(made) || made >= ends) return TOKEN_WARN_MS;
  return Math.min(TOKEN_WARN_MS, (ends - made) / 4);
}

/**
 * The unassigned items in words (P24.94): distinct names as they are; once a name repeats, each name once
 * with its networks ("Website traffic on Google Ads and Meta Ads"), a name repeated on one network
 * with its count ("Website traffic (2) on Google Ads"), never "Website traffic, Website traffic".
 */
function unassignedDetail(
  items: readonly {
    name?: string | null;
    account_id?: string | null;
    kind: string;
    source: string;
  }[],
): string {
  const groups = new Map<string, Map<string, number>>();
  for (const item of items) {
    const name = item.name ?? item.account_id ?? item.kind;
    const sources = groups.get(name) ?? new Map<string, number>();
    sources.set(item.source, (sources.get(item.source) ?? 0) + 1);
    groups.set(name, sources);
  }
  const listed = (words: string[]) =>
    words.length <= 1
      ? (words[0] ?? "")
      : `${words.slice(0, -1).join(", ")} and ${words[words.length - 1] ?? ""}`;
  // distinct names read as before; once a name repeats, every name says where it is
  const repeats = groups.size < items.length;
  return [...groups.entries()]
    .map(([name, sources]) => {
      if (!repeats) return name;
      const total = [...sources.values()].reduce((n, c) => n + c, 0);
      const many = total > sources.size ? ` (${String(total)})` : "";
      return `${name}${many} on ${listed([...sources.keys()].map(platformLabel))}`;
    })
    .join(", ");
}

export type NeedsYouLink =
  | { to: "/actions/$proposalId"; proposalId: string }
  | { to: "/actions"; item?: string }
  | { to: "/connections/$connectionId"; connectionId: string }
  | { to: "/connections" }
  | { to: "/connections/unassigned" }
  | { to: "/agents"; section: "tokens" };

export interface NeedsYouRow {
  key: string;
  kind: NeedsYouKind;
  /** What waits, in words. */
  title: string;
  /** The decisive text (agent name, entity, note, cause): shown whole, never cut (J-17). */
  detail: string;
  /** The project it belongs to, when it has one. */
  project: string | null;
  /** The one verb of the row (X-02). */
  verb: string;
  link: NeedsYouLink;
  /** ISO 8601 UTC: when it started waiting, for the oldest-first order. */
  at: string;
  /** The time shown as "since"; null when no source says when it started. */
  since: string | null;
  /**
   * How many waiting items the row stands for: 1, except the one row for the ad changes past the list's
   * page, which counts the rest of the server's `pending_approval` total (KARAR review r1).
   */
  count: number;
}

/** What each part of Needs you read; `undefined` = that query has not answered (or failed). */
export interface NeedsYouInput {
  actions?: ActionsList | undefined;
  /** The held memory writes of every project, once every project's list answered. */
  held?: HeldWrites[] | undefined;
  connections?: ConnectionSummary[] | undefined;
  openRequests?: OpenRequests | undefined;
  unassigned?: UnassignedList | undefined;
  /** The access tokens of `GET /api/mcp` (P24.60): a token the owner made that ends within a week. */
  tokens?: readonly McpTokenInfo[] | undefined;
  /** The synced campaign names, so an ad change reads by its campaign (P24.26). */
  campaignNames?: CampaignNames;
  now?: Date;
}

export interface NeedsYou {
  rows: NeedsYouRow[];
  /** Every query answered: the headline may say a number. */
  complete: boolean;
  /**
   * What the headline counts: the rows Home shows (P24.94). The badges count items, so a row that stands for
   * several (the unassigned row, the ad changes past the list's page) counts once here.
   */
  total: number;
  /** Per sidebar item; present only when every query it counts answered and the count is above 0. */
  badges: Partial<Record<BadgeNav, number>>;
}

/** Every row of Needs you, oldest wait first, and the badge counts from the same rows. */
export function needsYou(input: NeedsYouInput): NeedsYou {
  const rows: NeedsYouRow[] = [];
  const now = input.now ?? new Date();
  for (const proposal of input.actions?.proposals ?? []) {
    for (const action of proposal.actions) {
      if (action.status !== "pending_approval") continue;
      rows.push({
        key: `ad.${action.action_id}`,
        kind: "ad",
        title: "Ad change waits for your approval",
        detail: `${proposal.proposed_by} · ${actionTitle(action, input.campaignNames ?? new Map())}`,
        project: proposal.project_name,
        verb: "Review",
        link: { to: "/actions/$proposalId", proposalId: proposal.proposal_id },
        at: proposal.created_at,
        since: proposal.created_at,
        count: 1,
      });
    }
  }
  // /api/actions returns one page of proposals (50) and the total of pending actions apart: the actions
  // past the page are one row that opens Approvals, so the badge and the headline say the server's total.
  // Approvals pages through `next_before` (P24.21), so the row's "Show older ad changes" reaches them.
  const listedAds = rows.length;
  const moreAds = input.actions === undefined ? 0 : input.actions.pending_approval - listedAds;
  if (moreAds > 0) {
    rows.push({
      key: "ad.more",
      kind: "ad",
      title: `${String(moreAds)} more ad ${moreAds === 1 ? "change waits" : "changes wait"} for your approval`,
      detail: "In Approvals, past the first 50: choose Show older ad changes",
      project: null,
      verb: "Review",
      link: { to: "/actions" },
      at: now.toISOString(),
      since: null,
      count: moreAds,
    });
  }
  for (const project of input.held ?? []) {
    for (const write of project.proposals) {
      if (write.proposal_status !== "pending") continue;
      rows.push({
        key: `memory.${project.projectId}.${write.proposal_id}`,
        kind: "memory",
        title: "Memory edit held for your review",
        detail: `${write.client_name ?? write.actor ?? "Agent"} · ${write.title}`,
        project: project.projectName,
        verb: "Review",
        link: { to: "/actions", item: `memory.${project.projectId}.${write.proposal_id}` },
        at: write.created_at,
        since: write.created_at,
        count: 1,
      });
    }
  }
  for (const connection of input.connections ?? []) {
    const health = connectionHealth(connection, now);
    if (!NEEDS_KEY.has(health.kind)) continue;
    rows.push({
      key: `connection.${connection.connection_id}`,
      kind: "connection",
      // P24.58 (INDIE-17): a sign-in is its own state with one name, never "is failing"
      title:
        health.kind === "expiring"
          ? `${connection.display_name} key expires soon`
          : health.kind === "needs_sign_in"
            ? `${connection.display_name} needs sign-in`
            : `${connection.display_name} is failing`,
      detail: health.kind === "needs_sign_in" ? "Nothing syncs until you sign in" : health.text,
      project: connection.projects.map((p) => p.name).join(", ") || null,
      verb: health.kind === "needs_sign_in" ? "Sign in" : "Replace key",
      link: { to: "/connections/$connectionId", connectionId: connection.connection_id },
      at: connection.last_sync_at ?? now.toISOString(),
      since: null, // the summary does not say when the failure began
      count: 1,
    });
  }
  for (const request of input.openRequests?.requests ?? []) {
    if (request.purpose === "review") continue; // its action is already a row above
    rows.push({
      key: `request.${request.connection_id ?? ""}.${request.created_at}`,
      kind: "request",
      title:
        request.purpose === "oauth"
          ? "A sign-in page waits for you"
          : "A key entry page waits for you",
      detail: `${request.requester} · ${request.connection_name ?? "a connection"}`,
      project: request.project_name,
      verb: "Open",
      link: { to: "/connections" },
      at: request.created_at,
      since: request.created_at,
      count: 1,
    });
  }
  const unassigned = input.unassigned;
  if (unassigned !== undefined) {
    // P24.33: the row counts what it names, in the words of Projects and Connections (`unassignedText`),
    // so the Connections badge, its banner, the palette and Home say the same number and unit
    const open = <T extends { assigned_project_id: string | null }>(list: readonly T[]) =>
      list.filter((i) => i.assigned_project_id === null);
    const only = {
      campaigns: open(unassigned.campaigns),
      ad_units: open(unassigned.ad_units),
      store_apps: open(unassigned.store_apps),
      truncated: unassigned.truncated,
    };
    const items = [...only.campaigns, ...only.ad_units, ...only.store_apps];
    const title = unassignedText(only);
    if (items.length > 0 && title !== null) {
      rows.push({
        key: "unassigned",
        kind: "unassigned",
        title,
        detail: unassignedDetail(items),
        project: null,
        verb: "Assign",
        link: { to: "/connections/unassigned" },
        at: unassigned.published_at ?? now.toISOString(),
        since: null,
        count: items.length,
      });
    }
  }
  for (const token of input.tokens ?? []) {
    // P24.60 (OPS-03): only a token the owner made; a grant never ends and a helper lasts 12 hours by design
    if (token.kind !== "token" || !token.active || token.revoked_at !== null) continue;
    const at = token.expires_at ?? null;
    if (at === null) continue;
    const ends = Date.parse(at);
    if (Number.isNaN(ends)) continue;
    const ahead = ends - now.getTime();
    if (ahead <= 0 || ahead > tokenWarnMs(token.created_at, ends)) continue;
    rows.push({
      key: `token.${token.token_id}`,
      kind: "token",
      title: `Access token ${token.name} expires ${utcText(at)}${expiresSoonText(at, now)}`,
      detail: "It stops working then; make a new one and give it to the agent",
      project: null,
      verb: "Open",
      link: { to: "/agents", section: "tokens" },
      at,
      since: null,
      count: 1,
    });
  }
  rows.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));

  const answered: Record<BadgeNav, boolean> = {
    approvals: input.actions !== undefined && input.held !== undefined,
    connections:
      input.connections !== undefined &&
      input.openRequests !== undefined &&
      input.unassigned !== undefined,
    agents: input.tokens !== undefined,
  };
  const badges: NeedsYou["badges"] = {};
  for (const nav of ["approvals", "connections", "agents"] as const) {
    if (!answered[nav]) continue;
    const count = rows.filter((r) => BADGE_OF[r.kind] === nav).reduce((n, r) => n + r.count, 0);
    if (count > 0) badges[nav] = count;
  }
  return {
    rows,
    complete: answered.approvals && answered.connections && answered.agents,
    total: rows.length,
    badges,
  };
}

const NUMBER_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"];

/** "Five items need you.", "One item needs you.", "Nothing needs you." */
export function needsYouHeadline(total: number): string {
  if (total === 0) return "Nothing needs you.";
  const word = NUMBER_WORDS[total] ?? String(total);
  return `${word} ${total === 1 ? "item needs" : "items need"} you.`;
}

/** One source of a project on Home's Freshness card. */
export interface FreshnessCell {
  source: string;
  name: string;
  bucket: FreshnessBucketKey;
  label: string;
  /** The newest day the published data covers (`sync.covered_through`), of the deciding connection. */
  coveredThrough: string | null;
  /** ISO 8601 UTC of its last successful sync (the incremental lane, else `last_sync_at`). */
  lastSuccess: string | null;
}

/** One project's row of the freshness grid: each source it uses in one bucket. */
export interface ProjectFreshness {
  projectId: string;
  name: string;
  cells: FreshnessCell[];
  /** "8 project × source · 7 Fresh · 1 Off" style text for the row, with its unit. */
  label: string;
}

const WORST: readonly FreshnessBucketKey[] = ["failing", "quiet", "off", "demo", "fresh"];

/** The projects a connection serves: its bound projects, else the project that owns it. */
function projectsOf(c: ConnectionSummary): string[] {
  if (c.projects.length > 0) return c.projects.map((p) => p.project_id);
  return c.owner_project_id === null ? [] : [c.owner_project_id];
}

function segmentsLabel(buckets: readonly FreshnessBucketKey[]): string {
  const parts = WORST.slice()
    .reverse()
    .flatMap((b) => {
      const n = buckets.filter((x) => x === b).length;
      return n === 0 ? [] : [`${String(n)} ${FRESHNESS_WORDS[b]}`];
    });
  return [`${String(buckets.length)} project × source`, ...parts].join(" · ");
}

/**
 * Freshness per project and source (P24.02): a source in error on two projects counts once per project
 * x source, and the unit says so, so it is never mixed with the pill's connection count (J-16). Two
 * connections of one source in one project show the worse state. A demo source never pulls a window,
 * so its data-through day is the demo window end (`demoEnd`, P24.90), the day the demo band shows.
 */
export function projectFreshness(
  connections: readonly ConnectionSummary[],
  projects: readonly Pick<ProjectInfo, "project_id" | "name">[],
  now: Date = new Date(),
  demoEnd: string | null = null,
): ProjectFreshness[] {
  const out: ProjectFreshness[] = [];
  for (const project of projects) {
    const bySource = new Map<string, FreshnessCell>();
    for (const c of connections) {
      if (!projectsOf(c).includes(project.project_id)) continue;
      const { bucket, label } = freshnessBucket(connectionHealth(c, now).kind);
      const prior = bySource.get(c.source);
      if (prior === undefined || WORST.indexOf(bucket) < WORST.indexOf(prior.bucket)) {
        // the connection that decides the bucket also supplies the dates (P24.33)
        bySource.set(c.source, {
          source: c.source,
          name: c.display_name,
          bucket,
          label,
          coveredThrough:
            bucket === "demo"
              ? (c.sync.covered_through ?? demoEnd ?? null)
              : c.sync.covered_through,
          lastSuccess: c.sync.incremental?.last_success_at ?? c.last_sync_at,
        });
      }
    }
    const cells = [...bySource.values()].sort((a, b) => a.source.localeCompare(b.source));
    if (cells.length === 0) continue;
    out.push({
      projectId: project.project_id,
      name: project.name,
      cells,
      label: segmentsLabel(cells.map((c) => c.bucket)),
    });
  }
  return out;
}

/** "2 agents · 29 calls": distinct agents (token, else name) and their calls over the given sessions. */
export function agentActivityLabel(sessions: readonly ActivityEvent[]): string {
  const agents = new Set(sessions.map((s) => s.token_id ?? s.actor));
  const calls = sessions.reduce((n, s) => n + (s.call_count ?? s.calls?.length ?? 0), 0);
  return `${plural(agents.size, "agent")} · ${plural(calls, "call")}`;
}
