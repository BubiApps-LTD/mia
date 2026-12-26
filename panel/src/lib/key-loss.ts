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
/** The key volume `mia-keys` inside the container (P21.01); the host has no such path. */
const KEY_VOLUME_DIR = "/keys/";

/**
 * The container name on every install path: deploy/compose.yaml fixes `container_name: mia` (P20.03) and
 * the one-line `docker run` passes `--name mia`, so `docker exec mia` reaches the key on both, where a
 * `docker compose -p mia exec` finds no service on the one-liner (P21.10). The page tells an owner who
 * named the container differently to use that name.
 */
export const CONTAINER_NAME = "mia";

/** True when the key file sits on the key volume at /keys inside the container (P21.01). */
export function isKeyVolumePath(path: string): boolean {
  return path.startsWith(KEY_VOLUME_DIR);
}

/**
 * True when the key file path exists only inside the container: a Docker Compose secret (P13.33) or the
 * key volume at /keys (P21.01).
 */
export function isContainerKeyPath(path: string): boolean {
  return path.startsWith(COMPOSE_SECRETS_DIR) || path.startsWith(KEY_VOLUME_DIR);
}

/**
 * The line that copies the key file shown above it (P13.32): the real path, never a placeholder; a
 * path with characters a shell would split or expand is single-quoted. A Docker Compose secret path
 * (`/run/secrets/...`) exists only inside the container, while the host file sits next to the compose
 * file (or where `MIA_MASTER_KEY_FILE` points) and belongs to the container user (P13.33), so for it
 * the line reads the file through the container (`docker exec mia cat`, P21.10) over ssh instead of a `scp` of a path the host
 * lacks. The key is written to a fresh temporary file next to the destination and moved over it only after
 * a successful read; a failed read removes only that temporary file and still fails, so an empty file
 * never passes for a backup and an existing (even read-only) backup is never deleted (P13 review r2).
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
    const local = quote(`./${name}`);
    const read = `docker exec ${CONTAINER_NAME} cat ${quote(path)}`;
    const temp = `mktemp ${quote(`./.${name}.XXXXXX`)}`;
    return `mia_tmp=$(${temp}) && ssh you@your-server ${quote(read)} > "$mia_tmp" && mv -f "$mia_tmp" ${local} || { rm -f "$mia_tmp"; false; }`;
  }
  return `scp ${quote(`you@your-server:${path}`)} ${quote(`./${name}`)}`;
}
