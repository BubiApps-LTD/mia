// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Navigate, useNavigate } from "@tanstack/react-router";

import { QueryFallback } from "@/components/states";
import { AUTH_QUERY_KEY, useAuthStatus } from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { CopySnippet } from "@/components/copy-snippet";
import { LoginForm } from "@/components/login-form";
import { useResolvedTheme } from "@/theme/theme";

/** What to do about a forgotten password (R-22, P12.16), shown under the sign-in button. */
const PASSWORD_HELP = "Forgot your password? Reset it on the server:";
/** The real command (`backend/mia/cli.py`, P12.16) in the container compose names `mia` (P20.03); the shell
 * test checks both. */
const RESET_PASSWORD_COMMAND = "docker exec -it mia mia reset-password";

/** The sign-in page (P13.22, V-14): a centered card with the MIA logo, every return visit starts here. */
export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const auth = useAuthStatus();
  const theme = useResolvedTheme();

  if (auth.data === undefined) return <QueryFallback query={auth} label="the sign-in state" />;
  if (auth.data.setup_required) return <Navigate to="/setup" />;
  if (auth.data.authenticated) return <Navigate to="/" />;
  return (
    <section
      aria-labelledby="sign-in-heading"
      className="mx-auto mt-8 w-full max-w-[400px] space-y-6 rounded-xl border border-border bg-card p-8 text-card-foreground shadow-sm"
      data-sign-in-card=""
    >
      <div className="flex flex-col items-center gap-4">
        <BrandLogo variant="plate" ground={theme} decorative className="h-[100px]" />
        <h1 id="sign-in-heading" className="text-xl font-semibold">
          Sign in to MIA
        </h1>
      </div>
      <LoginForm
        totp={auth.data.totp_enabled}
        onSignedIn={() => {
          void queryClient
            .invalidateQueries({ queryKey: AUTH_QUERY_KEY })
            .then(() => navigate({ to: "/" }));
        }}
      />
      {/* P13.28 (R-22), P12.16: recovery guidance names the real CLI command. */}
      <div className="space-y-2 text-left" data-password-help="">
        <p className="text-sm text-muted-foreground">{PASSWORD_HELP}</p>
        <CopySnippet kind="command" label="Reset command" text={RESET_PASSWORD_COMMAND} />
      </div>
    </section>
  );
}
