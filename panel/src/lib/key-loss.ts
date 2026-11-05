// SPDX-License-Identifier: AGPL-3.0-only

/**
 * The one sentence on what losing the encryption key costs (P13.22, V-09), shown on the wizard's key
 * step and in Settings (Security and Backups). Checked against docs/security/secrets.md (the key opens
 * only the saved source keys, the vault records) and docs/operations/backup-restore.md (a backup holds
 * the data and the sealed records but never the key, and a restore does not need the key).
 */
export const KEY_LOSS_LINE =
  "If you lose it, your data and your backups stay, but MIA can't open the source keys you saved, on this server or a new one: you'll have to enter each one again.";
