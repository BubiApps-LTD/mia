// SPDX-License-Identifier: AGPL-3.0-only

import type {
  ActionsList,
  ConnectionSummary,
  McpTab,
  ProjectInfo,
  SetupState,
  UnassignedList,
} from "@/api/client";
import { connectionHealth } from "@/connections/state";
import { connectionsState, EXPIRY_WARNING_DAYS, type TileState } from "@/sources/shared";

// The Projects page and a project's Overview tab (P13.08) show setup and sync state only: what is
// connected, what is broken and what to do next. No business number is computed here (U-01); the
// counts are workflow state (connections, apps, approvals waiting), as the sidebar badges are.

/** A project's connected sources: a saved credential the project owns or has at least one part bound from. */
export function projectConnections(
  projectId: string,
  connections: readonly ConnectionSummary[],
): ConnectionSummary[] {
  return connections.filter(
    (c) =>
      c.credential_set &&
      (c.owner_project_id === projectId || c.projects.some((p) => p.project_id === projectId)),
  );
}

/**
 * A source's state on a project card or Overview: the tile's credential tones, plus `pending` for an
 * accepted key whose data has not arrived yet (P13.18: key verified, first sync queued or running).
 */
export interface SourceState {
  tone: TileState["tone"] | "pending";
  text: string;
}

/** One source of a project: its provider, the connections behind it and their combined state. */
export interface ProjectSource {
  source: string;
  name: string;
  state: SourceState;
}

// the furthest data state among a source's connections comes first
const DATA_RANK: Readonly<Record<string, number>> = {
  "Data available": 0,
  "First sync running": 1,
  "First sync queued": 2,
  "Key verified": 3,
};

/**
 * A source's combined state: a rejected or expiring key first (the tile's rule), else the furthest data
 * state of its connections ("Data available", "First sync running", "Key verified"…); never a bare
 * "Connected" before data arrived (P13.18, V-01).
 */
export function sourceState(
  list: readonly ConnectionSummary[],
  now: Date = new Date(),
): SourceState {
  const tile = connectionsState(list, now);
  if (tile !== null && tile.tone !== "success") return tile;
  const [best] = list
    .map((c) => connectionHealth(c, now))
    .sort((a, b) => (DATA_RANK[a.text] ?? 9) - (DATA_RANK[b.text] ?? 9));
  if (best === undefined) return { tone: "pending", text: "Key verified" };
  return { tone: best.kind === "data" ? "success" : "pending", text: best.text };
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
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export type StatusKind =
  "attention" | "expiring" | "connected" | "syncing" | "no_source" | "not_set_up";

/** A project's status line: an icon kind plus words, never colour alone. */
export interface ProjectStatus {
  kind: StatusKind;
  text: string;
}

export function projectStatus(
  project: ProjectInfo,
  sources: readonly ProjectSource[],
): ProjectStatus {
  const broken = sources.filter((s) => s.state.tone === "destructive").length;
  if (broken > 0) {
    return {
      kind: "attention",
      text: broken === 1 ? "1 source needs attention" : `${String(broken)} sources need attention`,
    };
  }
  const expiring = sources.find((s) => s.state.tone === "warning");
  if (expiring !== undefined) {
    return { kind: "expiring", text: `${expiring.name}: ${expiring.state.text.toLowerCase()}` };
  }
  const pending = sources.filter((s) => s.state.tone === "pending");
  if (pending.length > 0) {
    const withData = sources.length - pending.length;
    if (withData > 0) {
      return {
        kind: "syncing",
        text: `${String(withData)} of ${String(sources.length)} sources have data; the rest wait for their first sync`,
      };
    }
    const started = pending.some((s) => s.state.text.startsWith("First sync"));
    return {
      kind: "syncing",
      text: started ? "First sync in progress" : "Waiting for the first sync",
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
  | { to: "/"; hash: "new-project" }
  | { to: "/connections/$connectionId"; connectionId: string }
  | { to: "/projects/$projectId/apps" | "/projects/$projectId/sources"; projectId: string };

export interface ChecklistItem {
  id: "key" | "project" | "app" | "source" | "agent";
  label: string;
  done: boolean;
  action: { label: string; target: FixTarget };
}

export interface ChecklistInput {
  setup: SetupState;
  projects: readonly ProjectInfo[];
  connections: readonly ConnectionSummary[];
  mcp: McpTab;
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
}: ChecklistInput): ChecklistItem[] {
  const key = setup.master_key;
  const keySaved = !key.generated || key.downloaded_at !== null;
  const first = projects[0];
  const withoutApp = projects.find((p) => p.apps.length === 0) ?? first;
  const hasApp = projects.some((p) => p.apps.length > 0);
  const hasSource = projects.some((p) => projectConnections(p.project_id, connections).length > 0);
  const withoutSource =
    projects.find((p) => projectConnections(p.project_id, connections).length === 0) ?? first;
  const newProject: FixTarget = { to: "/", hash: "new-project" };
  return [
    {
      id: "key",
      label: "Back up encryption key",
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
    const count =
      unassigned.campaigns.length + unassigned.store_apps.length + unassigned.ad_units.length;
    if (count > 0) {
      const n = `${String(count)}${unassigned.truncated ? "+" : ""}`;
      items.push({
        key: "unassigned",
        text: count === 1 ? "1 item has no project yet" : `${n} items have no project yet`,
        action: { label: "Assign", target: { to: "/connections/unassigned" } },
      });
    }
  }
  return items;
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
