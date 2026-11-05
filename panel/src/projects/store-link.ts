// SPDX-License-Identifier: AGPL-3.0-only

/**
 * Reads an App Store or Google Play app link pasted into the app dialog (P13.09). Parsed locally: the
 * panel never fetches the link (U-05). An App Store link gives the numeric App Store ID, a Google Play
 * link the package name; the bundle ID of an iOS app is not in its link and is typed by the user.
 */
export type StoreLink =
  { platform: "ios"; appleAdamId: string } | { platform: "android"; packageName: string };

const APPLE_HOSTS = new Set(["apps.apple.com", "itunes.apple.com"]);
const ADAM_ID = /\/id([1-9][0-9]{0,19})(?:[/?#]|$)/;
const PACKAGE_NAME = /^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$/;

/** The IDs in a store link, or null when the text is not an App Store or Google Play app link. */
export function parseStoreLink(text: string): StoreLink | null {
  const trimmed = text.trim();
  if (trimmed === "") return null;
  let url: URL;
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const host = url.hostname.toLowerCase();
  if (APPLE_HOSTS.has(host)) {
    const match = ADAM_ID.exec(url.pathname);
    return match?.[1] === undefined ? null : { platform: "ios", appleAdamId: match[1] };
  }
  if (host === "play.google.com" && url.pathname.replace(/\/+$/, "") === "/store/apps/details") {
    const id = url.searchParams.get("id") ?? "";
    return PACKAGE_NAME.test(id) && id.length <= 255
      ? { platform: "android", packageName: id }
      : null;
  }
  return null;
}
