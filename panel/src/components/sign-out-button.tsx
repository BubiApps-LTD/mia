// SPDX-License-Identifier: AGPL-3.0-only

import { useAuthStatus } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { useSignOut } from "@/components/use-sign-out";

/** The Sign out button of the frame outside the shell (the setup wizard); only for a signed-in browser. */
export function SignOutButton() {
  const auth = useAuthStatus();
  const { signOut, busy, error } = useSignOut();

  if (auth.data?.authenticated !== true) return null;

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
