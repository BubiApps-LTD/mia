// SPDX-License-Identifier: AGPL-3.0-only

import type { SettingsState } from "@/api/client";
import { CopySnippet } from "@/components/copy-snippet";
import {
  CONTAINER_NAME,
  copyKeyCommand,
  isContainerKeyPath,
  isKeyVolumePath,
  KEY_LOSS_LINE,
} from "@/lib/key-loss";
import { Section } from "./shared";

const ROTATION_TEXT: Record<SettingsState["security"]["master_key"]["rotation"], string | null> = {
  ready: null,
  rotating:
    "A rotation started and has not finished. Run the command again to finish it; credentials cannot be saved until then.",
  restart_required:
    "The key was rotated. Restart MIA so it loads the new key; credentials cannot be saved until then.",
  environment:
    "The key comes from MIA_MASTER_KEY and cannot be rotated in place. Put it in a key file first.",
};

export function MasterKeySection({ state }: { state: SettingsState }) {
  const key = state.security.master_key;
  const fromFile = key.source !== "environment" && key.path !== null;
  return (
    <Section title="Encryption key">
      <p className="text-sm">
        This encryption key protects your saved source credentials. MIA never shows it here; keep a
        copy of the key file away from this server.
      </p>
      <p className="text-sm" data-key-loss="">
        {KEY_LOSS_LINE}
      </p>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Key ID</dt>
        <dd className="font-mono">{key.key_id}</dd>
        <dt className="text-muted-foreground">Kept in</dt>
        <dd>
          {fromFile ? "A key file on this server" : "The MIA_MASTER_KEY environment variable"}
        </dd>
        {fromFile ? (
          <>
            <dt className="text-muted-foreground">Key file path</dt>
            <dd className="font-mono break-all">{key.path}</dd>
          </>
        ) : null}
      </dl>
      {fromFile && key.path !== null ? (
        <div className="space-y-1 text-sm">
          <h3 className="font-semibold">Copy key file off the server</h3>
          {isContainerKeyPath(key.path) ? (
            <p data-copy-key-line="">
              This path is inside the MIA container.{" "}
              {isKeyVolumePath(key.path) ? (
                <>
                  On the server the file lives in the Docker volume{" "}
                  <code className="font-mono">mia-keys</code>, so read it through the container.
                </>
              ) : (
                <>
                  On the server the file sits next to{" "}
                  <code className="font-mono">compose.yaml</code> (or where{" "}
                  <code className="font-mono">MIA_MASTER_KEY_FILE</code> points).
                </>
              )}{" "}
              Run this on your computer to copy it (
              <code className="font-mono">{CONTAINER_NAME}</code> is the container name; if you
              named the container differently, use that name):
            </p>
          ) : (
            <p data-copy-key-line="">Run this on your computer to copy the key file:</p>
          )}
          <CopySnippet kind="command" label="the copy command" text={copyKeyCommand(key.path)} />
          <p className="text-muted-foreground">
            Store it in a password manager or on a drive you keep safe.
          </p>
        </div>
      ) : null}
      <h3 className="font-semibold">Rotate encryption key</h3>
      <p className="text-sm">Use this if you think the key file leaked.</p>
      {ROTATION_TEXT[key.rotation] === null ? null : (
        <p className="text-sm" role="status">
          {ROTATION_TEXT[key.rotation]}
        </p>
      )}
      {key.rotate_command === null ? null : (
        <>
          <p className="text-sm">
            It protects all saved credentials with a new key. Run this command on your server, back
            up the new key, then restart MIA:
          </p>
          <CopySnippet kind="command" label="the rotate command" text={key.rotate_command} />
        </>
      )}
    </Section>
  );
}
