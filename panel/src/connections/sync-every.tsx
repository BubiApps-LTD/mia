// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useState } from "react";

import type { ConnectionDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SYNC_EVERY_MAX_HOURS, SYNC_EVERY_MIN_HOURS, syncEveryHours } from "@/connections/feeds";

export const SYNC_EVERY_HINT = `How often MIA pulls this connection's feeds, from ${String(SYNC_EVERY_MIN_HOURS)} to ${String(SYNC_EVERY_MAX_HOURS)} hours. A feed the source updates less often is pulled less often.`;
export const SYNC_EVERY_RANGE_ERROR = `Choose a whole number of hours from ${String(SYNC_EVERY_MIN_HOURS)} to ${String(SYNC_EVERY_MAX_HOURS)}.`;

/**
 * "Sync every" (P11.57, ADR-0038): the connection's interval in whole hours, 1 to 24, saved with
 * `PATCH /api/connections/{id}`. A value outside the range is refused here and never sent. Shown on the
 * connection page and in the source dialog's Manage view.
 */
export function SyncEveryControl({
  connectionId,
  value,
  onSaved,
}: {
  connectionId: string;
  /** The saved "Sync every" (`3h`, `1d`). */
  value: string;
  onSaved: (detail: ConnectionDetail) => void;
}) {
  const client = useApi();
  const saved = syncEveryHours(value);
  const [text, setText] = useState(saved === null ? "" : String(saved));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const hours = Number(text.trim());
    if (
      text.trim() === "" ||
      !Number.isInteger(hours) ||
      hours < SYNC_EVERY_MIN_HOURS ||
      hours > SYNC_EVERY_MAX_HOURS
    ) {
      setError(SYNC_EVERY_RANGE_ERROR);
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.PATCH("/api/connections/{connection_id}", {
      params: { path: { connection_id: connectionId } },
      body: { sync_every: `${String(hours)}h` },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "Couldn't save Sync every. Try again."));
      return;
    }
    onSaved(data);
  }

  return (
    <form
      aria-label="Sync every"
      className="space-y-2"
      noValidate
      onSubmit={(event) => {
        void submit(event);
      }}
    >
      <Field label="Sync every (hours)" hint={SYNC_EVERY_HINT}>
        {(id, hintId) => (
          <div className="flex items-center gap-2">
            <Input
              id={id}
              aria-describedby={hintId}
              aria-invalid={error === null ? undefined : true}
              className="w-24"
              type="number"
              inputMode="numeric"
              min={SYNC_EVERY_MIN_HOURS}
              max={SYNC_EVERY_MAX_HOURS}
              step={1}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
            <Button type="submit" variant="outline" disabled={busy}>
              Save interval
            </Button>
          </div>
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </form>
  );
}
