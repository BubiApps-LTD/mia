// SPDX-License-Identifier: AGPL-3.0-only

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";

import { HomePage } from "@/routes/home";
import { NotFoundPage } from "@/routes/not-found";
import { RootLayout } from "@/routes/root";

const rootRoute = createRootRoute({
  component: RootLayout,
  notFoundComponent: NotFoundPage,
});

const homeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  component: HomePage,
});

const routeTree = rootRoute.addChildren([homeRoute]);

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
