// SPDX-License-Identifier: AGPL-3.0-only

import createClient from "openapi-fetch";

import type { components, paths } from "@/api/schema";

/** The panel API is served by the same origin as the SPA (ADR-0005); requests carry the session cookie. */
export function createApiClient(options: { baseUrl?: string; fetch?: typeof fetch } = {}) {
  return createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "same-origin",
    ...(options.fetch === undefined ? {} : { fetch: options.fetch }),
  });
}

export type ApiClient = ReturnType<typeof createApiClient>;
export type SystemInfo = components["schemas"]["SystemInfo"];

/** The one client the panel uses; tests build their own with a stubbed `fetch`. */
export const api = createApiClient();
