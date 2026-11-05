// SPDX-License-Identifier: AGPL-3.0-only

/**
 * The one sentence on what losing the encryption key costs (P13.22, V-09), shown on the wizard's key
 * step and in Settings (Security and Backups). Checked against docs/security/secrets.md (the key opens
 * only the saved source keys, the vault records) and docs/operations/backup-restore.md (a backup holds
 * the data and the encrypted records but never the key, and a restore does not need the key). Plain
 * wording per P13.28 (R-21): one read, no "sealed".
 */
export const KEY_LOSS_LINE =
  "If you lose it, your data and backups are safe, but you'll need to re-enter every source key, on this server or a new one.";

/** Where Docker Compose mounts its secrets inside the container (deploy/compose.yaml). */
const COMPOSE_SECRETS_DIR = "/run/secrets/";

/** True when the key file path is a Docker Compose secret, i.e. a path inside the container (P13.33). */
export function isContainerKeyPath(path: string): boolean {
  return path.startsWith(COMPOSE_SECRETS_DIR);
}

/**
 * The line that copies the key file shown above it (P13.32): the real path, never a placeholder; a
 * path with characters a shell would split or expand is single-quoted. A Docker Compose secret path
 * (`/run/secrets/...`) exists only inside the container, while the host file sits next to the compose
 * file (or where `MIA_MASTER_KEY_FILE` points) and belongs to the container user (P13.33), so for it
 * the line reads the file through the container over ssh instead of a `scp` of a path the host lacks.
 */
export function copyKeyCommand(path: string): string {
  const quote = (text: string) =>
    /^[\w@%+=:,./-]+$/.test(text) ? text : `'${text.replaceAll("'", "'\\''")}'`;
  const name =
    path
      .split("/")
      .filter((part) => part !== "")
      .pop() ?? "mia_master_key";
  if (isContainerKeyPath(path)) {
    return `ssh you@your-server ${quote(`docker exec mia cat ${quote(path)}`)} > ${quote(`./${name}`)}`;
  }
  return `scp ${quote(`you@your-server:${path}`)} ${quote(`./${name}`)}`;
}
