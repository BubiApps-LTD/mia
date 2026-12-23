// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useState } from "react";
import type { SettingsState } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { Field } from "@/components/form";
import { SwitchField } from "@/components/switch-field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Section, Outcome } from "./shared";
import { useSettingsUpdate } from "./settings-utils";

export function RetentionSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const retention = state.retention;
  const [months, setMonths] = useState(String(retention.deep_mode_months));
  const [compaction, setCompaction] = useState(retention.compaction);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/retention", {
      body: { deep_mode_months: Number(months), compaction },
    });
    if (data === undefined) setError(errorMessage(failure, "The retention was not saved."));
    else {
      update({ retention: data });
      setSaved("Retention saved.");
    }
  }

  return (
    <Section title="Data retention">
      <form className="space-y-3" onSubmit={(event) => void save(event)}>
        <Field
          label="Firebase raw events: months to keep"
          hint="Older events are deleted a whole month at a time. Every deletion is logged."
        >
          {(id, hintId) => (
            <Input
              id={id}
              type="number"
              min={1}
              max={retention.max_deep_mode_months}
              className="w-28"
              aria-describedby={hintId}
              value={months}
              onChange={(event) => {
                setMonths(event.target.value);
              }}
            />
          )}
        </Field>
        <SwitchField
          label="Compact older months to save disk space (recommended)"
          hint="Merges the stored files of each closed month into one file."
          checked={compaction}
          onCheckedChange={setCompaction}
        />
        <Button type="submit">Save retention</Button>
      </form>
      <Outcome saved={saved} error={error} />
    </Section>
  );
}
