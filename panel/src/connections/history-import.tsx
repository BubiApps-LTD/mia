// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useState } from "react";

import type { ConnectionDetail, ConnectionSummary } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  HISTORY_PAUSED_TEXT,
  historyDepthHint,
  historyDepthRangeError,
} from "@/connections/history-text";

/**
 * The history import controls (P11.55) next to the "Importing history" line: "Pause history import" /
 * "Resume history import", and "History depth" in whole days from 1 to the connector's deepest declared
 * history, both saved with `PATCH /api/connections/{id}`. A depth outside the range is refused here and
 * never sent. Pausing keeps the waiting parts queued; scheduled syncs and Sync now go on.
 */
export function HistoryImportControls({
  connection,
  onSaved,
}: {
  connection: ConnectionSummary;
  onSaved: (detail: ConnectionDetail) => void;
}) {
  const client = useApi();
  const max = connection.history_depth_max;
  const saved = connection.history_depth_days ?? max;
  const [text, setText] = useState(String(saved));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(body: { history_paused?: boolean; history_depth_days?: number }) {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.PATCH("/api/connections/{connection_id}", {
      params: { path: { connection_id: connection.connection_id } },
      body,
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "Couldn't save the history import. Try again."));
      return;
    }
    onSaved(data);
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    const days = Number(text.trim());
    if (text.trim() === "" || !Number.isInteger(days) || days < 1 || days > max) {
      setError(historyDepthRangeError(max));
      return;
    }
    await save({ history_depth_days: days });
  }

  return (
    <div className="space-y-2" data-history-controls="">
      {connection.history_paused ? (
        <p className="text-sm text-muted-foreground">{HISTORY_PAUSED_TEXT}</p>
      ) : null}
      <div className="flex flex-wrap items-end gap-4">
        <Button
          type="button"
          variant="outline"
          disabled={busy}
          onClick={() => {
            void save({ history_paused: !connection.history_paused });
          }}
        >
          {connection.history_paused ? "Resume history import" : "Pause history import"}
        </Button>
        {max > 0 ? (
          <form
            aria-label="History depth"
            noValidate
            onSubmit={(event) => {
              void submit(event);
            }}
          >
            <Field label="History depth (days)" hint={historyDepthHint(max)}>
              {(id, hintId) => (
                <div className="flex items-center gap-2">
                  <Input
                    id={id}
                    aria-describedby={hintId}
                    aria-invalid={error === null ? undefined : true}
                    className="w-28"
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={max}
                    step={1}
                    value={text}
                    onChange={(event) => {
                      setText(event.target.value);
                    }}
                  />
                  <Button type="submit" variant="outline" disabled={busy}>
                    Save depth
                  </Button>
                </div>
              )}
            </Field>
          </form>
        ) : null}
      </div>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}
