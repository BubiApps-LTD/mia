// SPDX-License-Identifier: AGPL-3.0-only

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";

import {
  ActionsRoute,
  ConnectionRoute,
  ConnectionsRoute,
  DataRoute,
  McpRoute,
  OAuthCallbackRoute,
  ProposalRoute,
  SettingsRoute,
  UnassignedRoute,
} from "@/routes/connections";
import { HomePage } from "@/routes/home";
import { LoginPage } from "@/routes/login";
import { NotFoundPage } from "@/routes/not-found";
import { ProjectRoute } from "@/routes/project";
import { RootLayout } from "@/routes/root";
import { SetupPage } from "@/routes/setup";

const rootRoute = createRootRoute({
  component: RootLayout,
  notFoundComponent: NotFoundPage,
});

const homeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  component: HomePage,
});

const setupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/setup",
  component: SetupPage,
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  component: LoginPage,
});

const projectRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/projects/$projectId",
  component: function ProjectRouteComponent() {
    const { projectId } = projectRoute.useParams();
    return <ProjectRoute projectId={projectId} />;
  },
});

const connectionsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/connections",
  component: ConnectionsRoute,
});

const connectionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/connections/$connectionId",
  component: function ConnectionRouteComponent() {
    const { connectionId } = connectionRoute.useParams();
    return <ConnectionRoute connectionId={connectionId} />;
  },
});

const unassignedRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/unassigned",
  component: UnassignedRoute,
});

const dataRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/data",
  component: DataRoute,
});

const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/settings",
  component: SettingsRoute,
});

// The MCP tab lives at /agents: /mcp itself is the MCP endpoint and never reaches the SPA (ADR-0027).
const mcpRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/agents",
  component: McpRoute,
});

const actionsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/actions",
  component: ActionsRoute,
});

// The review page an agent's proposal links to (actions_propose answers with this panel URL).
const proposalRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/actions/$proposalId",
  component: function ProposalRouteComponent() {
    const { proposalId } = proposalRoute.useParams();
    return <ProposalRoute proposalId={proposalId} />;
  },
});

const oauthCallbackRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/oauth/callback",
  component: OAuthCallbackRoute,
});

const routeTree = rootRoute.addChildren([
  homeRoute,
  setupRoute,
  loginRoute,
  projectRoute,
  connectionsRoute,
  connectionRoute,
  unassignedRoute,
  dataRoute,
  settingsRoute,
  mcpRoute,
  actionsRoute,
  proposalRoute,
  oauthCallbackRoute,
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
