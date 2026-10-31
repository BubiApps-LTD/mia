// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Navigate, useNavigate } from "@tanstack/react-router";

import { AUTH_QUERY_KEY, useAuthStatus } from "@/api/queries";
import { LoginForm } from "@/components/login-form";

export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const auth = useAuthStatus();

  if (auth.isError) return <p role="alert">{auth.error.message}</p>;
  if (auth.data === undefined) return <p role="status">Loading…</p>;
  if (auth.data.setup_required) return <Navigate to="/setup" />;
  if (auth.data.authenticated) return <Navigate to="/" />;
  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Sign in to MIA</h1>
      <LoginForm
        totp={auth.data.totp_enabled}
        onSignedIn={() => {
          void queryClient
            .invalidateQueries({ queryKey: AUTH_QUERY_KEY })
            .then(() => navigate({ to: "/" }));
        }}
      />
    </section>
  );
}
