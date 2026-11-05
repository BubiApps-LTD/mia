// SPDX-License-Identifier: AGPL-3.0-only

/**
 * The label of a generated credential field: the manifest title, plus " (optional)" once for a field the
 * schema does not require. The manifests never say "(optional)" themselves (a spec check refuses it, E-05
 * and U-26), and a title that still carries it is not marked twice.
 */
export function credentialLabel(field: { title: string; required: boolean }): string {
  const title = field.title.trim();
  if (field.required || /\(optional\)\s*$/i.test(title)) return title;
  return `${title} (optional)`;
}
