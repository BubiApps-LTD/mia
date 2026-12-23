// SPDX-License-Identifier: AGPL-3.0-only

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";

import { ActivityPage } from "@/activity/activity-page";
import { ActionsPage } from "@/actions/actions-page";
import { type InboxSearch, parseInboxSearch } from "@/actions/inbox";
import { ProposalPage } from "@/actions/proposal-page";
import { GuardrailsPage } from "@/actions/write-settings";
import { AdminSetupPage } from "@/admin-setup/admin-setup-page";
import { ConfirmPage } from "@/confirm/confirm-page";
import { ConnectPage } from "@/connect/connect-page";
import { ConnectionPage } from "@/connections/connection-page";
import { ConnectionsList } from "@/connections/connections-list";
import { DataPage } from "@/data/data-page";
import { type DataSearch, parseDataSearch } from "@/data/search";
import { McpPage } from "@/mcp/mcp-page";
import { OAuthCallbackPage } from "@/oauth/oauth-callback";
import {
  ProjectAppsTab,
  ProjectLayout,
  ProjectMemoryTab,
  ProjectOverviewTab,
  ProjectReposTab,
  ProjectSettingsTab,
  ProjectSkanTab,
  ProjectSourcesTab,
} from "@/projects/project-page";
import { RevealPage } from "@/reveal/reveal-page";
import { ReviewPage } from "@/review/review-page";
import { HomePage } from "@/routes/home";
import { LoginPage } from "@/routes/login";
import { NotFoundPage } from "@/routes/not-found";
import { RootLayout } from "@/routes/root";
import { repoCitation } from "@/projects/repo-source";
import { SetupPage } from "@/routes/setup";
import {
  SettingsAboutPage,
  SettingsBackupsPage,
  SettingsGeneralPage,
  SettingsLayout,
  SettingsLogsPage,
  SettingsReposPage,
  SettingsSecurityPage,
} from "@/settings/settings-page";
import { SettingsSystemPage } from "@/settings/system-page";
import { parseStep } from "@/setup/steps";
import { OuterFrame, ShellGate } from "@/shell/app-shell";
import { UnassignedPage } from "@/unassigned/unassigned-page";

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
  component: function ConnectRouteComponent() {
    const { linkId } = connectRoute.useParams();
    return <ConnectPage linkId={linkId} />;
  },
});

// P16.22: the single-use page where the human confirms an irreversible job an agent asked for.
const confirmRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/confirm/$linkId",
  component: function ConfirmRouteComponent() {
    const { linkId } = confirmRoute.useParams();
    return <ConfirmPage linkId={linkId} />;
  },
});

// P17.21: the single-use page where the human creates the agent token an agent asked for (shown once).
const revealRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/reveal/$linkId",
  component: function RevealRouteComponent() {
    const { linkId } = revealRoute.useParams();
    return <RevealPage linkId={linkId} />;
  },
});

// P17.27: the single-use page where the human approves (after re-authentication) or rejects one action.
const reviewRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/review/$linkId",
  component: function ReviewRouteComponent() {
    const { linkId } = reviewRoute.useParams();
    return <ReviewPage linkId={linkId} />;
  },
});

// P16.15: the single-use admin setup page an agent's setup_admin_link opens (password, TOTP, key backup).
const adminSetupRoute = createRoute({
  getParentRoute: () => outsideRoute,
  path: "/admin-setup/$linkId",
  component: function AdminSetupRouteComponent() {
    const { linkId } = adminSetupRoute.useParams();
    return <AdminSetupPage linkId={linkId} />;
  },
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

// P24.01 (ADR-0060): the Projects list has its own path; `/` keeps it until Home lands (P24.02).
const projectsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/projects",
  component: HomePage,
});

const activityRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/activity",
  component: ActivityPage,
});

const projectRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/projects/$projectId",
  component: function ProjectLayoutRoute() {
    const { projectId } = projectRoute.useParams();
    return (
      <ProjectLayout projectId={projectId}>
        <Outlet />
      </ProjectLayout>
    );
  },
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
});

const projectSourcesRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/sources",
  component: ProjectSourcesTab,
});

const projectAppsRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/apps",
  component: ProjectAppsTab,
});

// P19.10: a memory note's `repo:<owner/name>:<path>` source opens the tab on that repository and file.
const projectReposRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/repos",
  validateSearch: repoCitation,
  component: function ProjectReposRoute() {
    // the root keeps the raw query, so a malformed key would reach the merged search: check it again
    const { repo, path } = repoCitation(projectReposRoute.useSearch());
    return <ProjectReposTab cited={repo === undefined ? undefined : { repo, path }} />;
  },
});

const projectSkanRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/skan",
  component: ProjectSkanTab,
});

// P19.01: the open note lives in the URL (`?note=<slug>`), so a [[wikilink]], Back and a reload keep it.
const projectMemoryRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/memory",
  // P19.02: `edit=true` opens the editor (of `note`, or a new note of `kind`), so a reload keeps it.
  // P19.03: `history=true` opens the note's history drawer. P19.04: `review=true` opens the review queue.
  validateSearch: (
    search: Record<string, unknown>,
  ): { note?: string; edit?: boolean; kind?: string; history?: boolean; review?: boolean } => {
    const out: {
      note?: string;
      edit?: boolean;
      kind?: string;
      history?: boolean;
      review?: boolean;
    } = {};
    const { note, edit, kind, history, review } = search;
    if (typeof note === "string" && note !== "" && note.length <= 64) out.note = note;
    if (edit === true || edit === "true") out.edit = true;
    if (typeof kind === "string" && /^[a-z-]{1,20}$/.test(kind)) out.kind = kind;
    if (out.note !== undefined && (history === true || history === "true")) out.history = true;
    if (out.note === undefined && (review === true || review === "true")) out.review = true;
    return out;
  },
  component: function ProjectMemoryRoute() {
    const { note, edit, kind, history, review } = projectMemoryRoute.useSearch();
    return (
      <ProjectMemoryTab
        note={note}
        edit={edit === true}
        kind={kind}
        history={history === true}
        review={review === true}
      />
    );
  },
});

const projectSettingsRoute = createRoute({
  getParentRoute: () => projectRoute,
  path: "/settings",
  component: ProjectSettingsTab,
});

const connectionsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections",
  component: ConnectionsList,
});

// "Needs project assignment" (the former /unassigned); a static segment wins over $connectionId.
const unassignedRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections/unassigned",
  component: UnassignedPage,
});

const connectionRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/connections/$connectionId",
  component: function ConnectionRouteComponent() {
    const { connectionId } = connectionRoute.useParams();
    return <ConnectionPage connectionId={connectionId} />;
  },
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
  component: function DataRouteComponent() {
    return <DataPage search={dataRoute.useSearch()} />;
  },
});

// Settings sub-pages (P13.12): `/settings` itself opens General.
const settingsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/settings",
  component: function SettingsLayoutRoute() {
    return (
      <SettingsLayout>
        <Outlet />
      </SettingsLayout>
    );
  },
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
});

// P24.09: System & security (backups, key, two-step sign-in, sessions, the write switch, the report).
const settingsSystemRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/system",
  component: SettingsSystemPage,
});

const settingsSecurityRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/security",
  component: SettingsSecurityPage,
});

const settingsBackupsRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/backups",
  component: SettingsBackupsPage,
});

const settingsReposRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/repos",
  component: SettingsReposPage,
});

const settingsLogsRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/logs",
  component: SettingsLogsPage,
});

const settingsAboutRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/about",
  component: SettingsAboutPage,
});

// Labelled "Agents": /mcp itself is the MCP endpoint and never reaches the SPA (ADR-0027).
const agentsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/agents",
  component: McpPage,
});

// Labelled "Approvals"; the path stays /actions. P24.04 (X-29): the tab (`view`), the kind filter (`kind`)
// and the selected item (`item`) live in the URL, so a reload, Back and a shared link keep them.
const actionsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions",
  validateSearch: (search: Record<string, unknown>): InboxSearch => parseInboxSearch(search),
  component: function ActionsRouteComponent() {
    const search = actionsRoute.useSearch();
    return <ActionsPage search={search} />;
  },
});

// The write master switch and the guardrails (P13.12); a static segment wins over $proposalId.
const guardrailsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions/guardrails",
  component: GuardrailsPage,
});

// The review page an agent's proposal links to (actions_propose answers with this panel URL): unchanged.
const proposalRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/actions/$proposalId",
  component: function ProposalRouteComponent() {
    const { proposalId } = proposalRoute.useParams();
    return <ProposalPage proposalId={proposalId} />;
  },
});

const oauthCallbackRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/oauth/callback",
  component: OAuthCallbackPage,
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
