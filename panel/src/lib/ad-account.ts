// SPDX-License-Identifier: AGPL-3.0-only

/**
 * How an ad account is named in the panel (P13.26, R-08, R-10, R-27): the name the source reported with its
 * ID in the network's own format, e.g. "Snap Notes Ads (123-456-7890)". A Google Ads customer ID is written
 * the way Google Ads shows it (3-3-4 digits); every other ID as the source reports it.
 */
export function formatAccountId(source: string, id: string): string {
  const match = source === "google_ads" ? /^(\d{3})-?(\d{3})-?(\d{4})$/.exec(id) : null;
  return match === null ? id : `${match[1] ?? ""}-${match[2] ?? ""}-${match[3] ?? ""}`;
}

/**
 * "Snap Notes Ads (123-456-7890)"; without a reported name, `fallback` (usually the connection name) with the
 * ID; without an ID, the name alone.
 */
export function accountLabel({
  source,
  id,
  name,
  fallback,
}: {
  source: string;
  id: string | null | undefined;
  name: string | null | undefined;
  fallback: string;
}): string {
  const shown = name ?? fallback;
  if (id === null || id === undefined || id === "") return shown;
  return `${shown} (${formatAccountId(source, id)})`;
}
