// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery } from "@tanstack/react-query";

import {
  type AuthStatus,
  type ConnectionDetail,
  type ConnectionSummary,
  type ProjectDetail,
  type ProjectInfo,
  type SetupState,
  type SourceCard,
  type UnassignedList,
  setCsrfToken,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";

export const AUTH_QUERY_KEY = ["auth-status"] as const;
export const SETUP_QUERY_KEY = ["setup"] as const;
export const PROJECTS_QUERY_KEY = ["projects"] as const;
export const CONNECTIONS_QUERY_KEY = ["connections"] as const;
export const SOURCES_QUERY_KEY = ["sources"] as const;
export const UNASSIGNED_QUERY_KEY = ["unassigned"] as const;

export function connectionQueryKey(connectionId: string) {
  return ["connections", connectionId] as const;
}

export function projectQueryKey(projectId: string) {
  return ["projects", projectId] as const;
}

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

/** Every project with its apps (the Projects page). */
export function useProjects(enabled = true) {
  const client = useApi();
  return useQuery({
    queryKey: PROJECTS_QUERY_KEY,
    enabled,
    queryFn: async (): Promise<ProjectInfo[]> => {
      const { data, error } = await client.GET("/api/projects");
      if (data === undefined)
        throw new Error(errorMessage(error, "The projects are not available."));
      return data;
    },
  });
}

/** One project with its apps, source bindings and the connections it may use. */
export function useProject(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: projectQueryKey(projectId),
    retry: false, // a missing project is shown at once; the next mount or focus asks again
    queryFn: async (): Promise<ProjectDetail> => {
      const { data, error } = await client.GET("/api/projects/{project_id}", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The project is not available."));
      return data;
    },
  });
}

/** Every connection with its projects, credential state, expiry and stream count (the Connections page). */
export function useConnections() {
  const client = useApi();
  return useQuery({
    queryKey: CONNECTIONS_QUERY_KEY,
    queryFn: async (): Promise<ConnectionSummary[]> => {
      const { data, error } = await client.GET("/api/connections");
      if (data === undefined)
        throw new Error(errorMessage(error, "The connections are not available."));
      return data;
    },
  });
}

/** One connection with its bindings, credential form, streams and recent errors. */
export function useConnection(connectionId: string) {
  const client = useApi();
  return useQuery({
    queryKey: connectionQueryKey(connectionId),
    retry: false,
    queryFn: async (): Promise<ConnectionDetail> => {
      const { data, error } = await client.GET("/api/connections/{connection_id}", {
        params: { path: { connection_id: connectionId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The connection is not available."));
      return data;
    },
  });
}

/** The source cards of the shipped connectors in category order; project-level connections of `projectId`. */
export function useSourceCards(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: [...SOURCES_QUERY_KEY, projectId] as const,
    queryFn: async (): Promise<SourceCard[]> => {
      const { data, error } = await client.GET("/api/sources", {
        params: { query: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The source cards are not available."));
      return data;
    },
  });
}

/** The campaigns, store apps and ad units that belong to no project (the Unassigned page). */
export function useUnassigned() {
  const client = useApi();
  return useQuery({
    queryKey: UNASSIGNED_QUERY_KEY,
    queryFn: async (): Promise<UnassignedList> => {
      const { data, error } = await client.GET("/api/unassigned");
      if (data === undefined)
        throw new Error(errorMessage(error, "The unassigned list is not available."));
      return data;
    },
  });
}
