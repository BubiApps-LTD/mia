// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";
import { setCsrfToken } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, SESSIONS_QUERY_KEY } from "@/api/queries";
import { Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { PasswordInput } from "@/components/password-input";
import { Outcome } from "./shared";

/**
 * Change password (P13.28, R-20): every field has the sign-in page's show/hide switch, and the new
 * password is typed twice, so a typo can't lock out the one admin. A mismatch is caught here and
 * nothing is sent.
 */
export function PasswordForm() {
  const client = useApi();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    if (next !== repeat) {
      setError("The new passwords don't match. Type the same password in both fields.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/auth/password", {
      body: { current_password: current, new_password: next },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The password was not changed."));
      return;
    }
    setCsrfToken(data.csrf_token);
    queryClient.setQueryData(AUTH_QUERY_KEY, data);
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
    setCurrent("");
    setNext("");
    setRepeat("");
    setSaved("Password changed. Every other session was signed out.");
  }

  return (
    <form className="space-y-3" onSubmit={(event) => void save(event)}>
      <Field label="Current password">
        {(id) => (
          <PasswordInput
            id={id}
            autoComplete="current-password"
            value={current}
            onChange={(event) => {
              setCurrent(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="New password" hint="8 to 1,024 characters.">
        {(id, hintId) => (
          <PasswordInput
            id={id}
            autoComplete="new-password"
            aria-describedby={hintId}
            value={next}
            onChange={(event) => {
              setNext(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Confirm new password">
        {(id) => (
          <PasswordInput
            id={id}
            autoComplete="new-password"
            aria-invalid={repeat !== "" && repeat !== next ? true : undefined}
            value={repeat}
            onChange={(event) => {
              setRepeat(event.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit">Change password</Button>
      <Outcome saved={saved} error={error} />
    </form>
  );
}
