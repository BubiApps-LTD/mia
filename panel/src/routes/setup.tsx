// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import { QueryFallback } from "@/components/states";
import { AUTH_QUERY_KEY, useAuthStatus, useSetupState } from "@/api/queries";
import { LoginForm } from "@/components/login-form";
import { SetupWizard } from "@/setup/wizard";

/**
 * The first-launch wizard; it resumes where the server says the setup stands. One wizard element stays
 * mounted while the auth status and the setup state refresh, so a step keeps its state (P13.06).
 */
export function SetupPage() {
  const queryClient = useQueryClient();
  const auth = useAuthStatus();
  const signedIn = auth.data !== undefined && auth.data.authenticated && !auth.data.setup_required;
  const setup = useSetupState(signedIn);

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (!auth.data.setup_required && !auth.data.authenticated) {
    return (
      <section className="space-y-4">
        <h1 className="text-2xl font-semibold">Sign in to continue the setup</h1>
        <LoginForm
          totp={auth.data.totp_enabled}
          onSignedIn={() => void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY })}
        />
      </section>
    );
  }
  return (
    <SetupWizard
      auth={auth.data}
      setup={signedIn ? (setup.data ?? null) : null}
      setupError={setup.isError ? setup.error.message : null}
    />
  );
}
