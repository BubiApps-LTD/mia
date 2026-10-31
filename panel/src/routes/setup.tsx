// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import { AUTH_QUERY_KEY, useAuthStatus, useSetupState } from "@/api/queries";
import { LoginForm } from "@/components/login-form";
import { resumeStep } from "@/setup/steps";
import { SetupWizard } from "@/setup/wizard";

/** The first-launch wizard; it resumes where the server says the setup stands. */
export function SetupPage() {
  const queryClient = useQueryClient();
  const auth = useAuthStatus();
  const signedIn = auth.data !== undefined && auth.data.authenticated && !auth.data.setup_required;
  const setup = useSetupState(signedIn);

  if (auth.isError) return <p role="alert">{auth.error.message}</p>;
  if (auth.data === undefined) return <p role="status">Loading…</p>;
  if (auth.data.setup_required) return <SetupWizard initialStep={1} initialSetup={null} />;
  if (!auth.data.authenticated) {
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
  if (setup.isError) return <p role="alert">{setup.error.message}</p>;
  if (setup.data === undefined) return <p role="status">Loading…</p>;
  return <SetupWizard initialStep={resumeStep(auth.data, setup.data)} initialSetup={setup.data} />;
}
