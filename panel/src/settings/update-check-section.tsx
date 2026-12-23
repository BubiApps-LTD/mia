// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";
import type { SettingsState } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText } from "@/components/form";
import { SwitchField } from "@/components/switch-field";
import { LocalTime } from "@/components/local-time";
import { Section } from "./shared";
import { useSettingsUpdate } from "./settings-utils";

export function UpdateCheckSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const [error, setError] = useState<string | null>(null);

  async function toggle(enabled: boolean) {
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/update-check", {
      body: { enabled },
    });
    if (data === undefined) setError(errorMessage(failure, "The update check was not changed."));
    else update({ update_check: data });
  }

  return (
    <Section title="Update check">
      <SwitchField
        label="Check for new MIA versions"
        checked={state.update_check.enabled}
        onCheckedChange={(next) => void toggle(next)}
      />
      <p className="text-sm text-muted-foreground">
        Off by default. MIA sends no telemetry; with the check off it makes no request for it. When
        on, it asks api.github.com for the newest release once a day.
      </p>
      <UpdateCheckAnswer check={state.update_check} />
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </Section>
  );
}

function UpdateCheckAnswer({ check }: { check: SettingsState["update_check"] }) {
  if (!check.enabled || !check.checked_at) return null;
  const checked = (
    <>
      checked <LocalTime value={check.checked_at} />
    </>
  );
  if (check.error) {
    return (
      <p className="text-sm text-muted-foreground">
        Last check failed ({check.error}), {checked}.
      </p>
    );
  }
  if (!check.latest_version) return null;
  return (
    <p className="text-sm">
      {check.newer
        ? `MIA ${check.latest_version} is available`
        : `This is the newest version (${check.latest_version})`}
      , {checked}.
      {check.newer && check.release_url ? (
        <>
          {" "}
          <a className="underline" href={check.release_url} rel="noreferrer" target="_blank">
            Release notes
          </a>
        </>
      ) : null}
    </p>
  );
}
