// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";

import { useAuthStatus, useSetupState } from "@/api/queries";

export function HomePage() {
  const auth = useAuthStatus();
  const signedIn = auth.data !== undefined && auth.data.authenticated && !auth.data.setup_required;
  const setup = useSetupState(signedIn);

  if (auth.data?.setup_required) return <Navigate to="/setup" />;
  if (auth.data !== undefined && !auth.data.authenticated) return <Navigate to="/login" />;
  if (setup.data !== undefined && !setup.data.completed) return <Navigate to="/setup" />;
  return (
    <section className="space-y-2">
      <h1 className="text-2xl font-semibold">MIA</h1>
      {auth.isError ? (
        <p role="alert">{auth.error.message}</p>
      ) : (
        <p className="text-muted-foreground">Panel skeleton. Pages arrive with their phases.</p>
      )}
    </section>
  );
}
