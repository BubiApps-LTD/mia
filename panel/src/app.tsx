// SPDX-License-Identifier: AGPL-3.0-only

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { useState } from "react";

import { api, type ApiClient } from "@/api/client";
import { ApiContext } from "@/api/context";
import type { AppRouter } from "@/router";
import {
  createReachability,
  isNetworkError,
  type Reachability,
  ReachabilityContext,
} from "@/shell/reachability";

/** P24.35: every query and mutation tells the reachability store whether the server answered. */
function createQueryClient(reachability: Reachability): QueryClient {
  const onError = (error: unknown) => {
    if (isNetworkError(error)) reachability.markUnreachable();
  };
  const onSuccess = () => {
    reachability.markReachable();
  };
  return new QueryClient({
    queryCache: new QueryCache({ onError, onSuccess }),
    mutationCache: new MutationCache({ onError, onSuccess }),
    defaultOptions: { queries: { retry: 1, staleTime: 30_000 } },
  });
}

export function App({ router, client = api }: { router: AppRouter; client?: ApiClient }) {
  const [reachability] = useState(createReachability);
  const [queryClient] = useState(() => createQueryClient(reachability));
  return (
    <ApiContext.Provider value={client}>
      <ReachabilityContext.Provider value={reachability}>
        <QueryClientProvider client={queryClient}>
          <RouterProvider router={router} />
        </QueryClientProvider>
      </ReachabilityContext.Provider>
    </ApiContext.Provider>
  );
}
