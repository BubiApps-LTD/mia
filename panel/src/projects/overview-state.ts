// SPDX-License-Identifier: AGPL-3.0-only

import type {
  ActionsList,
  ConnectionSummary,
  McpTab,
  ProjectInfo,
  SetupState,
  UnassignedList,
} from "@/api/client";
import {
  combinedHealth,
  connectionHealth,
  firstSyncLine,
  type Health,
  signInProvider,
  syncFailed,
} from "@/connections/state";
import { resumeText, type StepNumber } from "@/setup/steps";
import { connectionsState, EXPIRY_WARNING_DAYS } from "@/sources/shared";
import { FRESHNESS_WORDS, summarizeFreshness } from "@/shell/freshness";

// The Projects page and a project's Overview tab (P13.08) show setup and sync state only: what is
// connected, what is broken and what to do next. No business number is computed here (U-01); the
// counts are workflow state (connections, apps, approvals waiting), as the sidebar badges are.

/**
 * A connection that counts as connected: a saved credential, or the demo data set's connection, which
 * has data without one (P13.27, R-04: the demo never reads "No source connected").
 */
export function isConnected(c: Pick<ConnectionSummary, "credential_set" | "demo">): boolean {
  return c.credential_set || c.demo;
}

/** A project's connected sources: a connected one the project owns or has at least one part bound from. */
export function projectConnections(
  projectId: string,
  connections: readonly ConnectionSummary[],
): ConnectionSummary[] {
  return connections.filter(
    (c) =>
      isConnected(c) &&
      (c.owner_project_id === projectId || c.projects.some((p) => p.project_id === projectId)),
  );
}

/** One source of a project: its provider, the connections behind it and their combined state. */
export interface ProjectSource {
  source: string;
  name: string;
  /** The one status model (P13.25): the connection that needs the owner first, else the furthest data state. */
  state: Health;
  connections: ConnectionSummary[];
}

/** A source's combined state on a project card or Overview: the same words as everywhere (P13.25). */
export function sourceState(list: readonly ConnectionSummary[], now: Date = new Date()): Health {
  return combinedHealth(list, now) ?? { kind: "no_credential", text: "No credential" };
}

/** The project's sources, one per provider in name order, each with the state of its connections. */
export function projectSources(
  projectId: string,
  connections: readonly ConnectionSummary[],
  now: Date = new Date(),
): ProjectSource[] {
  const bySource = new Map<string, ConnectionSummary[]>();
  for (const c of projectConnections(projectId, connections)) {
    bySource.set(c.source, [...(bySource.get(c.source) ?? []), c]);
  }
  return [...bySource.entries()]
    .map(([source, list]) => ({
      source,
      name: list[0]?.display_name ?? source,
      state: sourceState(list, now),
      connections: list,
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export type StatusKind =
  | "attention"
  | "expiring"
  | "sign_in"
  | "connected"
  | "syncing"
  | "queued"
  | "demo"
  | "no_source"
  | "not_set_up";

/** A project's status line: an icon kind plus words, never colour alone. */
export interface ProjectStatus {
  kind: StatusKind;
  text: string;
}

const WAITING: readonly Health["kind"][] = ["queued", "syncing", "verified"];

export function projectStatus(
  project: ProjectInfo,
  sources: readonly ProjectSource[],
  now: Date = new Date(),
): ProjectStatus {
  const broken = sources.filter((s) => s.state.kind === "attention").length;
  if (broken > 0) {
    return {
      kind: "attention",
      text: broken === 1 ? "1 source needs attention" : `${String(broken)} sources need attention`,
    };
  }
  const expiring = sources.find((s) => s.state.kind === "expiring");
  if (expiring !== undefined) {
    return { kind: "expiring", text: `${expiring.name}: ${expiring.state.text.toLowerCase()}` };
  }
  const signIn = sources.find((s) => s.state.kind === "needs_sign_in");
  if (signIn !== undefined) return { kind: "sign_in", text: `${signIn.name} needs sign-in` };
  const untested = sources.find((s) => s.state.kind === "untested");
  if (untested !== undefined) return { kind: "expiring", text: `${untested.name}: key not tested` };
  // P13.25: a failed sync is never "connected" or "waiting"; P11.54: one being retried is still failed
  const failing = sources.filter((s) => s.state.kind === "failed" || s.state.kind === "retrying");
  const [firstFailing] = failing;
  if (firstFailing !== undefined) {
    const retrying = failing.every((s) => s.state.kind === "retrying");
    return {
      kind: "attention",
      text:
        failing.length === 1
          ? `${firstFailing.name}: ${retrying ? "retrying" : "sync failed"}`
          : `${String(failing.length)} sources: ${retrying ? "retrying" : "sync failed"}`,
    };
  }
  const pending = sources.filter((s) => WAITING.includes(s.state.kind));
  if (pending.length > 0) {
    const withData = sources.length - pending.length;
    if (withData > 0) {
      return {
        kind: "syncing",
        text: `${String(withData)} of ${String(sources.length)} sources have data; the rest wait for their first sync`,
      };
    }
    // R-06: when the first sync starts, never a bare "waiting"
    const first = pending[0]?.connections.find((c) => !c.sync.has_data);
    const line = first === undefined ? null : firstSyncLine(first, now);
    return {
      kind: pending.some((s) => s.state.kind === "syncing") ? "syncing" : "queued",
      text: line ?? "Waiting for the first sync",
    };
  }
  if (sources.length > 0 && sources.every((s) => s.state.kind === "demo")) {
    // P13.27 (R-04): demo sources are connected, with demo data that never syncs
    return {
      kind: "demo",
      text:
        sources.length === 1
          ? "Demo data · 1 source connected"
          : `Demo data · ${String(sources.length)} sources connected`,
    };
  }
  if (sources.length > 0) {
    return {
      kind: "connected",
      text:
        sources.length === 1 ? "1 source connected" : `${String(sources.length)} sources connected`,
    };
  }
  if (project.apps.length === 0) return { kind: "not_set_up", text: "No apps or sources yet" };
  return { kind: "no_source", text: "No source connected" };
}

/**
 * Whether the Overview's status line would repeat what the lists under it say (P13.31): a first sync
 * ahead is said by its first-sync line (with Sync now), and a problem by its "Needs your attention" row
 * (with its fix). The line stays when nothing below says the same.
 */
export function statusRepeated(
  status: ProjectStatus,
  items: readonly Pick<AttentionItem, "key">[],
  waiting: readonly unknown[],
): boolean {
  const problems = items.filter((item) => item.key !== "approvals");
  switch (status.kind) {
    case "queued":
    case "syncing":
      return waiting.length > 0;
    case "attention":
    case "sign_in":
      return problems.length > 0;
    case "expiring":
      // "Key not tested" has no attention row; an expiring key has one
      return problems.some((item) => /^(expiring|expired|auth)-/.test(item.key));
    default:
      return false;
  }
}

/** A connection whose first sync is still ahead, with the sentence that says when it starts (R-06). */
export interface WaitingSync {
  connection: ConnectionSummary;
  text: string;
}

/**
 * The connections still waiting for their first sync (P13.25, R-06): Projects and Overview list them
 * with Sync now instead of "All good". A connection that needs sign-in is an attention row instead.
 */
export function waitingSyncs(
  connections: readonly ConnectionSummary[],
  projectId?: string,
  now: Date = new Date(),
): WaitingSync[] {
  const scoped =
    projectId === undefined
      ? connections.filter((c) => c.credential_set)
      : projectConnections(projectId, connections);
  return (
    scoped
      // a failed first sync is an attention row ("the last sync failed"), not a wait
      .filter(
        (c) =>
          !c.demo &&
          !c.sync.has_data &&
          // P11.50: synced but not published is no longer a first sync ahead
          !c.sync.awaiting_publish &&
          !c.needs_sign_in &&
          !syncFailed(c.sync),
      )
      .map((c) => {
        const line = firstSyncLine(c, now);
        // "Waiting for RevenueCat's first sync" names it already; a time reads "RevenueCat · First sync at…"
        const text =
          line === null || line.startsWith("Waiting for") ? line : `${c.display_name} · ${line}`;
        return { connection: c, text };
      })
      .filter((w): w is WaitingSync => w.text !== null)
      .sort((a, b) => a.connection.display_name.localeCompare(b.connection.display_name))
  );
}

/** The actions of a project's open proposals that wait for the owner's approval (U-02). */
export function pendingApprovals(projectId: string, actions: ActionsList | undefined): number {
  if (actions === undefined) return 0;
  return actions.proposals
    .filter((p) => p.project_id === projectId)
    .reduce((sum, p) => sum + (p.statuses.pending_approval ?? 0), 0);
}

/** Where a fix action leads: a panel route, with its parameters. */
export type FixTarget =
  | { to: "/settings/security" }
  | { to: "/agents" }
  | { to: "/actions" }
  | { to: "/connections/unassigned" }
  | { to: "/setup"; step?: StepNumber }
  | { to: "/projects"; hash: "new-project" }
  | { to: "/connections/$connectionId"; connectionId: string }
  | {
      to:
        | "/projects/$projectId/apps"
        | "/projects/$projectId/sources"
        | "/projects/$projectId/repos"
        | "/projects/$projectId/memory";
      projectId: string;
    };

export interface ChecklistItem {
  id: "wizard" | "key" | "project" | "app" | "source" | "agent";
  label: string;
  done: boolean;
  action: { label: string; target: FixTarget };
}

export interface ChecklistInput {
  setup: SetupState;
  projects: readonly ProjectInfo[];
  connections: readonly ConnectionSummary[];
  mcp: McpTab;
  /** The step left with "Finish later" (P11.18); an unfinished wizard leads the list with "Continue setup". */
  resume?: StepNumber | null;
}

/**
 * "Finish setting up": computed from the same state the project cards show, so the list can never say
 * "Connect a source" while a card shows a connected one (judging defect, persona U-07). The first
 * project without an app or a source is where the fix action leads.
 */
export function setupChecklist({
  setup,
  projects,
  connections,
  mcp,
  resume = null,
}: ChecklistInput): ChecklistItem[] {
  const key = setup.master_key;
  const keySaved = !key.generated || key.downloaded_at !== null;
  const first = projects[0];
  const withoutApp = projects.find((p) => p.apps.length === 0) ?? first;
  const hasApp = projects.some((p) => p.apps.length > 0);
  const hasSource = projects.some((p) => projectConnections(p.project_id, connections).length > 0);
  const withoutSource =
    projects.find((p) => projectConnections(p.project_id, connections).length === 0) ?? first;
  const newProject: FixTarget = { to: "/projects", hash: "new-project" };
  const wizard: ChecklistItem[] = setup.completed
    ? []
    : [
        {
          id: "wizard",
          label: resume === null ? "Setup wizard" : resumeText(resume),
          done: false,
          action: {
            label: "Continue setup",
            target: resume === null ? { to: "/setup" } : { to: "/setup", step: resume },
          },
        },
      ];
  return [
    ...wizard,
    {
      id: "key",
      // P24.84: MIA cannot back up a key file the owner supplied; it only reminds them to keep a copy
      label: key.generated
        ? "Back up encryption key"
        : "Keep a copy of your key file (you supplied it)",
      done: keySaved,
      action: { label: "See where the key file is", target: { to: "/settings/security" } },
    },
    {
      id: "project",
      label: "Create project",
      done: projects.length > 0,
      action: { label: "New project", target: newProject },
    },
    {
      id: "app",
      label: "Add app",
      done: hasApp,
      action: {
        label: "Add app",
        target:
          withoutApp === undefined
            ? newProject
            : { to: "/projects/$projectId/apps", projectId: withoutApp.project_id },
      },
    },
    {
      id: "source",
      label: "Connect a source",
      done: hasSource,
      action: {
        label: "Connect a source",
        target:
          withoutSource === undefined
            ? newProject
            : { to: "/projects/$projectId/sources", projectId: withoutSource.project_id },
      },
    },
    {
      id: "agent",
      label: "Connect your agent",
      done: mcp.tokens.some((t) => t.active),
      action: { label: "Create token", target: { to: "/agents" } },
    },
  ];
}

export interface AttentionItem {
  key: string;
  text: string;
  action: { label: string; target: FixTarget };
}

export interface AttentionInput {
  connections: readonly ConnectionSummary[];
  actions?: ActionsList | undefined;
  unassigned?: UnassignedList | undefined;
  /** Limit the list to one project: its connections and its approvals; no account-wide rows. */
  projectId?: string | undefined;
  now?: Date | undefined;
}

/** "Needs your attention": one row per problem, each with exactly one fix action. */
export function attentionItems({
  connections,
  actions,
  unassigned,
  projectId,
  now = new Date(),
}: AttentionInput): AttentionItem[] {
  const items: AttentionItem[] = [];
  const scoped =
    projectId === undefined
      ? connections.filter((c) => c.credential_set)
      : projectConnections(projectId, connections);
  for (const c of [...scoped].sort((a, b) => a.display_name.localeCompare(b.display_name))) {
    const fix = (label: string) => ({
      label,
      target: { to: "/connections/$connectionId" as const, connectionId: c.connection_id },
    });
    const state = connectionsState([c], now);
    if (c.status === "auth_error") {
      items.push({
        key: `auth-${c.connection_id}`,
        text: `${c.display_name}: the source rejected the saved key`,
        action: fix("Reconnect"),
      });
    } else if (state?.text === "Expired") {
      items.push({
        key: `expired-${c.connection_id}`,
        text: `${c.display_name}: the access has expired`,
        action: fix("Renew access"),
      });
    } else if (state?.tone === "warning") {
      items.push({
        key: `expiring-${c.connection_id}`,
        text: `${c.display_name}: ${state.text.toLowerCase()} (within ${String(EXPIRY_WARNING_DAYS)} days)`,
        action: fix("Renew access"),
      });
    } else if (c.needs_sign_in) {
      // R-02: nothing syncs until the owner signs in; the connection page's banner has the button
      items.push({
        key: `sign-in-${c.connection_id}`,
        text: `${c.display_name}: sign in with ${signInProvider(c.source)} so MIA can sync it`,
        action: fix("Sign in"),
      });
    } else if (c.status !== "untested" && syncFailed(c.sync)) {
      // P13.25: the connection page's Sync errors say why; Sync now there retries at once
      items.push({
        key: `sync-failed-${c.connection_id}`,
        text: `${c.display_name}: the last sync failed`,
        action: fix("See the error"),
      });
    } else if (projectId === undefined && c.level === "account" && c.projects.length === 0) {
      items.push({
        key: `unused-${c.connection_id}`,
        text: `${c.display_name} is connected, but no project uses it yet`,
        action: fix("Assign to a project"),
      });
    }
  }
  const pending =
    projectId === undefined
      ? (actions?.pending_approval ?? 0)
      : pendingApprovals(projectId, actions);
  if (pending > 0) {
    items.push({
      key: "approvals",
      text:
        pending === 1
          ? "1 ad change waits for your approval"
          : `${String(pending)} ad changes wait for your approval`,
      action: { label: "Review", target: { to: "/actions" } },
    });
  }
  if (projectId === undefined && unassigned !== undefined) {
    const text = unassignedText(unassigned);
    if (text !== null) {
      items.push({
        key: "unassigned",
        text,
        action: { label: "Assign", target: { to: "/connections/unassigned" } },
      });
    }
  }
  return items;
}

const UNASSIGNED_KINDS = [
  { key: "campaigns", one: "campaign", many: "campaigns" },
  { key: "store_apps", one: "store app", many: "store apps" },
  { key: "ad_units", one: "ad unit", many: "ad units" },
] as const;

/**
 * "Needs your attention" names what has no project (P13.27, R-04): "2 campaigns aren't in a project yet",
 * "1 campaign and 1 store app aren't in a project yet"; "At least …" when the list was cut short. `null`
 * when everything has a project. Projects and Connections both say it in these words (P13.32).
 */
export function unassignedText(
  unassigned: Pick<UnassignedList, "campaigns" | "store_apps" | "ad_units" | "truncated">,
): string | null {
  const parts = UNASSIGNED_KINDS.map(({ key, one, many }) => {
    const n = unassigned[key].length;
    return { n, text: `${String(n)} ${n === 1 ? one : many}` };
  }).filter((p) => p.n > 0);
  if (parts.length === 0) return null;
  const total = parts.reduce((sum, p) => sum + p.n, 0);
  const texts = parts.map((p) => p.text);
  const last = texts.pop() ?? "";
  const listed = texts.length === 0 ? last : `${texts.join(", ")} and ${last}`;
  const subject = unassigned.truncated ? `At least ${listed}` : listed;
  return `${subject} ${total === 1 ? "isn't" : "aren't"} in a project yet`;
}

/**
 * The aliases worth showing under a project's name (P13.27, R-04): one that equals the name apart from
 * case and surrounding spaces ("example habits" for "Example Habits") is hidden, as are repeats.
 */
export function shownAliases(name: string, aliases: readonly string[]): string[] {
  const seen = new Set([name.trim().toLowerCase()]);
  return aliases.filter((alias) => {
    const key = alias.trim().toLowerCase();
    if (key === "" || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** Two letters for an app: the initials of its first two words, else its first two characters. */
export function appInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const letters =
    words.length >= 2
      ? `${words[0]?.[0] ?? ""}${words[1]?.[0] ?? ""}`
      : (words[0] ?? "").slice(0, 2);
  return letters.toUpperCase() || "?";
}

/** The path of an app's stored icon (P13.09); MIA serves it, the browser never contacts a store (U-05). */
export function appIconPath(projectId: string, appId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/apps/${encodeURIComponent(appId)}/icon`;
}

export function platformLabel(platform: string): string {
  return platform === "ios" ? "iOS" : "Android";
}

// --- P24.05: the project dossier (mockup 03, ux-audit X-04) ----------------------------------------------

/** One tile of the Overview's "Project at a glance" row: operational counts only (U-01). */
export interface OverviewTile {
  key: "sources" | "code" | "memory" | "approvals";
  title: string;
  /** The tile's count line, e.g. "3 connected"; `null` while its data loads. */
  value: string | null;
  /** The second line: states, held edits or what waits. */
  detail: string | null;
  target: FixTarget;
}

export interface TilesInput {
  projectId: string;
  connections: readonly ConnectionSummary[] | undefined;
  /** The project's repositories (`undefined` while loading or unavailable). */
  repos: readonly unknown[] | undefined;
  /** The memory's usage (`undefined` while loading or unavailable). */
  memory: { notes: number; to_review: number } | undefined;
  pending: number;
  now?: Date;
}

function count(n: number, one: string, many: string): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/** The four tiles: sources by state, repositories, memory notes and held edits, approvals waiting. */
export function overviewTiles({
  projectId,
  connections,
  repos,
  memory,
  pending,
  now = new Date(),
}: TilesInput): OverviewTile[] {
  const own = connections === undefined ? undefined : projectConnections(projectId, connections);
  const states =
    own === undefined
      ? null
      : summarizeFreshness(own.map((c) => connectionHealth(c, now).kind))
          .segments.map(
            (seg) => `${String(seg.count)} ${FRESHNESS_WORDS[seg.bucket].toLowerCase()}`,
          )
          .join(" · ");
  return [
    {
      key: "sources",
      title: "Sources",
      value:
        own === undefined
          ? null
          : own.length === 0
            ? "None connected"
            : `${String(own.length)} connected`,
      detail: states === "" ? null : states,
      target: { to: "/projects/$projectId/sources", projectId },
    },
    {
      key: "code",
      title: "Code",
      value:
        repos === undefined
          ? null
          : repos.length === 0
            ? "No repository"
            : count(repos.length, "repository", "repositories"),
      detail: null,
      target: { to: "/projects/$projectId/repos", projectId },
    },
    {
      key: "memory",
      title: "Memory",
      value: memory === undefined ? null : count(memory.notes, "note", "notes"),
      detail:
        memory === undefined
          ? null
          : memory.to_review === 0
            ? "Nothing held"
            : `${String(memory.to_review)} held for you`,
      target: { to: "/projects/$projectId/memory", projectId },
    },
    {
      key: "approvals",
      title: "Approvals",
      value: pending === 0 ? "None waiting" : `${String(pending)} waiting for you`,
      detail: null,
      target: { to: "/actions" },
    },
  ];
}

export interface ReadyItem {
  id: "app" | "source" | "code" | "memory";
  label: string;
  done: boolean;
  action: { label: string; target: FixTarget };
}

/**
 * "Ready for your agent" (P24.05): what an agent needs from this project, each open step with one fix.
 * `null` while a part's data has not loaded, so the list never says "missing" before it knows.
 */
export function readyChecklist({
  projectId,
  apps,
  connections,
  repos,
  memory,
}: {
  projectId: string;
  apps: number;
  connections: readonly ConnectionSummary[] | undefined;
  repos: readonly unknown[] | undefined;
  memory: { notes: number } | undefined;
}): ReadyItem[] | null {
  if (connections === undefined || repos === undefined || memory === undefined) return null;
  return [
    {
      id: "app",
      label: "Apps added",
      done: apps > 0,
      action: { label: "Add app", target: { to: "/projects/$projectId/apps", projectId } },
    },
    {
      id: "source",
      label: "A source connected",
      done: projectConnections(projectId, connections).length > 0,
      action: {
        label: "Connect a source",
        target: { to: "/projects/$projectId/sources", projectId },
      },
    },
    {
      id: "code",
      label: "A repository added",
      done: repos.length > 0,
      action: {
        label: "Add repository",
        target: { to: "/projects/$projectId/repos", projectId },
      },
    },
    {
      id: "memory",
      label: "Memory started",
      done: memory.notes > 0,
      action: { label: "Open memory", target: { to: "/projects/$projectId/memory", projectId } },
    },
  ];
}

/** Copy-only questions for the owner's agent (P5): about this project's state, never a number of ours. */
export function askQuestions(name: string): string[] {
  return [
    `What changed in ${name} since last week? Use MIA.`,
    `Is ${name}'s data fresh, and what does its memory say? Use MIA.`,
  ];
}
