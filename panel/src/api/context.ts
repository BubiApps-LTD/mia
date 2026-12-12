// SPDX-License-Identifier: AGPL-3.0-only

import { createContext, useContext } from "react";

import { api, type ApiClient } from "@/api/client";

/** The API client of the component tree: the shared `api` in the app, a client with a stubbed fetch in tests. */
export const ApiContext = createContext<ApiClient>(api);

export function useApi(): ApiClient {
  return useContext(ApiContext);
}

/** The readable message of an error body (`{"detail": "..."}` from FastAPI, or a validation list). */
export function errorMessage(error: unknown, fallback: string): string {
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = error.detail;
    if (typeof detail === "string") return detail;
    // a memory refusal (P18.16): {"detail": {"code", "message"}}
    if (typeof detail === "object" && detail !== null && "message" in detail) {
      return String(detail.message);
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first: unknown = detail[0];
      if (typeof first === "object" && first !== null && "msg" in first) {
        return String(first.msg);
      }
    }
  }
  return fallback;
}
