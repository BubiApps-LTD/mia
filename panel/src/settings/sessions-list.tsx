// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { errorMessage, useApi } from "@/api/context";
import { SESSIONS_QUERY_KEY, useSessions } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { ErrorText } from "@/components/form";
import { Button } from "@/components/ui/button";
import { describeUserAgent } from "@/lib/user-agent";
import { visibleText } from "@/lib/visible-text";
import { UtcTime } from "@/components/utc-time";

/**
 * The signed-in browsers (P2.09, P13.23): when each signed in and was last active, the browser as words,
 * and sign-out of one or of all the others. With `showAgent` (Password & sign-in, the one full list since P24.38) the
 * full user agent follows as escaped text, so an odd or spoofed one is visible as it was sent.
 */
export function SessionsList({ showAgent = false }: { showAgent?: boolean }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const sessions = useSessions();
  const [error, setError] = useState<string | null>(null);

  async function revoke(sessionId: string): Promise<boolean> {
    const { response, error: failure } = await client.DELETE("/api/auth/sessions/{session_id}", {
      params: { path: { session_id: sessionId } },
    });
    if (!response.ok) setError(errorMessage(failure, "The session was not signed out."));
    return response.ok;
  }

  async function revokeOne(sessionId: string) {
    setError(null);
    await revoke(sessionId);
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
  }

  async function revokeOthers(ids: string[]) {
    setError(null);
    for (const id of ids) {
      if (!(await revoke(id))) break;
    }
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
  }

  const others = (sessions.data ?? []).filter((s) => !s.current).map((s) => s.session_id);
  return (
    <div className="space-y-2">
      <QueryFallback query={sessions} label="sessions" />
      {sessions.data === undefined ? null : (
        <ul aria-label="Sessions" className="divide-y divide-border text-sm">
          {sessions.data.map((session) => (
            <li key={session.session_id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="min-w-0 flex-1">
                <span className="font-medium">{describeUserAgent(session.user_agent)}</span>
                {session.current ? " · This browser" : null} · Signed in{" "}
                <UtcTime value={session.created_at} />
                {session.current ? (
                  " · Active now"
                ) : (
                  <>
                    {" "}
                    · Last active <UtcTime value={session.last_seen_at} />
                  </>
                )}
                {!showAgent ||
                session.user_agent === null ||
                session.user_agent.trim() === "" ? null : (
                  <span
                    data-user-agent=""
                    className="block font-mono text-xs break-all text-muted-foreground"
                  >
                    {visibleText(session.user_agent)}
                  </span>
                )}
              </span>
              {session.current ? null : (
                <Button
                  size="sm"
                  variant="outline"
                  aria-label={`Sign out ${describeUserAgent(session.user_agent)}`}
                  onClick={() => void revokeOne(session.session_id)}
                >
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {others.length === 0 ? null : (
        <Button variant="outline" onClick={() => void revokeOthers(others)}>
          Sign out all other sessions
        </Button>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}
