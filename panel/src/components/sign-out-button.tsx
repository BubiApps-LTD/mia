// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useAuthStatus } from "@/api/queries";
import { Button } from "@/components/ui/button";

/**
 * Header control that ends this browser's session (P2.16): logout on the server, forget the CSRF
 * token and every cached query, then go to /login. Shown only to a signed-in browser.
 */
export function SignOutButton() {
  const client = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const auth = useAuthStatus();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (auth.data?.authenticated !== true) return null;

  async function signOut() {
    setBusy(true);
    setError(null);
    try {
      let result;
      try {
        result = await client.POST("/api/auth/logout");
      } catch {
        // openapi-fetch rejects (TypeError) when the panel cannot be reached at all (P2.18).
        setError("Sign-out failed: the panel could not be reached.");
        return;
      }
      const { response, error: failure } = result;
      // 401: the session already ended elsewhere; the browser is signed out either way.
      if (!response.ok && response.status !== 401) {
        setError(errorMessage(failure, "Sign-out failed."));
        return;
      }
      setCsrfToken(null);
      queryClient.clear();
    } finally {
      setBusy(false);
    }
    await navigate({ to: "/login" });
  }

  return (
    <div className="flex items-center gap-2">
      {error === null ? null : (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <Button size="sm" variant="outline" disabled={busy} onClick={() => void signOut()}>
        Sign out
      </Button>
    </div>
  );
}
