// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";
import type { TotpEnrollmentInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, SETTINGS_QUERY_KEY } from "@/api/queries";
import { Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Outcome } from "./shared";

export function TotpSettings({ enabled }: { enabled: boolean }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [enrollment, setEnrollment] = useState<TotpEnrollmentInfo | null>(null);
  // V-41: the password is asked only after the owner chose to set up two-factor sign-in
  const [starting, setStarting] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
  }

  async function begin(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.POST("/api/auth/totp/setup", {
      body: { password },
    });
    if (data === undefined) setError(errorMessage(failure, "Two-factor sign-in could not start."));
    else {
      setEnrollment(data);
      setPassword("");
    }
  }

  async function confirm(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const { response, error: failure } = await client.POST("/api/auth/totp/enable", {
      body: { code: code.trim() },
    });
    if (!response.ok) {
      setError(errorMessage(failure, "That code was not accepted."));
      return;
    }
    setEnrollment(null);
    setStarting(false);
    setCode("");
    setSaved("Two-factor sign-in is on.");
    refresh();
  }

  async function disable(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { response, error: failure } = await client.POST("/api/auth/totp/disable", {
      body: { password, code: code.trim() },
    });
    if (!response.ok) {
      setError(errorMessage(failure, "Two-factor sign-in was not turned off."));
      return;
    }
    setPassword("");
    setCode("");
    setSaved("Two-factor sign-in is off.");
    refresh();
  }

  const passwordField = (
    <Field label="Password">
      {(id) => (
        <Input
          id={id}
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => {
            setPassword(event.target.value);
          }}
        />
      )}
    </Field>
  );
  const codeField = (
    <Field label="Code from the app">
      {(id) => (
        <Input
          id={id}
          inputMode="numeric"
          autoComplete="one-time-code"
          value={code}
          onChange={(event) => {
            setCode(event.target.value);
          }}
        />
      )}
    </Field>
  );

  return (
    <div className="space-y-3">
      {enabled ? (
        <form className="space-y-3" onSubmit={(event) => void disable(event)}>
          <p className="text-sm">On: sign-ins ask for a code from your authenticator app.</p>
          {passwordField}
          {codeField}
          <Button type="submit" variant="outline">
            Turn off two-factor sign-in
          </Button>
        </form>
      ) : enrollment === null && !starting ? (
        <div className="space-y-3">
          <p className="text-sm">Off. Ask for a code from an authenticator app at every sign-in.</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              setStarting(true);
            }}
          >
            Set up two-factor sign-in
          </Button>
        </div>
      ) : enrollment === null ? (
        <form className="space-y-3" onSubmit={(event) => void begin(event)}>
          <p className="text-sm">Enter your password to start.</p>
          {passwordField}
          <div className="flex gap-2">
            <Button type="submit">Continue</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setStarting(false);
                setPassword("");
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <form className="space-y-3" onSubmit={(event) => void confirm(event)}>
          <p className="text-sm">
            Add this secret to your authenticator app. Copy it now; you cannot view it again.{" "}
            <code className="rounded bg-muted px-1 break-all">{enrollment.secret}</code>
          </p>
          <p className="text-sm break-all text-muted-foreground">{enrollment.otpauth_uri}</p>
          {codeField}
          <Button type="submit" variant="outline">
            Turn on two-factor sign-in
          </Button>
        </form>
      )}
      <Outcome saved={saved} error={error} />
    </div>
  );
}
