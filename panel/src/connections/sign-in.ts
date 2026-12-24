// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";

import { errorMessage, useApi } from "@/api/context";

/**
 * Starts the browser sign-in that gives a user-OAuth source its read token (P13.25). The connection
 * page's banner and section and the project Sources card (P24.58) all start it from here.
 */
export function useSignIn(connectionId: string) {
  const client = useApi();
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/oauth/start",
      {
        params: { path: { connection_id: connectionId } },
        body: { redirect_uri: `${window.location.origin}/oauth/callback`, purpose: "read" },
      },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    window.location.assign(data.authorization_url);
  }
  return { error, start };
}
