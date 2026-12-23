// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";
import type { SettingsState } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Section, Outcome } from "./shared";
import { useSettingsUpdate } from "./settings-utils";

export function PublicUrlSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const [value, setValue] = useState(state.public_url.public_url ?? "");
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(next: string | null) {
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/public-url", {
      body: { public_url: next },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The public URL was not saved."));
      return;
    }
    update({ public_url: data });
    setValue(data.public_url ?? "");
    setSaved(data.public_url === null ? "Public URL cleared." : "Public URL saved.");
  }

  return (
    <Section title="Public URL">
      <p className="text-sm">
        The HTTPS address agents on other computers use to reach MIA, usually through a reverse
        proxy or a tunnel that holds the certificate. Leave it empty if your agents run on this
        server.
      </p>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void save(value.trim() === "" ? null : value.trim());
        }}
      >
        <Field label="Public URL" hint="For example https://mia.example.com (no path).">
          {(id, hintId) => (
            <Input
              id={id}
              type="url"
              inputMode="url"
              placeholder="https://"
              aria-describedby={hintId}
              value={value}
              onChange={(event) => {
                setValue(event.target.value);
              }}
            />
          )}
        </Field>
        <div className="flex gap-2">
          <Button type="submit">Save public URL</Button>
          {state.public_url.public_url === null ? null : (
            <Button type="button" variant="outline" onClick={() => void save(null)}>
              Clear
            </Button>
          )}
        </div>
      </form>
      <p className="text-sm">
        MCP endpoint: <code className="break-all">{state.public_url.mcp_endpoint}</code>
      </p>
      <p className="text-sm">
        On this server: <code className="break-all">{state.public_url.local_url}</code>
      </p>
      <p className="text-sm text-muted-foreground">
        Set by MIA_LOCAL_URL when the container starts. To move MIA to another port, change MIA_PORT
        in the compose file, or the -p port and MIA_LOCAL_URL together.
      </p>
      <Outcome saved={saved} error={error} />
    </Section>
  );
}
