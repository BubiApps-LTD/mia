// SPDX-License-Identifier: AGPL-3.0-only

// The app shell's navigation model (P13.04, ADR-0035; sitemap of ADR-0060, P24.01,
// docs/panel/panel.md#information-architecture). "Approvals" lives at /actions and "Agents & access" at
// /agents; those paths never change (agents receive /actions/$proposalId from actions_propose, and /mcp
// is the MCP endpoint). "Needs project assignment" is not a sidebar item (it joins Home's list, P24.02).

export type NavKey =
  "home" | "approvals" | "activity" | "projects" | "data" | "connections" | "agents" | "settings";

export interface NavItem {
  key: NavKey;
  label: string;
  to:
    | "/"
    | "/actions"
    | "/activity"
    | "/projects"
    | "/data"
    | "/connections"
    | "/agents"
    | "/settings/general";
}

export interface NavGroup {
  label: "Work" | "Data" | "Setup" | "System";
  items: NavItem[];
}

export const NAV_GROUPS: readonly NavGroup[] = [
  {
    label: "Work",
    items: [
      { key: "home", label: "Home", to: "/" },
      { key: "approvals", label: "Approvals", to: "/actions" },
      { key: "activity", label: "Activity", to: "/activity" },
    ],
  },
  {
    label: "Data",
    items: [
      { key: "projects", label: "Projects", to: "/projects" },
      { key: "data", label: "Data", to: "/data" },
    ],
  },
  {
    label: "Setup",
    items: [
      { key: "connections", label: "Connections", to: "/connections" },
      { key: "agents", label: "Agents & access", to: "/agents" },
    ],
  },
  { label: "System", items: [{ key: "settings", label: "Settings", to: "/settings/general" }] },
];

/**
 * The project tabs, in order of value (P24.05, ux-audit X-05); each one is a URL
 * (`/projects/$projectId/<tab>`). Apps, Repositories and SKAN are the sections of "Apps & code".
 */
export const PROJECT_TABS = [
  { tab: "overview", label: "Overview" },
  { tab: "memory", label: "Memory" },
  { tab: "sources", label: "Sources" },
  { tab: "apps", label: "Apps & code" },
  { tab: "settings", label: "Settings" },
] as const;

/** The sections of "Apps & code" (P24.05), each its own URL so deep links keep working. */
export const APPS_SECTIONS = [
  { tab: "apps", label: "Apps" },
  { tab: "repos", label: "Repositories" },
  { tab: "skan", label: "SKAN" },
] as const;

/** The project tab a path segment belongs to: a section of Apps & code is that tab. */
export function projectTabOf(
  segment: string | undefined,
): (typeof PROJECT_TABS)[number] | undefined {
  if (APPS_SECTIONS.some((s) => s.tab === segment)) return PROJECT_TABS[3];
  return PROJECT_TABS.find((t) => t.tab === segment);
}

export type ProjectTab =
  (typeof PROJECT_TABS)[number]["tab"] | (typeof APPS_SECTIONS)[number]["tab"];

/** The Settings sub-pages (P13.12), in order; each one is a URL (`/settings/<page>`). */
export const SETTINGS_PAGES = [
  { page: "general", label: "General" },
  { page: "system", label: "System & security" },
  { page: "security", label: "Password & sign-in" },
  { page: "backups", label: "Backups" },
  { page: "repos", label: "Repositories" },
  { page: "logs", label: "Logs" },
  { page: "about", label: "About" },
] as const;

export type SettingsPageKey = (typeof SETTINGS_PAGES)[number]["page"];

/** The sidebar item a path belongs to, or null (the not-found page). */
export function activeNav(pathname: string): NavKey | null {
  const path = normalise(pathname);
  if (path === "/") return "home";
  if (path === "/projects" || path.startsWith("/projects/")) return "projects";
  if (path === "/actions" || path.startsWith("/actions/")) return "approvals";
  if (path === "/activity") return "activity";
  if (path === "/data") return "data";
  if (path === "/connections" || path.startsWith("/connections/") || path === "/oauth/callback")
    return "connections";
  if (path === "/agents") return "agents";
  if (path === "/settings" || path.startsWith("/settings/")) return "settings";
  return null;
}

export type CrumbLink =
  | { to: "/projects" | "/connections" | "/actions" | "/settings/general" }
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

  if (path === "/") return [{ label: "Home" }];
  if (path === "/projects") return [{ label: "Projects" }];
  if (path === "/activity") return [{ label: "Activity" }];
  if (first === "projects" && second !== undefined) {
    const name = names.project?.(second) ?? second;
    // the crumb names the page itself: a section of Apps & code by its own name
    const tab =
      APPS_SECTIONS.find((t) => t.tab === third) ?? PROJECT_TABS.find((t) => t.tab === third);
    if (tab === undefined)
      return [{ label: "Projects", link: { to: "/projects" } }, { label: name }];
    return [
      { label: "Projects", link: { to: "/projects" } },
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
    const label = second === "guardrails" ? "Guardrails" : "Suggested change";
    return [{ label: "Approvals", link: { to: "/actions" } }, { label }];
  }
  if (path === "/data") return [{ label: "Data" }];
  if (path === "/agents") return [{ label: "Agents & access" }];
  if (first === "settings") {
    const sub = SETTINGS_PAGES.find((p) => p.page === second);
    if (sub === undefined) return [{ label: "Settings" }];
    return [{ label: "Settings", link: { to: "/settings/general" } }, { label: sub.label }];
  }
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

/** The release version, or `undefined` for none or the unreleased "0.0.0" (V-28: show a real version or none). */
export function releaseVersion(version: string | undefined): string | undefined {
  if (version === undefined || version === "" || /^0\.0\.0(\b|$)/.test(version)) return undefined;
  return version;
}

/**
 * The single-use pages that draw the `M.I.A` plate themselves (P24.65, XF-09): the outer frame leaves out
 * its square mark there, so each page shows one nameplate. /login draws its card plate.
 */
export const PLATE_PAGES = ["/connect/", "/confirm/", "/reveal/", "/review/", "/admin-setup/"];

/** Whether the page at `pathname` draws the plate itself (the sign-in page or a single-use page). */
export function drawsPlate(pathname: string): boolean {
  return pathname === "/login" || PLATE_PAGES.some((prefix) => pathname.startsWith(prefix));
}
