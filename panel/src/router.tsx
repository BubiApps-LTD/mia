// SPDX-License-Identifier: AGPL-3.0-only

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";

import { type InboxSearch, parseInboxSearch } from "@/actions/inbox";
import { type DataSearch, parseDataSearch } from "@/data/search";
import { type Permission, requestedPermissions } from "@/mcp/requested";
import { repoCitation } from "@/projects/repo-source";
import { HomePage, ProjectsPage } from "@/routes/home";
import { LoginPage } from "@/routes/login";
import { NotFoundPage } from "@/routes/not-found";
import { RootLayout } from "@/routes/root";
import { parseStep } from "@/setup/steps";
import { OuterFrame, ShellGate } from "@/shell/app-shell";
import { lazyPage, preloading } from "@/shell/lazy-page";
import { PageError, PagePending } from "@/shell/page-states";

// P24.17 (ADR-0063): the shell, sign-in, Home and the Projects list are in the entry chunk; every other page loads on demand,
// one chunk per area. While a chunk loads the page area shows the loading state; a chunk that fails to load
// shows the error state with Reload.
const LAZY = { pendingComponent: PagePending, errorComponent: PageError } as const;

const actions = () => import("@/actions/pages");
const ActionsPage = lazyPage(actions, "ActionsPage");
const ProposalPage = lazyPage(actions, "ProposalPage");
const GuardrailsPage = lazyPage(actions, "GuardrailsPage");

const ActivityPage = lazyPage(() => import("@/activity/activity-page"), "ActivityPage");

const connections = () => import("@/connections/pages");
const ConnectionsList = lazyPage(connections, "ConnectionsList");
const ConnectionPage = lazyPage(connections, "ConnectionPage");
const UnassignedPage = lazyPage(connections, "UnassignedPage");
const OAuthCallbackPage = lazyPage(connections, "OAuthCallbackPage");

const DataPage = lazyPage(() => import("@/data/data-page"), "DataPage");

const project = () => import("@/projects/project-page");
const ProjectLayout = lazyPage(project, "ProjectLayout");
const ProjectOverviewTab = lazyPage(project, "ProjectOverviewTab");
const ProjectSourcesTab = lazyPage(project, "ProjectSourcesTab");
const ProjectAppsTab = lazyPage(project, "ProjectAppsTab");
const ProjectReposTab = lazyPage(project, "ProjectReposTab");
const ProjectSkanTab = lazyPage(project, "ProjectSkanTab");
const ProjectMemoryTab = lazyPage(project, "ProjectMemoryTab");
const ProjectSettingsTab = lazyPage(project, "ProjectSettingsTab");

const settings = () => import("@/settings/pages");
const SettingsLayout = lazyPage(settings, "SettingsLayout");
const SettingsGeneralPage = lazyPage(settings, "SettingsGeneralPage");
const SettingsSystemPage = lazyPage(settings, "SettingsSystemPage");
const SettingsSecurityPage = lazyPage(settings, "SettingsSecurityPage");
const SettingsBackupsPage = lazyPage(settings, "SettingsBackupsPage");
const SettingsReposPage = lazyPage(settings, "SettingsReposPage");
const SettingsLogsPage = lazyPage(settings, "SettingsLogsPage");
const SettingsAboutPage = lazyPage(settings, "SettingsAboutPage");

const SetupPage = lazyPage(() => import("@/routes/setup"), "SetupPage");

const McpPage = lazyPage(() => import("@/mcp/mcp-page"), "McpPage");

const human = () => import("@/human-pages");
const ConnectPage = lazyPage(human, "ConnectPage");
const ConfirmPage = lazyPage(human, "ConfirmPage");
const RevealPage = lazyPage(human, "RevealPage");
const ReviewPage = lazyPage(human, "ReviewPage");
const AdminSetupPage = lazyPage(human, "AdminSetupPage");

// The route tree (P13.04, docs/panel/panel.md#app-shell-and-sitemap-target-p13): login and the setup
// wizard render outside the shell; every signed-in page renders inside it (the pathless "shell" route).

const rootRoute = createRootRoute({
  component: RootLayout,
  notFoundComponent: function NotFoundRoute() {
    return (
      <ShellGate signedOutFallback>
        <NotFoundPage />
      </ShellGate>
    );
  },
});

const outsideRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "outside",
  component: function OutsideLayout() {
    return (
      <OuterFrame>
        <Outlet />
      </OuterFrame>
    );
  },
});

const setupRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/setup",
  // The wizard's step lives in the URL (P13.06): a reload or browser Back stays in the wizard.
  validateSearch: (search: Record<string, unknown>): { step?: number } => {
    const step = parseStep(search.step);
    return step === undefined ? {} : { step };
  },
  component: SetupPage,
  ...LAZY,
});

const loginRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/login",
  component: LoginPage,
});

// P16.11 (ADR-0043): the single-use credential page an agent's link opens; it signs the human in first.
const connectRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/connect/$linkId",
  component: preloading(function ConnectRouteComponent() {
    const { linkId } = connectRoute.useParams();
    return <ConnectPage linkId={linkId} />;
  }, ConnectPage),
  ...LAZY,
});

// P16.22: the single-use page where the human confirms an irreversible job an agent asked for.
const confirmRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/confirm/$linkId",
  component: preloading(function ConfirmRouteComponent() {
    const { linkId } = confirmRoute.useParams();
    return <ConfirmPage linkId={linkId} />;
  }, ConfirmPage),
  ...LAZY,
});

// P17.21: the single-use page where the human creates the agent token an agent asked for (shown once).
const revealRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/reveal/$linkId",
  component: preloading(function RevealRouteComponent() {
    const { linkId } = revealRoute.useParams();
    return <RevealPage linkId={linkId} />;
  }, RevealPage),
  ...LAZY,
});

// P17.27: the single-use page where the human approves (after re-authentication) or rejects one action.
const reviewRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/review/$linkId",
  component: preloading(function ReviewRouteComponent() {
    const { linkId } = reviewRoute.useParams();
    return <ReviewPage linkId={linkId} />;
  }, ReviewPage),
  ...LAZY,
});

// P16.15: the single-use admin setup page an agent's setup_admin_link opens (password, TOTP, key backup).
const adminSetupRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/admin-setup/$linkId",
  component: preloading(function AdminSetupRouteComponent() {
    const { linkId } = adminSetupRoute.useParams();
    return <AdminSetupPage linkId={linkId} />;
  }, AdminSetupPage),
  ...LAZY,
});

const shellRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "shell",
  component: function ShellLayout() {
    return (
      <ShellGate>
        <Outlet />
      </ShellGate>
    );
  },
});

const homeRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/",
  component: HomePage,
});

// P24.01 (ADR-0060): the Projects list has its own path; `/` is Home (P24.02).
const projectsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/projects",
  component: ProjectsPage,
});

const activityRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/activity",
  component: ActivityPage,
  ...LAZY,
});

const projectRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/projects/$projectId",
  component: preloading(function ProjectLayoutRoute() {
    const { projectId } = projectRoute.useParams();
    return (
      <ProjectLayout projectId={projectId}>
        <Outlet />
      </ProjectLayout>
    );
  }, ProjectLayout),
  ...LAZY,
});

// `/projects/$projectId` itself opens the Overview tab.
const projectIndexRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/",
  beforeLoad: ({ params }) => {
    // eslint-disable-next-line @typescript-eslint/only-throw-error -- the router's redirect contract
    throw redirect({
      to: "/projects/$projectId/overview",
      params: { projectId: params.projectId },
      replace: true,
    });
  },
});

const projectOverviewRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/overview",
  component: ProjectOverviewTab,
  ...LAZY,
});

const projectSourcesRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/sources",
  component: ProjectSourcesTab,
  ...LAZY,
});

const projectAppsRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/apps",
  component: ProjectAppsTab,
  ...LAZY,
});

// P19.10: a memory note's `repo:<owner/name>:<path>` source opens the tab on that repository and file.
const projectReposRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/repos",
  validateSearch: repoCitation,
  component: preloading(function ProjectReposRoute() {
    // the root keeps the raw query, so a malformed key would reach the merged search: check it again
    const { repo, path } = repoCitation(projectReposRoute.useSearch());
    return <ProjectReposTab cited={repo === undefined ? undefined : { repo, path }} />;
  }, ProjectReposTab),
  ...LAZY,
});

const projectSkanRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/skan",
  component: ProjectSkanTab,
  ...LAZY,
});

interface MemoryRouteSearch {
  note?: string;
  edit?: boolean;
  kind?: string;
  history?: boolean;
  /** P24.19: the revision the history drawer opens on (a History row's "View diff"). */
  revision?: number;
  review?: boolean;
  view?: "brief" | "runlog" | "history";
}

// P19.01: the open note lives in the URL (`?note=<slug>`), so a [[wikilink]], Back and a reload keep it.
const projectMemoryRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/memory",
  // P19.02: `edit=true` opens the editor (of `note`, or a new note of `kind`), so a reload keeps it.
  // P19.03: `history=true` opens the note's history drawer. P19.04: `review=true` opens the review queue.
  // P24.05: `view=brief|runlog|history` opens that view of the tab; Notes is the default (no `view`).
  validateSearch: (search: Record<string, unknown>): MemoryRouteSearch => {
    const out: MemoryRouteSearch = {};
    const { note, edit, kind, history, revision, review, view } = search;
    if (typeof note === "string" && note !== "" && note.length <= 64) out.note = note;
    if (edit === true || edit === "true") out.edit = true;
    if (typeof kind === "string" && /^[a-z-]{1,20}$/.test(kind)) out.kind = kind;
    if (out.note !== undefined && (history === true || history === "true")) out.history = true;
    // P24.19: only with the drawer open, and only a positive whole number
    const rev =
      typeof revision === "string" && /^[1-9]\d{0,8}$/.test(revision) ? Number(revision) : revision;
    if (out.history === true && typeof rev === "number" && Number.isSafeInteger(rev) && rev > 0)
      out.revision = rev;
    if (out.note === undefined && (review === true || review === "true")) out.review = true;
    if (view === "brief" || view === "runlog" || view === "history") out.view = view;
    return out;
  },
  component: preloading(function ProjectMemoryRoute() {
    const { note, edit, kind, history, revision, review, view } = projectMemoryRoute.useSearch();
    return (
      <ProjectMemoryTab
        note={note}
        edit={edit === true}
        kind={kind}
        history={history === true}
        revision={revision}
        review={review === true}
        view={view}
      />
    );
  }, ProjectMemoryTab),
  ...LAZY,
});

const projectSettingsRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/settings",
  component: ProjectSettingsTab,
  ...LAZY,
});

const connectionsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections",
  component: ConnectionsList,
  ...LAZY,
});

// "Needs project assignment" (the former /unassigned); a static segment wins over $connectionId.
const unassignedRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections/unassigned",
  component: UnassignedPage,
  ...LAZY,
});

const connectionRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections/$connectionId",
  component: preloading(function ConnectionRouteComponent() {
    const { connectionId } = connectionRoute.useParams();
    return <ConnectionPage connectionId={connectionId} />;
  }, ConnectionPage),
  ...LAZY,
});

// Old links and bookmarks keep working.
const legacyUnassignedRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/unassigned",
  beforeLoad: () => {
    // eslint-disable-next-line @typescript-eslint/only-throw-error -- the router's redirect contract
    throw redirect({ to: "/connections/unassigned", replace: true });
  },
});

const dataRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/data",
  // P19.03: a memory note's `sql:` source opens the SQL console with it (`?sql=`), on the note's project
  // (`?project=`, P19 review r1) so the query reads the data the source cited. P20.05: the explorer's
  // tab, selected table, layer chip and tree search live in the URL too; an unknown value is dropped.
  validateSearch: (search: Record<string, unknown>): DataSearch => parseDataSearch(search),
  component: preloading(function DataRouteComponent() {
    return <DataPage search={dataRoute.useSearch()} />;
  }, DataPage),
  ...LAZY,
});

// Settings sub-pages (P13.12): `/settings` itself opens General.
const settingsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/settings",
  component: preloading(function SettingsLayoutRoute() {
    return (
      <SettingsLayout>
        <Outlet />
      </SettingsLayout>
    );
  }, SettingsLayout),
  ...LAZY,
});

const settingsIndexRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/",
  beforeLoad: () => {
    // eslint-disable-next-line @typescript-eslint/only-throw-error -- the router's redirect contract
    throw redirect({ to: "/settings/general", replace: true });
  },
});

const settingsGeneralRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/general",
  component: SettingsGeneralPage,
  ...LAZY,
});

// P24.09: System & security (backups, key, two-factor sign-in, a sessions summary, the write switch, the report).
const settingsSystemRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/system",
  component: SettingsSystemPage,
  ...LAZY,
});

const settingsSecurityRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/security",
  component: SettingsSecurityPage,
  ...LAZY,
});

const settingsBackupsRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/backups",
  component: SettingsBackupsPage,
  ...LAZY,
});

const settingsReposRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/repos",
  component: SettingsReposPage,
  ...LAZY,
});

// P24.31: the connection page's "Server logs (errors)" link opens the logs at a level (`?level=ERROR`);
// an unknown level is dropped, so the page opens at its default
const LOG_LEVEL_PARAMS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] as const;
type LogLevelParam = (typeof LOG_LEVEL_PARAMS)[number];

function logLevelSearch(search: Record<string, unknown>): { level?: LogLevelParam } {
  const level = LOG_LEVEL_PARAMS.find((name) => name === search["level"]);
  return level === undefined ? {} : { level };
}

const settingsLogsRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/logs",
  validateSearch: logLevelSearch,
  component: preloading(function SettingsLogsRoute() {
    // the root keeps the raw query, so an unknown level would reach the merged search: check it again
    return <SettingsLogsPage level={logLevelSearch(settingsLogsRoute.useSearch()).level} />;
  }, SettingsLogsPage),
  ...LAZY,
});

const settingsAboutRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/about",
  component: SettingsAboutPage,
  ...LAZY,
});

/**
 * `/agents` search: the tab (`section`) and, P24.79, the permissions an agent asked for (`permissions`, a
 * comma list; unknown ids and `admin` dropped), which preselect the token form for the human to confirm.
 */
export function agentsSearch(search: Record<string, unknown>): {
  section?: "connect" | "tokens";
  permissions?: Permission[];
} {
  const section = search["section"];
  const permissions = requestedPermissions(search["permissions"]);
  return {
    ...(section === "connect" || section === "tokens" ? { section } : {}),
    ...(permissions.length > 0 ? { permissions } : {}),
  };
}

// Labelled "Agents": /mcp itself is the MCP endpoint and never reaches the SPA (ADR-0027).
const agentsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/agents",
  // P24.60: Home's expiring-token row and the palette open the Access tokens tab (`?section=tokens`)
  validateSearch: agentsSearch,
  component: preloading(function AgentsRoute() {
    const search = agentsSearch(agentsRoute.useSearch());
    return <McpPage initialSection={search.section} requested={search.permissions} />;
  }, McpPage),
  ...LAZY,
});

// Labelled "Approvals"; the path stays /actions. P24.04 (X-29): the tab (`view`), the kind filter (`kind`)
// and the selected item (`item`) live in the URL, so a reload, Back and a shared link keep them.
const actionsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions",
  validateSearch: (search: Record<string, unknown>): InboxSearch => parseInboxSearch(search),
  component: preloading(function ActionsRouteComponent() {
    const search = actionsRoute.useSearch();
    return <ActionsPage search={search} />;
  }, ActionsPage),
  ...LAZY,
});

// The write master switch and the guardrails (P13.12); a static segment wins over $proposalId.
const guardrailsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions/guardrails",
  component: GuardrailsPage,
  ...LAZY,
});

// The review page an agent's proposal links to (actions_propose answers with this panel URL): unchanged.
const proposalRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions/$proposalId",
  component: preloading(function ProposalRouteComponent() {
    const { proposalId } = proposalRoute.useParams();
    return <ProposalPage proposalId={proposalId} />;
  }, ProposalPage),
  ...LAZY,
});

const oauthCallbackRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/oauth/callback",
  component: OAuthCallbackPage,
  ...LAZY,
});

const routeTree = rootRoute.addChildren([
  outsideRoute.addChildren([
    setupRoute,
    loginRoute,
    connectRoute,
    confirmRoute,
    revealRoute,
    reviewRoute,
    adminSetupRoute,
  ]),
  shellRoute.addChildren([
    homeRoute,
    projectsRoute,
    activityRoute,
    projectRoute.addChildren([
      projectIndexRoute,
      projectOverviewRoute,
      projectSourcesRoute,
      projectAppsRoute,
      projectReposRoute,
      projectSkanRoute,
      projectMemoryRoute,
      projectSettingsRoute,
    ]),
    connectionsRoute,
    unassignedRoute,
    connectionRoute,
    dataRoute,
    settingsRoute.addChildren([
      settingsIndexRoute,
      settingsGeneralRoute,
      settingsSystemRoute,
      settingsSecurityRoute,
      settingsBackupsRoute,
      settingsReposRoute,
      settingsLogsRoute,
      settingsAboutRoute,
    ]),
    agentsRoute,
    actionsRoute,
    guardrailsRoute,
    proposalRoute,
    oauthCallbackRoute,
  ]),
  legacyUnassignedRoute,
]);

interface CreateAppRouterOptions {
  /** Start at this path with in-memory history (tests); browser history otherwise. */
  initialPath?: string;
}

export function createAppRouter({ initialPath }: CreateAppRouterOptions = {}) {
  return createRouter({
    routeTree,
    ...(initialPath === undefined
      ? {}
      : { history: createMemoryHistory({ initialEntries: [initialPath] }) }),
  });
}

export type AppRouter = ReturnType<typeof createAppRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}
