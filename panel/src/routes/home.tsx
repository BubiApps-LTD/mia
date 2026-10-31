// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";

import { useAuthStatus, useSetupState } from "@/api/queries";
import { ProjectsList } from "@/projects/projects-list";

export function HomePage() {
  const auth = useAuthStatus();
  const signedIn = auth.data !== undefined && auth.data.authenticated && !auth.data.setup_required;
  const setup = useSetupState(signedIn);

  if (auth.data?.setup_required) return <Navigate to="/setup" />;
  if (auth.data !== undefined && !auth.data.authenticated) return <Navigate to="/login" />;
  if (setup.data !== undefined && !setup.data.completed) return <Navigate to="/setup" />;
  if (signedIn && setup.data?.completed) return <ProjectsList />;
  return (
    <section className="space-y-2">
      <h1 className="text-2xl font-semibold">MIA</h1>
      {auth.isError ? (
        <p role="alert">{auth.error.message}</p>
      ) : (
        <p className="text-muted-foreground">Loading the panel…</p>
      )}
    </section>
  );
}
