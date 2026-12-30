// SPDX-License-Identifier: AGPL-3.0-only

import { useInfiniteQuery, useQueries, useQuery } from "@tanstack/react-query";

import {
  type ActionsList,
  type ActivityPage,
  type AuthStatus,
  type ConnectionDetail,
  type ConnectionSummary,
  type CvSchemaInfo,
  type DoctorReport,
  type DataCatalog,
  type DataFreshness,
  type GitHubConnectionInfo,
  type ProjectDetail,
  type ProjectInfo,
  type ProjectRepoInfo,
  type ProposalReview,
  type ReadDenyInfo,
  type SetupState,
  type SourceCard,
  type TableDetail,
  type LogList,
  type McpCalls,
  type McpTab,
  type MemoryHistory,
  type MemoryNotes,
  type MemoryOverview,
  type MemoryProposals,
  type MemorySearch,
  type OAuthSection,
  type OpenRequests,
  type QueryRows,
  type SessionInfo,
  type SettingsState,
  type SystemInfo,
  type UnassignedList,
  type WriteSettings,
  setCsrfToken,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { networkRetryDelay, retryNetworkOnly } from "@/shell/reachability";

/**
 * P24.48 (GROWTH-09): the reads a page cannot show without (a project, a connection, the Data page's
 * table, preview and freshness) retry a network rejection only; an HTTP error shows at once.
 */
const NETWORK_RETRY = { retry: retryNetworkOnly, retryDelay: networkRetryDelay } as const;

export const AUTH_QUERY_KEY = ["auth-status"] as const;
export const SETUP_QUERY_KEY = ["setup"] as const;
export const PROJECTS_QUERY_KEY = ["projects"] as const;
export const CONNECTIONS_QUERY_KEY = ["connections"] as const;
export const SOURCES_QUERY_KEY = ["sources"] as const;
export const UNASSIGNED_QUERY_KEY = ["unassigned"] as const;
export const DATA_QUERY_KEY = ["data"] as const;
export const SETTINGS_QUERY_KEY = ["settings"] as const;
export const READ_DENY_QUERY_KEY = ["repo-read-deny"] as const;
export const SESSIONS_QUERY_KEY = ["auth-sessions"] as const;
export const MCP_QUERY_KEY = ["mcp"] as const;
export const OAUTH_QUERY_KEY = ["mcp-oauth"] as const;
export const GITHUB_QUERY_KEY = ["github-connections"] as const;
export const ACTIONS_QUERY_KEY = ["actions"] as const;
export const WRITE_SETTINGS_QUERY_KEY = ["actions", "settings"] as const;
export const SYSTEM_QUERY_KEY = ["system"] as const;
export const SYSTEM_DOCTOR_QUERY_KEY = ["system-doctor"] as const;

export function proposalQueryKey(proposalId: string) {
  return ["actions", "proposal", proposalId] as const;
}

export function connectionQueryKey(connectionId: string) {
  return ["connections", connectionId] as const;
}

export function projectQueryKey(projectId: string) {
  return ["projects", projectId] as const;
}

export function projectReposQueryKey(projectId: string) {
  return ["project-repos", projectId] as const;
}

export function cvSchemasQueryKey(projectId: string) {
  return ["cv-schemas", projectId] as const;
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

/** The product name and the running version (the account menu shows the version). */
export function useSystemInfo() {
  const client = useApi();
  return useQuery({
    queryKey: SYSTEM_QUERY_KEY,
    staleTime: Infinity,
    queryFn: async (): Promise<SystemInfo> => {
      const { data, error } = await client.GET("/api/system");
      if (data === undefined) throw new Error(errorMessage(error, "The version is not available."));
      return data;
    },
  });
}

/**
 * The installation report of the System & security page (P24.09): `mia doctor --json`, redacted, the same
 * body the MCP tool `system_doctor` returns.
 */
export function useSystemDoctor() {
  const client = useApi();
  return useQuery({
    queryKey: SYSTEM_DOCTOR_QUERY_KEY,
    queryFn: async (): Promise<DoctorReport> => {
      const { data, error } = await client.GET("/api/system/doctor");
      if (data === undefined)
        throw new Error(errorMessage(error, "The installation report is not available."));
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
/** `poll`: read again on an interval (the wizard's agent progress, P24.11). */
export interface Poll {
  refetchInterval?: number | false;
}

export function useProject(projectId: string, enabled = true, poll: Poll = {}) {
  const client = useApi();
  return useQuery({
    ...poll,
    queryKey: projectQueryKey(projectId),
    enabled,
    // P24.48: a one-off network abort is retried; a missing project (404) is shown at once
    ...NETWORK_RETRY,
    queryFn: async (): Promise<ProjectDetail> => {
      const { data, error } = await client.GET("/api/projects/{project_id}", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The project is not available."));
      return data;
    },
  });
}

/** The GitHub connections (fine-grained access tokens) with their expiry; never a token (P8.01). */
export function useGitHubConnections() {
  const client = useApi();
  return useQuery({
    queryKey: GITHUB_QUERY_KEY,
    queryFn: async (): Promise<GitHubConnectionInfo[]> => {
      const { data, error } = await client.GET("/api/github/connections");
      if (data === undefined)
        throw new Error(errorMessage(error, "The GitHub connections are not available."));
      return data;
    },
  });
}

/** The project's repositories with their role and monorepo paths (P8.01). */
export function useProjectRepos(projectId: string, enabled = true, poll: Poll = {}) {
  const client = useApi();
  return useQuery({
    ...poll,
    queryKey: projectReposQueryKey(projectId),
    enabled,
    queryFn: async (): Promise<ProjectRepoInfo[]> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/repos", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The project's repositories are not available."));
      return data;
    },
  });
}

export function memoryQueryKey(projectId: string) {
  return ["projects", projectId, "memory"] as const;
}

/** The project's memory (P19.01): the brief, the index of active notes, the archived notes and usage. */
export function useProjectMemory(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: memoryQueryKey(projectId),
    queryFn: async (): Promise<MemoryOverview> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/memory", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The project's memory is not available."));
      return data;
    },
  });
}

/** One memory note with its provenance; `enabled` is false while no note is selected. */
export function useMemoryNote(projectId: string, slug: string | undefined) {
  const client = useApi();
  return useQuery({
    queryKey: [...memoryQueryKey(projectId), "note", slug ?? ""] as const,
    enabled: slug !== undefined,
    queryFn: async (): Promise<MemoryNotes> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/memory/notes/{slug}", {
        params: { path: { project_id: projectId, slug: slug ?? "" } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The note is not available."));
      return data;
    },
  });
}

/** Every kept revision of a note, newest first, each with its diff (P19.03); `enabled` while open. */
export function useMemoryHistory(projectId: string, slug: string, enabled: boolean) {
  const client = useApi();
  return useQuery({
    queryKey: [...memoryQueryKey(projectId), "history", slug] as const,
    enabled,
    queryFn: async (): Promise<MemoryHistory> => {
      const { data, error } = await client.GET(
        "/api/projects/{project_id}/memory/notes/{slug}/revisions",
        { params: { path: { project_id: projectId, slug } } },
      );
      if (data === undefined) throw new Error(errorMessage(error, "The history is not available."));
      return data;
    },
  });
}

/** The agent writes held for the owner's review (P19.04), oldest first, each with its diff. Read again a
 * second after every UTC midnight: the dates "Edit and approve" shows are the server's today (P19.29).
 * After a failed read it asks again every 30 seconds, not a night later (P19.31). */
export function useMemoryProposals(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: [...memoryQueryKey(projectId), "proposals"] as const,
    refetchInterval: (query) =>
      query.state.status === "error" ? 30_000 : 864e5 + 1000 - (Date.now() % 864e5),
    queryFn: async (): Promise<MemoryProposals> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/memory/proposals", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The held agent writes are not available."));
      return data;
    },
  });
}

/** Full-text search over the project's notes, archived included; `enabled` needs a word in `query`. */
/** One project's held agent writes for the Approvals inbox (P24.04). */
export interface HeldWrites {
  projectId: string;
  projectName: string;
  proposals: MemoryProposals["proposals"];
}

/**
 * The held agent writes of every project (P24.04): one `listMemoryProposals` read per project, cached under
 * the same key as the Memory tab's review queue, so a decision in either place refreshes both. `failed`
 * names the projects whose list could not be read; `unknown` (P24.34) says the project list itself did
 * not load, and then `failed` holds "the project list".
 */
export function useHeldWrites() {
  const client = useApi();
  const projects = useProjects();
  const list = projects.data ?? [];
  const reads = useQueries({
    queries: list.map((project) => ({
      queryKey: [...memoryQueryKey(project.project_id), "proposals"] as const,
      queryFn: async (): Promise<MemoryProposals> => {
        const { data, error } = await client.GET("/api/projects/{project_id}/memory/proposals", {
          params: { path: { project_id: project.project_id } },
        });
        if (data === undefined)
          throw new Error(errorMessage(error, "The held agent writes are not available."));
        return data;
      },
    })),
  });
  const held: HeldWrites[] = [];
  const failed: string[] = [];
  const failedAt: number[] = [];
  list.forEach((project, n) => {
    const read = reads[n];
    if (read?.data !== undefined) {
      held.push({
        projectId: project.project_id,
        projectName: project.name,
        proposals: read.data.proposals,
      });
    } else if (read?.isError === true) {
      failed.push(project.name);
      failedAt.push(read.errorUpdatedAt);
    }
  });
  // P24.34: without the project list no held read ran, so the held edits are unknown, not none
  const unknown = projects.isError && projects.data === undefined;
  if (unknown) {
    failed.push("the project list");
    failedAt.push(projects.errorUpdatedAt);
  }
  const loading = projects.isPending || reads.some((r) => r.isPending);
  return { held, failed, failedAt, loading, unknown };
}

export function useMemorySearch(projectId: string, query: string) {
  const client = useApi();
  const q = query.trim();
  return useQuery({
    queryKey: [...memoryQueryKey(projectId), "search", q] as const,
    enabled: /[\p{L}\p{N}_]/u.test(q),
    queryFn: async (): Promise<MemorySearch> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/memory/search", {
        params: { path: { project_id: projectId }, query: { q, include_archived: true } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The search did not run."));
      return data;
    },
  });
}

/** The SKAN conversion value schemas entered for the project's iOS apps (P6.11). */
export function useCvSchemas(projectId: string) {
  const client = useApi();
  return useQuery({
    queryKey: cvSchemasQueryKey(projectId),
    queryFn: async (): Promise<CvSchemaInfo[]> => {
      const { data, error } = await client.GET("/api/projects/{project_id}/cv-schemas", {
        params: { path: { project_id: projectId } },
      });
      if (data === undefined)
        throw new Error(
          errorMessage(error, "The project's conversion value schemas are not available."),
        );
      return data;
    },
  });
}

/** Every connection with its projects, credential state, expiry and stream count (the Connections page). */
/** While a sync is queued or running, the connection state is asked again this often (P13.18). */
export const SYNC_POLL_MS = 15_000;

function syncing(list: readonly Pick<ConnectionSummary, "sync">[] | undefined): boolean {
  return list?.some((c) => c.sync.activity !== "idle") ?? false;
}

/** The connections; `poll` adds a steady refetch (the setup agent progress list follows the agent). */
export function useConnections(poll: Poll = {}) {
  const client = useApi();
  const every = poll.refetchInterval ?? false;
  return useQuery({
    queryKey: CONNECTIONS_QUERY_KEY,
    refetchInterval: (query) => (syncing(query.state.data) ? SYNC_POLL_MS : every),
    queryFn: async (): Promise<ConnectionSummary[]> => {
      const { data, error } = await client.GET("/api/connections");
      if (data === undefined)
        throw new Error(errorMessage(error, "The connections are not available."));
      return data;
    },
  });
}

/** One connection with its bindings, credential form, streams and recent errors. */
export function useConnection(connectionId: string, enabled = true) {
  const client = useApi();
  return useQuery({
    queryKey: connectionQueryKey(connectionId),
    enabled,
    ...NETWORK_RETRY,
    refetchInterval: (query) =>
      syncing(query.state.data === undefined ? undefined : [query.state.data.connection])
        ? SYNC_POLL_MS
        : false,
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
/** The source cards; with a project, its own project-level connections only (U-09), else all of them. */
export function useSourceCards(projectId: string | null) {
  const client = useApi();
  return useQuery({
    queryKey: [...SOURCES_QUERY_KEY, projectId] as const,
    queryFn: async (): Promise<SourceCard[]> => {
      const { data, error } = await client.GET("/api/sources", {
        params: { query: projectId === null ? {} : { project_id: projectId } },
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

/** The catalog of the published generation and the projects the Data page can scope to. */
export function useDataCatalog() {
  const client = useApi();
  return useQuery({
    queryKey: [...DATA_QUERY_KEY, "catalog"] as const,
    queryFn: async (): Promise<DataCatalog> => {
      const { data, error } = await client.GET("/api/data/catalog");
      if (data === undefined) throw new Error(errorMessage(error, "The catalog is not available."));
      return data;
    },
  });
}

/** One table's column dictionary and catalog documentation. */
export function useDataTable(table: string | null) {
  const client = useApi();
  return useQuery({
    queryKey: [...DATA_QUERY_KEY, "table", table] as const,
    enabled: table !== null,
    ...NETWORK_RETRY,
    queryFn: async (): Promise<TableDetail> => {
      const { data, error } = await client.GET("/api/data/tables/{table}", {
        params: { path: { table: table ?? "" } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The table is not available."));
      return data;
    },
  });
}

/**
 * The first `limit` rows of a table in a project or the portfolio, read through the sandbox. The limit is
 * always sent, so the statement the page shows is the one the request ran (P20.05, J-19 a).
 */
export function useTablePreview(table: string | null, project: string, limit: number) {
  const client = useApi();
  return useQuery({
    queryKey: [...DATA_QUERY_KEY, "preview", table, project, limit] as const,
    enabled: table !== null,
    ...NETWORK_RETRY,
    queryFn: async (): Promise<QueryRows> => {
      const { data, error } = await client.GET("/api/data/tables/{table}/preview", {
        params: { path: { table: table ?? "" }, query: { project, limit } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The preview is not available."));
      return data;
    },
  });
}

/** Per stream freshness, schedule, jobs and gaps, and the meta.gaps records of a scope. */
export function useDataFreshness(project: string) {
  const client = useApi();
  return useQuery({
    queryKey: [...DATA_QUERY_KEY, "freshness", project] as const,
    ...NETWORK_RETRY,
    queryFn: async (): Promise<DataFreshness> => {
      const { data, error } = await client.GET("/api/data/freshness", {
        params: { query: { project } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The freshness is not available."));
      return data;
    },
  });
}

/** Every setting of the Settings page (public URL, backups, retention, security, update check, about). */
export function useSettings() {
  const client = useApi();
  return useQuery({
    queryKey: SETTINGS_QUERY_KEY,
    queryFn: async (): Promise<SettingsState> => {
      const { data, error } = await client.GET("/api/settings");
      if (data === undefined)
        throw new Error(errorMessage(error, "The settings are not available."));
      return data;
    },
  });
}

/** The newest log records of the running service at a level or above, newest first. */
export function useLogs(level: "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL") {
  const client = useApi();
  return useQuery({
    queryKey: [...SETTINGS_QUERY_KEY, "logs", level] as const,
    queryFn: async (): Promise<LogList> => {
      const { data, error } = await client.GET("/api/settings/logs", {
        params: { query: { level, limit: 200 } },
      });
      if (data === undefined) throw new Error(errorMessage(error, "The logs are not available."));
      return data;
    },
  });
}

/** The live panel sessions (this browser marked `current`). */
export function useSessions() {
  const client = useApi();
  return useQuery({
    queryKey: SESSIONS_QUERY_KEY,
    queryFn: async (): Promise<SessionInfo[]> => {
      const { data, error } = await client.GET("/api/auth/sessions");
      if (data === undefined)
        throw new Error(errorMessage(error, "The sessions are not available."));
      return data;
    },
  });
}

/** The MCP tab: the endpoint, every token (never the token itself) and the projects a token can be limited to. */
export function useMcpTab() {
  const client = useApi();
  return useQuery({
    queryKey: MCP_QUERY_KEY,
    queryFn: async (): Promise<McpTab> => {
      const { data, error } = await client.GET("/api/mcp");
      if (data === undefined) throw new Error(errorMessage(error, "The MCP tab is not available."));
      return data;
    },
  });
}

/** The Activity page's filters (P24.03): every one optional; `since`/`until` are ISO 8601 UTC times. */
export interface ActivityFilters {
  project?: string;
  kind?: ActivityPage["events"][number]["kind"];
  actor?: ActivityPage["events"][number]["actor_kind"];
  since?: string;
  until?: string;
}

/** The query string of the Activity filters, set values only, in a fixed order (list and export alike). */
export function activityQuery(filters: ActivityFilters): URLSearchParams {
  const params = new URLSearchParams();
  for (const key of ["project", "kind", "actor", "since", "until"] as const) {
    const value = filters[key];
    if (value !== undefined && value !== "") params.set(key, value);
  }
  return params;
}

/**
 * The Activity stream (`GET /api/activity`), newest first, one page per "Show older" (cursor). Home
 * (P24.02) reads a short first page (`limit`) and, with `pollWhileEmpty`, reads it again that often (ms)
 * while the first page is empty: it waits for the first agent call.
 */
export function useActivity(
  filters: ActivityFilters,
  options: { limit?: number; pollWhileEmpty?: number } = {},
) {
  const client = useApi();
  const { limit, pollWhileEmpty } = options;
  return useInfiniteQuery({
    queryKey: ["activity", filters, limit ?? null] as const,
    initialPageParam: null as string | null,
    getNextPageParam: (last: ActivityPage) => last.next_cursor,
    refetchInterval: (query) =>
      pollWhileEmpty !== undefined && query.state.data?.pages[0]?.events.length === 0
        ? pollWhileEmpty
        : false,
    queryFn: async ({ pageParam }): Promise<ActivityPage> => {
      const { data, error } = await client.GET("/api/activity", {
        params: {
          query: {
            ...filters,
            ...(limit === undefined ? {} : { limit }),
            ...(pageParam === null ? {} : { cursor: pageParam }),
          },
        },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The activity is not available."));
      return data;
    },
  });
}

/** How often the open requests are read again: each page lives 15 minutes (P24.10). */
const OPEN_REQUESTS_POLL_MS = 60_000;

/** The single-use key, sign-in and review pages still open (`GET /api/human-links/open`, P24.10). */
export function useOpenRequests() {
  const client = useApi();
  return useQuery({
    queryKey: ["human-links", "open"] as const,
    refetchInterval: OPEN_REQUESTS_POLL_MS,
    queryFn: async (): Promise<OpenRequests> => {
      const { data, error } = await client.GET("/api/human-links/open");
      if (data === undefined)
        throw new Error(errorMessage(error, "The open requests are not available."));
      return data;
    },
  });
}

/** The MCP tab's OAuth section: status, the DCR switch, stored clients (never a secret) and live grants. */
export function useOAuthSection() {
  const client = useApi();
  return useQuery({
    queryKey: OAUTH_QUERY_KEY,
    queryFn: async (): Promise<OAuthSection> => {
      const { data, error } = await client.GET("/api/mcp/oauth");
      if (data === undefined)
        throw new Error(errorMessage(error, "The OAuth settings are not available."));
      return data;
    },
  });
}

/**
 * The recent MCP tool calls, newest first; `tokenId` narrows them to one token and `refetchInterval` (ms)
 * polls them, e.g. while the Agents page waits for an agent's first call. `withoutLocalAgent` leaves out the
 * setup token's and the header helper tokens' calls on the server, so they never fill the page (P24.97).
 */
export function useMcpCalls(
  tokenId: string,
  refetchInterval: number | false = false,
  withoutLocalAgent = false,
) {
  const client = useApi();
  return useQuery({
    queryKey: [...MCP_QUERY_KEY, "calls", tokenId, withoutLocalAgent] as const,
    refetchInterval,
    placeholderData: (previous) => previous, // keep the table while another token's calls load
    queryFn: async (): Promise<McpCalls> => {
      const { data, error } = await client.GET("/api/mcp/calls", {
        params: {
          query: {
            ...(tokenId === "" ? {} : { token_id: tokenId }),
            ...(withoutLocalAgent ? { without_local_agent: true } : {}),
          },
        },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The recent calls are not available."));
      return data;
    },
  });
}

/** The repo read deny list the repo tools apply: built-in patterns plus the owner's additions (P8.03). */
export function useRepoReadDeny() {
  const client = useApi();
  return useQuery({
    queryKey: READ_DENY_QUERY_KEY,
    queryFn: async (): Promise<ReadDenyInfo> => {
      const { data, error } = await client.GET("/api/github/read-deny");
      if (data === undefined)
        throw new Error(errorMessage(error, "Couldn't load the files agents cannot access."));
      return data;
    },
  });
}

/** Proposals of every project: the open ones (waiting for the owner or an outcome) or the whole history. */
export function useActions(view: "open" | "history") {
  const client = useApi();
  return useQuery({
    queryKey: [...ACTIONS_QUERY_KEY, "list", view] as const,
    queryFn: async (): Promise<ActionsList> => {
      const { data, error } = await client.GET("/api/actions", { params: { query: { view } } });
      if (data === undefined)
        throw new Error(errorMessage(error, "The suggested changes are not available."));
      return data;
    },
  });
}

/**
 * The Approvals list in pages (P24.21): the first page of 50 proposals, and each next page from the last
 * one's `next_before`, so a proposal past the first 50 is reachable. `pending_approval` is the server's
 * total; the proposals of every loaded page are joined in order.
 */
export function useActionPages(view: "open" | "history") {
  const client = useApi();
  const query = useInfiniteQuery({
    queryKey: [...ACTIONS_QUERY_KEY, "pages", view] as const,
    initialPageParam: null as string | null,
    getNextPageParam: (last: ActionsList) => last.next_before ?? null,
    queryFn: async ({ pageParam }): Promise<ActionsList> => {
      const { data, error } = await client.GET("/api/actions", {
        params: { query: { view, ...(pageParam === null ? {} : { before: pageParam }) } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The suggested changes are not available."));
      return data;
    },
  });
  const pages = query.data?.pages;
  const last = pages?.at(-1);
  const data: ActionsList | undefined =
    pages === undefined || last === undefined
      ? undefined
      : {
          proposals: pages.flatMap((p) => p.proposals),
          pending_approval: last.pending_approval,
          next_before: last.next_before ?? null,
        };
  return { ...query, data };
}

/** One proposal for review: the platform diff, guardrails, rationale, evidence and audit trail. */
export function useProposalReview(proposalId: string) {
  const client = useApi();
  return useQuery({
    queryKey: proposalQueryKey(proposalId),
    queryFn: async (): Promise<ProposalReview> => {
      const { data, error } = await client.GET("/api/actions/proposals/{proposal_id}", {
        params: { path: { proposal_id: proposalId } },
      });
      if (data === undefined)
        throw new Error(errorMessage(error, "The suggested change is not available."));
      return data;
    },
  });
}

/** The write master switch, enablement, limits, budget ceilings and account limits. */
export function useWriteSettings() {
  const client = useApi();
  return useQuery({
    queryKey: WRITE_SETTINGS_QUERY_KEY,
    queryFn: async (): Promise<WriteSettings> => {
      const { data, error } = await client.GET("/api/actions/settings");
      if (data === undefined)
        throw new Error(errorMessage(error, "The write settings are not available."));
      return data;
    },
  });
}
