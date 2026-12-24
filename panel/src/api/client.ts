// SPDX-License-Identifier: AGPL-3.0-only

import createClient, { type Middleware } from "openapi-fetch";

import { confirmationMiddleware } from "@/api/confirmations";
import type { components, paths } from "@/api/schema";

/** The header the backend checks on every state-changing request of a session (S-06, P2.02). */
export const CSRF_HEADER = "X-CSRF-Token";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** Adds the session's CSRF token (from `AuthStatus.csrf_token`) to every non-GET request. */
export function csrfMiddleware(token: () => string | null): Middleware {
  return {
    onRequest({ request }) {
      const value = token();
      if (value !== null && !SAFE_METHODS.has(request.method.toUpperCase())) {
        request.headers.set(CSRF_HEADER, value);
      }
      return request;
    },
  };
}

/**
 * The panel API is served by the same origin as the SPA (ADR-0005); requests carry the `HttpOnly` session
 * cookie, and state-changing requests the CSRF token returned by login, setup and `GET /api/auth/status`.
 */
export function createApiClient(
  options: { baseUrl?: string; fetch?: typeof fetch; csrfToken?: () => string | null } = {},
) {
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "same-origin",
    ...(options.fetch === undefined ? {} : { fetch: options.fetch }),
  });
  client.use(csrfMiddleware(options.csrfToken ?? (() => null)));
  // P13.13: every successful state-changing request confirms itself with a toast.
  client.use(confirmationMiddleware());
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;
export type SystemInfo = components["schemas"]["SystemInfo"];
export type AuthStatus = components["schemas"]["AuthStatus"];
export type SetupState = components["schemas"]["SetupState"];
export type TotpEnrollmentInfo = components["schemas"]["TotpEnrollmentInfo"];
export type ProjectInfo = components["schemas"]["ProjectInfo"];
export type ReadDenyInfo = components["schemas"]["ReadDenyInfo"];
export type ProjectDetail = components["schemas"]["ProjectDetail"];
export type AppInfo = components["schemas"]["AppInfo"];
export type AppCreate = components["schemas"]["AppCreate"];
export type AppUpdate = components["schemas"]["AppUpdate"];
export type CvSchemaInfo = components["schemas"]["CvSchemaInfo"];
export type CvSchemaCreate = components["schemas"]["CvSchemaCreate"];
export type CvEntry = components["schemas"]["CvEntryBody"];
export type BindingInfo = components["schemas"]["BindingInfo"];
export type BindingCreate = components["schemas"]["BindingCreate"];
export type ConnectionInfo = components["schemas"]["ConnectionInfo"];
export type ConnectionSummary = components["schemas"]["ConnectionSummary"];
export type ConnectionDetail = components["schemas"]["ConnectionDetail"];
export type StreamInfo = components["schemas"]["StreamInfo"];
export type ErrorInfo = components["schemas"]["ErrorInfo"];
export type SyncInfo = components["schemas"]["SyncInfo"];
export type HistoryCounts = components["schemas"]["HistoryCounts"];
export type WarehousePublish = components["schemas"]["WarehousePublish"];
export type CredentialField = components["schemas"]["CredentialField"];
export type SourceCard = components["schemas"]["SourceCard"];
export type CardError = components["schemas"]["CardError"];
export type DuplicateConnection = components["schemas"]["DuplicateConnection"];
export type ConnectionTestResult = components["schemas"]["ConnectionTestResult"];
export type DiscoveredPartInfo = components["schemas"]["DiscoveredPartInfo"];
export type OAuthCompleteResult = components["schemas"]["OAuthCompleteResult"];
export type UnassignedList = components["schemas"]["UnassignedList"];
export type UnassignedItem = components["schemas"]["UnassignedItem"];
export type DataCatalog = components["schemas"]["DataCatalog"];
export type CatalogTable = components["schemas"]["CatalogTable"];
export type TableDetail = components["schemas"]["TableDetail"];
export type QueryRows = components["schemas"]["QueryRows"];
export type DataFreshness = components["schemas"]["DataFreshness"];
export type SettingsState = components["schemas"]["SettingsState"];
export type OutboundSource = components["schemas"]["OutboundSource"];
export type BackupRequest = components["schemas"]["BackupRequest"];
export type BackupJob = components["schemas"]["BackupJob"];
export type LogList = components["schemas"]["LogList"];
export type SessionInfo = components["schemas"]["SessionInfo"];
export type McpTab = components["schemas"]["McpTab"];
export type McpTokenInfo = components["schemas"]["McpTokenInfo"];
export type McpTokenRequest = components["schemas"]["McpTokenRequest"];
export type McpIssuedToken = components["schemas"]["McpIssuedToken"];
export type McpCall = components["schemas"]["McpCall"];
export type McpCalls = components["schemas"]["McpCalls"];
export type ActivityPage = components["schemas"]["ActivityPage"];
export type ActivityEvent = components["schemas"]["ActivityEvent"];
export type ActivityCall = components["schemas"]["ActivityCall"];
export type OpenRequests = components["schemas"]["OpenRequests"];
export type OpenRequest = components["schemas"]["OpenRequest"];
export type OAuthSection = components["schemas"]["OAuthSection"];
export type OAuthClientInfo = components["schemas"]["OAuthClientInfo"];
export type OAuthGrantInfo = components["schemas"]["OAuthGrantInfo"];
export type OAuthIssuedClient = components["schemas"]["OAuthIssuedClient"];
export type GitHubConnectionInfo = components["schemas"]["GitHubConnectionInfo"];
export type GitHubRepoInfo = components["schemas"]["GitHubRepoInfo"];
export type ProjectRepoInfo = components["schemas"]["ProjectRepoInfo"];
export type ProjectRepoCreate = components["schemas"]["ProjectRepoCreate"];
export type ActionsList = components["schemas"]["ActionsList"];
export type ProposalListItem = components["schemas"]["ProposalListItem"];
export type ProposalReview = components["schemas"]["ProposalReview"];
export type ActionReview = components["schemas"]["ActionReview"];
export type ActionOutcome = components["schemas"]["ActionOutcome"];
export type WriteSettings = components["schemas"]["WriteSettings"];
export type SwitchChange = components["schemas"]["SwitchChange"];
export type DoctorReport = components["schemas"]["DoctorReport"];
export type DoctorCheck = components["schemas"]["DoctorCheck"];
export type PlatformSettings = components["schemas"]["PlatformSettings"];
export type LimitInfo = components["schemas"]["LimitInfo"];
export type AccountInfo = components["schemas"]["AccountInfo"];
export type MemoryOverview = components["schemas"]["MemoryOverview"];
export type MemoryIndexNote = components["schemas"]["MemoryIndexNote"];
export type MemoryNoteView = components["schemas"]["MemoryNoteView"];
export type MemoryNotes = components["schemas"]["MemoryNotes"];
export type MemorySearch = components["schemas"]["MemorySearch"];
export type MemorySearchHit = components["schemas"]["MemorySearchHit"];
export type MemoryWritten = components["schemas"]["MemoryWritten"];
export type MemoryHistory = components["schemas"]["MemoryHistory"];
export type MemoryRevisionView = components["schemas"]["MemoryRevisionView"];
export type MemorySettingsView = components["schemas"]["MemorySettingsView"];
export type MemoryImportReport = components["schemas"]["MemoryImportReport"];
export type MemoryImportRow = components["schemas"]["MemoryImportRow"];
export type MemoryProposalView = components["schemas"]["MemoryProposalView"];
export type MemoryProposals = components["schemas"]["MemoryProposals"];

let currentCsrfToken: string | null = null;

/** Remember the CSRF token of the current session (call with `AuthStatus.csrf_token`). */
export function setCsrfToken(token: string | null): void {
  currentCsrfToken = token;
}

/** The CSRF token of the current session, or null before login. */
export function getCsrfToken(): string | null {
  return currentCsrfToken;
}

/** The one client the panel uses; tests build their own with a stubbed `fetch`. */
export const api = createApiClient({ csrfToken: getCsrfToken });
