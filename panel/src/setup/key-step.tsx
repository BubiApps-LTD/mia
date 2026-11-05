// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { CircleCheckIcon, DownloadIcon, KeyRoundIcon, TriangleAlertIcon } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import type { SetupState } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { SETUP_QUERY_KEY } from "@/api/queries";
import { KEY_LOSS_LINE } from "@/lib/key-loss";
import { StepActions } from "@/setup/step-actions";
import { ErrorText, Field } from "@/components/form";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

export const KEY_FILE_NAME = "mia_master_key";
/** The object URL lives this long after `click()`, so the browser can start the download first (ADR-0034). */
export const REVOKE_DELAY_MS = 30_000;
/** Marks "a 200 download arrived in this browser session" for one key id (ADR-0034 client gate). */
export const KEY_DOWNLOAD_SESSION_KEY = "mia.setup.key-downloaded";

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => {
    URL.revokeObjectURL(url);
  }, REVOKE_DELAY_MS);
}

function downloadedThisSession(keyId: string): boolean {
  try {
    return window.sessionStorage.getItem(KEY_DOWNLOAD_SESSION_KEY) === keyId;
  } catch {
    return false;
  }
}

function rememberDownload(keyId: string) {
  try {
    window.sessionStorage.setItem(KEY_DOWNLOAD_SESSION_KEY, keyId);
  } catch {
    // storage blocked: the gate then holds for this page view only
  }
}

function formatWhen(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

type Fetched = { ok: true; blob: Blob } | { ok: false; status: number | null; message: string };

/**
 * Step 3: the key file backup of contract B (ADR-0034). Continue needs a 200 download in this browser session
 * and the ticked checkbox, then confirms on the server; skipping is an explicit choice in an alert dialog.
 */
export function KeyStep({
  setup,
  totpEnabled,
  onNext,
}: {
  setup: SetupState;
  totpEnabled: boolean;
  onNext: () => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const key = setup.master_key;
  const [downloaded, setDownloaded] = useState(() => downloadedThisSession(key.key_id));
  const [stored, setStored] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reauthOpen, setReauthOpen] = useState(false);
  const [skipOpen, setSkipOpen] = useState(false);
  const storedId = useId();
  const continueHintId = useId();

  async function fetchKey(body?: { password?: string; totp_code?: string }): Promise<Fetched> {
    try {
      const {
        data,
        error: failure,
        response,
      } = await client.POST("/api/setup/master-key", {
        parseAs: "blob",
        ...(body === undefined ? {} : { body }),
      });
      if (data !== undefined && response.ok) return { ok: true, blob: data };
      return {
        ok: false,
        status: response.status,
        message: errorMessage(failure, "The key file could not be downloaded."),
      };
    } catch {
      // openapi-fetch rejects when the connection drops before the answer arrives
      return {
        ok: false,
        status: null,
        message: "The download did not finish: the connection dropped.",
      };
    }
  }

  function received(blob: Blob) {
    saveFile(blob, KEY_FILE_NAME);
    rememberDownload(key.key_id);
    setDownloaded(true);
    void queryClient.invalidateQueries({ queryKey: SETUP_QUERY_KEY });
  }

  async function download() {
    setError(null);
    // served before, but not to this browser session: the server asks for re-authentication
    if (key.served_at !== null && !downloaded) {
      setReauthOpen(true);
      return;
    }
    setBusy(true);
    const result = await fetchKey();
    setBusy(false);
    if (result.ok) {
      received(result.blob);
    } else if (result.status === 403) {
      setReauthOpen(true);
    } else {
      setError(result.message);
    }
  }

  async function confirm() {
    setError(null);
    setBusy(true);
    try {
      const { data, response, error: failure } = await client.POST("/api/setup/master-key/confirm");
      if (data !== undefined) {
        queryClient.setQueryData(SETUP_QUERY_KEY, data);
      } else if (response.status === 410) {
        // already closed (confirmed in another tab, or the setup finished): move on
        await queryClient.invalidateQueries({ queryKey: SETUP_QUERY_KEY });
      } else {
        setError(errorMessage(failure, "The backup could not be confirmed."));
        return;
      }
    } catch {
      setError("The backup could not be confirmed: the panel could not be reached.");
      return;
    } finally {
      setBusy(false);
    }
    onNext();
  }

  if (!key.generated) {
    return (
      <>
        <p>
          You supplied the encryption key file yourself, so MIA has nothing to download. Keep your
          copy backed up: it opens your saved source keys and your backups.
        </p>
        <StepActions>
          <Button onClick={onNext}>Continue</Button>
        </StepActions>
      </>
    );
  }

  if (!key.downloadable) {
    return (
      <>
        <p role="status" className="flex items-center gap-2">
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          {key.downloaded_at === null
            ? "The key file download closed when the setup finished. The key itself stays on this server."
            : `You confirmed the key file backup on ${formatWhen(key.downloaded_at)}.`}
        </p>
        <StepActions>
          <Button onClick={onNext}>Continue</Button>
        </StepActions>
      </>
    );
  }

  const canContinue = downloaded && stored;
  return (
    <>
      <p>
        MIA encrypts the source keys you save here with one key file that lives on this server.
        Download a copy now and keep it somewhere other than this server.
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-lg border border-border p-4 text-sm">
        <dt className="text-muted-foreground">What it protects</dt>
        <dd>Your saved source keys. Not your data.</dd>
        <dt className="text-muted-foreground">When you need it</dt>
        <dd>To restore MIA on a new server, or to move it.</dd>
      </dl>
      <p
        role="note"
        className="flex items-start gap-2 rounded-lg border border-warning/40 bg-warning-soft p-3 text-sm text-foreground"
      >
        <TriangleAlertIcon className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
        <span data-key-loss="">{KEY_LOSS_LINE}</span>
      </p>
      <div className="space-y-3 rounded-lg border border-border p-4">
        <p className="flex items-center gap-2">
          <KeyRoundIcon className="size-4" aria-hidden="true" />
          <code>{KEY_FILE_NAME}</code>
        </p>
        {downloaded ? (
          <p role="status" className="flex flex-wrap items-center gap-x-1">
            {/* R-21: MIA can't see where the browser put the file, so it doesn't claim a folder */}
            <span>
              MIA sent <code>{KEY_FILE_NAME}</code> to your browser as a download. Keep it somewhere
              safe. Didn&apos;t get it?
            </span>
            <Button
              variant="link"
              className="h-auto px-0"
              onClick={() => {
                setError(null);
                setReauthOpen(true);
              }}
            >
              Download again
            </Button>
          </p>
        ) : (
          <Button disabled={busy} onClick={() => void download()}>
            <DownloadIcon aria-hidden="true" />
            Download key file
          </Button>
        )}
        {error === null ? null : (
          <div className="space-y-2">
            <ErrorText>{error}</ErrorText>
            {downloaded ? null : (
              <Button variant="outline" disabled={busy} onClick={() => void download()}>
                Retry
              </Button>
            )}
          </div>
        )}
      </div>
      <p className="text-sm text-muted-foreground">
        Tip: save it as a file attachment in your password manager.
      </p>
      <div className="space-y-1">
        <div className="flex items-center gap-2">
          <Checkbox
            id={storedId}
            checked={stored}
            disabled={!downloaded}
            onCheckedChange={(value) => {
              setStored(value === true);
            }}
          />
          <label htmlFor={storedId}>I saved the key file somewhere other than this server</label>
        </div>
      </div>
      {/* one disabled reason, next to the disabled Continue (V-23) */}
      <StepActions>
        <Button
          disabled={!canContinue || busy}
          aria-describedby={canContinue ? undefined : continueHintId}
          onClick={() => void confirm()}
        >
          Continue
        </Button>
        {canContinue ? null : (
          <p id={continueHintId} className="text-sm text-muted-foreground">
            {downloaded
              ? "Tick the box once the file is somewhere safe."
              : "Download the key file to continue."}
          </p>
        )}
        {/* after a download there is nothing to skip (V-23) */}
        {downloaded ? null : (
          <Button
            variant="link"
            className="ml-auto"
            onClick={() => {
              setSkipOpen(true);
            }}
          >
            Skip backup…
          </Button>
        )}
      </StepActions>
      <SkipBackupDialog open={skipOpen} onOpenChange={setSkipOpen} onSkip={onNext} />
      <ReauthDialog
        open={reauthOpen}
        onOpenChange={setReauthOpen}
        totpEnabled={totpEnabled}
        fetchKey={fetchKey}
        onReceived={(blob) => {
          setError(null);
          received(blob);
        }}
      />
    </>
  );
}

function SkipBackupDialog({
  open,
  onOpenChange,
  onSkip,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSkip: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <TriangleAlertIcon className="size-4 text-warning" aria-hidden="true" />
            Continue without a backup?
          </AlertDialogTitle>
          <AlertDialogDescription>
            If this server fails, a new one can&apos;t read your saved source keys. You&apos;d have
            to enter each one again. You can still download the key file until the setup is
            finished.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onSkip}>
            Continue without a backup
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function ReauthDialog({
  open,
  onOpenChange,
  totpEnabled,
  fetchKey,
  onReceived,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  totpEnabled: boolean;
  fetchKey: (body: { password?: string; totp_code?: string }) => Promise<Fetched>;
  onReceived: (blob: Blob) => void;
}) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function close(next: boolean) {
    if (!next) {
      setPassword("");
      setCode("");
      setError(null);
    }
    onOpenChange(next);
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const body =
      password !== "" ? { password } : code.trim() !== "" ? { totp_code: code.trim() } : null;
    if (body === null) {
      setError(totpEnabled ? "Enter your password or a code." : "Enter your password.");
      return;
    }
    setBusy(true);
    const result = await fetchKey(body);
    setBusy(false);
    if (result.ok) {
      onReceived(result.blob);
      close(false);
    } else if (result.status === 403) {
      setError("That was not accepted. Check it and try again.");
    } else {
      setError(result.message);
    }
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
          <DialogHeader>
            <DialogTitle>Download key file again</DialogTitle>
            <DialogDescription>
              {totpEnabled
                ? "You've already downloaded this file. Enter your password or a code to download it again."
                : "You've already downloaded this file. Enter your password to download it again."}
            </DialogDescription>
          </DialogHeader>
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
          {totpEnabled ? (
            <Field label="Or a code from your authenticator app">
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
          ) : null}
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                close(false);
              }}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              <DownloadIcon aria-hidden="true" />
              Download key file
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
