// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";
import { useLogs } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { UtcTime } from "@/components/utc-time";
import { Section } from "./shared";
import { type LogLevel, LOG_LEVELS } from "./settings-utils";

/** P24.31: `initialLevel` comes from the URL (`/settings/logs?level=ERROR`); INFO otherwise. */
export function LogsSection({ initialLevel }: { initialLevel?: LogLevel | undefined }) {
  const [level, setLevel] = useState<LogLevel>(initialLevel ?? "INFO");
  const logs = useLogs(level);
  return (
    <Section title="Logs">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Lowest level">
          {(id) => (
            <select
              id={id}
              className="h-9 rounded-md border-2 border-input bg-card px-2 text-sm"
              value={level}
              onChange={(event) => {
                setLevel(event.target.value as LogLevel);
              }}
            >
              {LOG_LEVELS.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Button variant="outline" onClick={() => void logs.refetch()}>
          Refresh
        </Button>
      </div>
      <QueryFallback query={logs} label="logs" />
      {logs.data === undefined ? null : logs.data.records.length === 0 ? (
        <p className="text-sm text-muted-foreground">No log records at this level.</p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            The newest records of the running service, newest first; it keeps the last{" "}
            {String(logs.data.capacity)} in memory. Secrets are redacted.
          </p>
          <ol aria-label="Log records" className="space-y-1 font-mono text-xs">
            {logs.data.records.map((record) => (
              <li key={record.seq} className="break-words whitespace-pre-wrap">
                <UtcTime value={record.time} seconds /> {record.level} {record.logger}:{" "}
                {record.message}
              </li>
            ))}
          </ol>
        </>
      )}
    </Section>
  );
}
