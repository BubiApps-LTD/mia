// SPDX-License-Identifier: AGPL-3.0-only

import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { errorMessage, useApi } from "@/api/context";
import { ErrorText } from "@/components/form";

/**
 * Where the provider's consent page sends the browser back (P4.08). The page hands `state` and `code` to
 * the API, which trades the code once for the refresh token, then opens the connection.
 */
export function OAuthCallbackPage() {
  const client = useApi();
  const navigate = useNavigate();
  const search = useRouterState({ select: (s) => s.location.searchStr });
  const params = new URLSearchParams(search);
  // TikTok names the code auth_code (P6.04); Google names it code.
  const code = params.get("code") || params.get("auth_code");
  const state = params.get("state");
  const denied = params.get("error");
  const invalid =
    denied === "access_denied"
      ? "The sign-in was cancelled. Start it again from the connection."
      : denied !== null || code === null || state === null
        ? "The provider did not send a sign-in code back. Start it again from the connection."
        : null;
  const [failure, setFailure] = useState<string | null>(null);
  const [connectionId, setConnectionId] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (invalid !== null || code === null || state === null || started.current) return;
    started.current = true;
    void (async () => {
      const { data, error } = await client.POST("/api/oauth/complete", { body: { state, code } });
      if (data === undefined) {
        setFailure(errorMessage(error, "The sign-in could not be completed."));
        return;
      }
      if (!data.ok) {
        setConnectionId(data.connection_id);
        setFailure(data.error?.reason ?? "The sign-in failed.");
        return;
      }
      void navigate({
        to: "/connections/$connectionId",
        params: { connectionId: data.connection_id },
      });
    })();
  }, [client, navigate, invalid, code, state]);

  const message = invalid ?? failure;
  return (
    <section className="space-y-2">
      <h1 className="text-2xl font-semibold">Signing in</h1>
      {message === null ? (
        <p role="status">Completing the sign-in…</p>
      ) : (
        <>
          <ErrorText>{message}</ErrorText>
          {connectionId === null ? (
            <Link to="/connections" className="underline">
              All connections
            </Link>
          ) : (
            <Link to="/connections/$connectionId" params={{ connectionId }} className="underline">
              Back to the connection
            </Link>
          )}
        </>
      )}
    </section>
  );
}
