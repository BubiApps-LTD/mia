// SPDX-License-Identifier: AGPL-3.0-only

import { EyeIcon, EyeOffIcon } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/**
 * Password with a show/hide switch (P13.22, V-14), and a code when two-factor sign-in is on; calls
 * `onSignedIn` with a live session.
 */
export function LoginForm({ totp, onSignedIn }: { totp: boolean; onSignedIn: () => void }) {
  const client = useApi();
  const passwordId = useId();
  const codeId = useId();
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const { data, error: failure } = await client.POST("/api/auth/login", {
      body: totp ? { password, totp_code: code.trim() } : { password },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "Sign-in failed."));
      return;
    }
    setCsrfToken(data.csrf_token);
    onSignedIn();
  }

  return (
    <form className="w-full max-w-sm space-y-4" onSubmit={(event) => void submit(event)}>
      <div className="space-y-1">
        <label htmlFor={passwordId} className="block text-sm font-medium">
          Password
        </label>
        <div className="relative">
          <Input
            id={passwordId}
            type={visible ? "text" : "password"}
            autoComplete="current-password"
            className="pr-10"
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="absolute top-1/2 right-0.5 -translate-y-1/2"
            aria-label={visible ? "Hide password" : "Show password"}
            aria-controls={passwordId}
            onClick={() => {
              setVisible((shown) => !shown);
            }}
          >
            {visible ? <EyeOffIcon aria-hidden="true" /> : <EyeIcon aria-hidden="true" />}
          </Button>
        </div>
      </div>
      {totp ? (
        <div className="space-y-1">
          <label htmlFor={codeId} className="block text-sm font-medium">
            Code from your authenticator app
          </label>
          <Input
            id={codeId}
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onChange={(event) => {
              setCode(event.target.value);
            }}
          />
        </div>
      ) : null}
      {error === null ? null : (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <Button type="submit" className="w-full">
        Sign in
      </Button>
    </form>
  );
}
