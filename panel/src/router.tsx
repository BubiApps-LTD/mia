// SPDX-License-Identifier: AGPL-3.0-only

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";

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

const routeTree = rootRoute.addChildren([homeRoute, setupRoute, loginRoute, projectRoute]);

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
