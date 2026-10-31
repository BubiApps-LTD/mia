// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery } from "@tanstack/react-query";

import { type AuthStatus, type SetupState, setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";

export const AUTH_QUERY_KEY = ["auth-status"] as const;
export const SETUP_QUERY_KEY = ["setup"] as const;

/** Whether the admin password is set and this browser is signed in; remembers the session's CSRF token. */
export function useAuthStatus() {
  const client = useApi();
  return useQuery({
    queryKey: AUTH_QUERY_KEY,
    queryFn: async (): Promise<AuthStatus> => {
      const { data, error } = await client.GET("/api/auth/status");
      if (data === undefined) throw new Error(errorMessage(error, "The panel is not reachable."));
      setCsrfToken(data.csrf_token);
      return data;
    },
  });
}

/** The setup wizard's progress; only for a signed-in browser. */
export function useSetupState(enabled: boolean) {
  const client = useApi();
  return useQuery({
    queryKey: SETUP_QUERY_KEY,
    enabled,
    queryFn: async (): Promise<SetupState> => {
      const { data, error } = await client.GET("/api/setup");
      if (data === undefined)
        throw new Error(errorMessage(error, "The setup state is not available."));
      return data;
    },
  });
}
