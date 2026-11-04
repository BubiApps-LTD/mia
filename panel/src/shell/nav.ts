// SPDX-License-Identifier: AGPL-3.0-only

// The app shell's navigation model (P13.04, ADR-0035, docs/panel/panel.md#app-shell-and-sitemap-target-p13).
// Labels follow the target sitemap: "Approvals" lives at /actions and "Agents" at /agents; those paths
// never change (agents receive /actions/$proposalId from actions_propose, and /mcp is the MCP endpoint).

export type NavKey =
  "projects" | "approvals" | "data" | "connections" | "unassigned" | "agents" | "settings";

export interface NavItem {
  key: NavKey;
  label: string;
  to:
    | "/"
    | "/actions"
    | "/data"
    | "/connections"
    | "/connections/unassigned"
    | "/agents"
    | "/settings";
  /** Shown indented under the item before it. */
  sub?: boolean;
}

export interface NavGroup {
  label: "Work" | "Setup" | "System";
  items: NavItem[];
}

export const NAV_GROUPS: readonly NavGroup[] = [
  {
    label: "Work",
    items: [
      { key: "projects", label: "Projects", to: "/" },
      { key: "approvals", label: "Approvals", to: "/actions" },
      { key: "data", label: "Data", to: "/data" },
    ],
  },
  {
    label: "Setup",
    items: [
      { key: "connections", label: "Connections", to: "/connections" },
      {
        key: "unassigned",
        label: "Needs project assignment",
        to: "/connections/unassigned",
        sub: true,
      },
      { key: "agents", label: "Agents", to: "/agents" },
    ],
  },
  { label: "System", items: [{ key: "settings", label: "Settings", to: "/settings" }] },
];

/** The project tabs, in order; each one is a URL (`/projects/$projectId/<tab>`). */
export const PROJECT_TABS = [
  { tab: "overview", label: "Overview" },
  { tab: "sources", label: "Sources" },
  { tab: "apps", label: "Apps" },
  { tab: "repos", label: "Repos" },
  { tab: "skan", label: "SKAN" },
  { tab: "settings", label: "Settings" },
] as const;

export type ProjectTab = (typeof PROJECT_TABS)[number]["tab"];

/** The sidebar item a path belongs to, or null (the not-found page). */
export function activeNav(pathname: string): NavKey | null {
  const path = normalise(pathname);
  if (path === "/" || path.startsWith("/projects/")) return "projects";
  if (path === "/actions" || path.startsWith("/actions/")) return "approvals";
  if (path === "/data") return "data";
  if (path === "/connections/unassigned") return "unassigned";
  if (path === "/connections" || path.startsWith("/connections/") || path === "/oauth/callback")
    return "connections";
  if (path === "/agents") return "agents";
  if (path === "/settings") return "settings";
  return null;
}

export type CrumbLink =
  | { to: "/" | "/connections" | "/actions" }
  | { to: "/projects/$projectId/overview"; projectId: string };

export interface Crumb {
  label: string;
  /** A link to an ancestor; the last crumb (the current page) has none. */
  link?: CrumbLink;
}

/** Display names the breadcrumb looks up by id; missing ones fall back to the id. */
export interface CrumbNames {
  project?: (projectId: string) => string | undefined;
  connection?: (connectionId: string) => string | undefined;
}

/** The breadcrumb of a path: only true hierarchy (ux-audit N-03), the current page last. */
export function crumbsFor(pathname: string, names: CrumbNames = {}): Crumb[] {
  const path = normalise(pathname);
  const parts = path.split("/").filter((p) => p !== "");
  const [first, second, third] = parts.map(decodeURIComponent);

  if (path === "/") return [{ label: "Projects" }];
  if (first === "projects" && second !== undefined) {
    const name = names.project?.(second) ?? second;
    const tab = PROJECT_TABS.find((t) => t.tab === third);
    if (tab === undefined) return [{ label: "Projects", link: { to: "/" } }, { label: name }];
    return [
      { label: "Projects", link: { to: "/" } },
      { label: name, link: { to: "/projects/$projectId/overview", projectId: second } },
      { label: tab.label },
    ];
  }
  if (first === "connections") {
    if (second === undefined) return [{ label: "Connections" }];
    const label =
      second === "unassigned" ? "Needs project assignment" : (names.connection?.(second) ?? second);
    return [{ label: "Connections", link: { to: "/connections" } }, { label }];
  }
  if (first === "oauth")
    return [{ label: "Connections", link: { to: "/connections" } }, { label: "Provider sign-in" }];
  if (first === "actions") {
    if (second === undefined) return [{ label: "Approvals" }];
    return [{ label: "Approvals", link: { to: "/actions" } }, { label: `Proposal ${second}` }];
  }
  if (path === "/data") return [{ label: "Data" }];
  if (path === "/agents") return [{ label: "Agents" }];
  if (path === "/settings") return [{ label: "Settings" }];
  return [{ label: "Page not found" }];
}

/**
 * The document title (WCAG 2.4.2, ux-audit N-08): the current page and its parent, then MIA,
 * e.g. "Sources · Simple Kashbok · MIA".
 */
export function titleFor(crumbs: readonly Crumb[]): string {
  return [
    ...crumbs
      .map((c) => c.label)
      .reverse()
      .slice(0, 2),
    "MIA",
  ].join(" · ");
}

function normalise(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}
