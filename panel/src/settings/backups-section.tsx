// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { TriangleAlert } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import type { BackupRequest, SettingsState } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { Field } from "@/components/form";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { KEY_LOSS_LINE } from "@/lib/key-loss";
import { UtcTime } from "@/components/utc-time";
import { EmptyState } from "@/components/states";
import { SETTINGS_QUERY_KEY, useSetupState } from "@/api/queries";
import { keyState } from "./key-state";
import { Section, Outcome } from "./shared";
import { formatBytes, useSettingsUpdate } from "./settings-utils";

export function BackupsSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const backups = state.backups;
  const [keep, setKeep] = useState(String(backups.keep));
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/backups", {
      body: { keep: Number(keep) },
    });
    if (data === undefined) setError(errorMessage(failure, "The backup setting was not saved."));
    else {
      update({ backups: data });
      setSaved("Backup setting saved.");
    }
  }

  return (
    <Section title="Backups">
      <KeyCopyNote />
      <p className="text-sm">
        Daily local backups are kept in{" "}
        <code className="font-mono break-all">{backups.directory}</code>. They sit on the same disk;
        copy them elsewhere for full recovery.
      </p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => void save(event)}>
        <Field label="Local backups to keep">
          {(id) => (
            <Input
              id={id}
              type="number"
              min={1}
              max={backups.max_keep}
              className="w-28"
              value={keep}
              onChange={(event) => {
                setKeep(event.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit">Save</Button>
      </form>
      <Outcome saved={saved} error={error} />
      <NextBackup backups={backups} />
      <BackUpNow />
      {backups.files.length === 0 ? (
        <EmptyState
          compact
          title="No local backup yet"
          ask="Ask your agent to start a backup now and tell you where it went."
          steps={["Or press Back up now above."]}
        >
          MIA backs up once a day; the first backup runs when the service starts.
        </EmptyState>
      ) : (
        <ul aria-label="Local backups" className="space-y-1 text-sm">
          {backups.files.map((file) => (
            <li key={file.name}>
              <UtcTime value={file.modified_at} /> · {formatBytes(file.size_bytes)} ·{" "}
              <span className="font-mono text-muted-foreground">{file.name}</span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

/**
 * The real schedule (P24.39): the service backs up at start, then once the newest backup is a day old,
 * checked every hour; a server started without the scheduler takes no automatic backup.
 */
function NextBackup({ backups }: { backups: SettingsState["backups"] }) {
  if (backups.schedule === "off") {
    return (
      <p className="text-sm" data-backup-schedule="off">
        Automatic backups are off on this server. Back up now still takes one.
      </p>
    );
  }
  return (
    <p className="text-sm" data-backup-schedule="daily">
      Next local backup:{" "}
      {backups.next_after === null ? (
        "within the hour"
      ) : (
        <>
          after <UtcTime value={backups.next_after} />
        </>
      )}
    </p>
  );
}

function backupOutcome(asked: BackupRequest): { saved: string | null; error: string | null } {
  const job = asked.job;
  if (job.status === "failed") return { saved: null, error: job.error ?? asked.note };
  if (job.status === "done" && job.file) return { saved: `Done: ${job.file}`, error: null };
  if (job.status === "running") return { saved: "Backup running", error: null };
  return { saved: "Backup queued", error: null };
}

/** Back up now (P24.39): the same job as the agent's backup_create, one backup per generation. */
function BackUpNow() {
  const client = useApi();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<{ saved: string | null; error: string | null }>({
    saved: null,
    error: null,
  });

  async function run() {
    setBusy(true);
    setOutcome({ saved: null, error: null });
    const { data, error: failure } = await client.POST("/api/settings/backups/run");
    setBusy(false);
    if (data === undefined) {
      setOutcome({ saved: null, error: errorMessage(failure, "The backup was not started.") });
      return;
    }
    setOutcome(backupOutcome(data));
    void queryClient.invalidateQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });
  }

  return (
    <div className="space-y-1">
      <Button type="button" variant="outline" disabled={busy} onClick={() => void run()}>
        Back up now
      </Button>
      <Outcome saved={outcome.saved} error={outcome.error} />
    </div>
  );
}

/**
 * Backups never hold the encryption key (P24.38): a neutral line once the owner's copy is confirmed or the
 * owner supplied the key, the warning with the key-loss line while no copy is confirmed (or not known yet).
 */
function KeyCopyNote() {
  const setup = useSetupState(true);
  const found = keyState(setup.data, undefined);
  if (found !== null && "at" in found) {
    return (
      <p className="text-sm" data-key-copy="confirmed">
        Backups don&apos;t include your encryption key. Your copy was confirmed{" "}
        <UtcTime value={found.at} />.
      </p>
    );
  }
  if (found?.tone === "ok") {
    // the only fine state without a confirmed copy: the owner supplied the key
    return (
      <p className="text-sm" data-key-copy="supplied">
        Backups don&apos;t include your encryption key. You supplied this key; keep your copy safe.
      </p>
    );
  }
  return (
    <Alert variant="warning" role="note">
      <TriangleAlert aria-hidden="true" />
      <AlertTitle>Backups don&apos;t include your encryption key.</AlertTitle>
      <AlertDescription>
        <p data-key-loss="">{KEY_LOSS_LINE}</p>
        <p>Keep a copy of the key file somewhere other than this server.</p>
        <Link to="/settings/security" className="font-medium text-foreground underline">
          Where&apos;s my encryption key?
        </Link>
      </AlertDescription>
    </Alert>
  );
}
