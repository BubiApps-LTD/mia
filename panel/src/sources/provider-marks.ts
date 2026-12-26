// SPDX-License-Identifier: AGPL-3.0-only

import MARK_FILES from "virtual:source-mark-files";

import FLAG from "./source-marks.json";

/**
 * Source marks (P23.03, ADR-0057; amends ADR-0035): one entry per provider, the 17 sources plus GitHub,
 * keyed by the connector id. Each source is either the vendor's own file, bundled locally in `./marks/`
 * (nothing is loaded from a vendor host at run time, U-05) and kept byte for byte as delivered, in its
 * official colours and static, or a text tile in the same tile shape. The source order:
 *   1. the vendor's own file from its brand, press or logo page, as delivered;
 *   2. the SVG the vendor serves on its own domain, as served;
 *   3. otherwise a text tile with the `reason`.
 * Third-party redraws (Simple Icons) and recolouring (the former `--mark-ink` mask) are gone. Apple
 * licenses no logo for this use, so App Store Connect and Apple Ads are always text tiles. A vendor with
 * a black and a white file shows the black one on the theme-neutral tile.
 *
 * One flag, `docs/assets/brand/source-marks.json` (copied byte for byte to `./source-marks.json`, held
 * by site:check), switches every source to a text tile: `{"mode": "text"}`. In text mode `markUrl`
 * returns nothing for every provider and the build bundles no file from `./marks/`. Each entry is
 * listed in `panel/NOTICE`.
 */

export type SourceMarksMode = "logos" | "text";

/** The checked-in flag; no surface decides on its own. */
export const SOURCE_MARKS_MODE: SourceMarksMode = FLAG.mode === "text" ? "text" : "logos";

export type ProviderId =
  | "adapty"
  | "adjust"
  | "admob"
  | "app_store_connect"
  | "apple_ads"
  | "applovin_max"
  | "appsflyer"
  | "bigquery_bridge"
  | "ecb_fx"
  | "ga4"
  | "github"
  | "google_ads"
  | "google_play"
  | "meta_ads"
  | "revenuecat"
  | "superwall"
  | "tenjin"
  | "tiktok_ads";

export interface MarkSource {
  /** Where the file came from. */
  url: string;
  /** The day it was fetched (ISO date). */
  fetched: string;
  /** Where the URL was found, or which file of an archive it is. */
  note?: string;
}

export type ProviderMarkEntry =
  | {
      kind: "vendor";
      name: string;
      /** The text tile's short form, used when the flag says text. */
      short: string;
      /** The delivered file in `./marks/`. */
      file: string;
      variant: "colour" | "black" | "white";
      source: MarkSource;
      /** The file is an app icon or already carries its clear space, so it is shown at 28 px (under MIA's 32 px mark). */
      fill?: boolean;
    }
  | { kind: "text"; name: string; short: string; reason: string };

const NOV = "2026-11-05";
const DEC = "2026-12-23";
const GSTATIC = "https://www.gstatic.com/images/branding/productlogos";
const APPLE = "Apple permits no use of its logos or icons without an express written licence";

export const PROVIDER_MARKS: Readonly<Record<ProviderId, ProviderMarkEntry>> = {
  revenuecat: {
    kind: "vendor",
    name: "RevenueCat",
    short: "RC",
    file: "revenuecat.svg",
    variant: "black",
    source: {
      url: "https://cdn.sanity.io/images/c3qnx9b0/production/2275814dc065bb66e1d284397eb50b6147ab8c74-512x512.svg",
      fetched: DEC,
      note: "the black logomark of https://www.revenuecat.com/press-kit",
    },
  },
  applovin_max: {
    kind: "vendor",
    name: "AppLovin MAX",
    short: "AL",
    file: "applovin_max.svg",
    variant: "black",
    fill: true,
    source: {
      url: "https://storage.googleapis.com/applovin_assets_us/libraries/logos/company/AppLovin%20Logos.zip",
      fetched: NOV,
      note: "Mark/SVG/mark-applovin-light-bg-clearspace-half-width.svg from https://www.applovin.com/en/brand",
    },
  },
  appsflyer: {
    kind: "vendor",
    name: "AppsFlyer",
    short: "AF",
    file: "appsflyer.svg",
    variant: "black",
    source: {
      url: "https://drive.google.com/uc?export=download&id=1mcaijOPnUwaX9bW9d_B1yy91pDnzDbAK",
      fetched: NOV,
      note: "Buttefly symbol_black.svg from the press kit linked by the AppsFlyer newsroom",
    },
  },
  github: {
    kind: "vendor",
    name: "GitHub",
    short: "GH",
    file: "github.svg",
    variant: "black",
    source: {
      url: "https://brand.github.com/GitHub_Logos.zip",
      fetched: NOV,
      note: "SVG/GitHub_Invertocat_Black.svg from https://github.com/logos",
    },
  },
  google_play: {
    kind: "vendor",
    name: "Google Play",
    short: "GP",
    file: "google_play.svg",
    variant: "colour",
    source: {
      url: `${GSTATIC}/play_prism/v9/192px.svg`,
      fetched: DEC,
      note: "the Google Play icon Google serves on its own product-logo path",
    },
  },
  ga4: {
    kind: "vendor",
    name: "GA4 (Firebase Analytics)",
    short: "G4",
    file: "ga4.svg",
    variant: "colour",
    source: {
      url: `${GSTATIC}/google_analytics/v6/192px.svg`,
      fetched: DEC,
      note: "served by Google and shown on https://ads.google.com/home/",
    },
  },
  bigquery_bridge: {
    kind: "vendor",
    name: "Firebase raw events (BigQuery)",
    short: "BQ",
    file: "bigquery_bridge.svg",
    variant: "colour",
    source: {
      url: "https://services.google.com/fh/files/misc/core-products-icons.zip",
      fetched: DEC,
      note: "Unique Icons/BigQuery/SVG/BigQuery-512-color.svg from https://cloud.google.com/icons",
    },
  },
  admob: {
    kind: "vendor",
    name: "AdMob",
    short: "AM",
    file: "admob.svg",
    variant: "colour",
    source: {
      url: `${GSTATIC}/admob/v5/192px.svg`,
      fetched: DEC,
      note: "the AdMob icon Google serves on its own product-logo path",
    },
  },
  google_ads: {
    kind: "vendor",
    name: "Google Ads",
    short: "GA",
    file: "google_ads.svg",
    variant: "colour",
    source: {
      url: `${GSTATIC}/ads/v5/192px.svg`,
      fetched: DEC,
      note: "served by Google and shown on https://ads.google.com/home/",
    },
  },
  meta_ads: {
    kind: "vendor",
    name: "Meta Ads",
    short: "MA",
    file: "meta_ads.svg",
    variant: "colour",
    source: {
      url: "https://static.xx.fbcdn.net/rsrc.php/yO/r/8S6ZPxM3N1I.svg",
      fetched: DEC,
      note: "the Meta symbol served on https://www.meta.com/brand/resources/meta/company-brand/",
    },
  },
  tiktok_ads: {
    kind: "vendor",
    name: "TikTok Ads",
    short: "TT",
    file: "tiktok_ads.png",
    variant: "colour",
    fill: true,
    source: {
      url: "https://sf16-va.tiktokcdn.com/obj/eden-va2/uvzhqeh7nuhd/tt4d/logo-pack.zip",
      fetched: DEC,
      note: "TikTok Logo Pack/TikTok – Icons/TikTok_Icon_Black_Square.png from https://developers.tiktok.com/doc/getting-started-design-guidelines; the pack has the icon as .ai and PNG only",
    },
  },
  superwall: {
    kind: "vendor",
    name: "Superwall",
    short: "SW",
    file: "superwall.svg",
    variant: "colour",
    fill: true,
    source: {
      url: "https://superwall.com/brand/assets/superwall-icon.svg",
      fetched: DEC,
      note: "the icon of https://superwall.com/brand, for listings of tools that work with Superwall",
    },
  },
  adapty: {
    kind: "vendor",
    name: "Adapty",
    short: "AP",
    file: "adapty.svg",
    variant: "colour",
    source: {
      url: "https://adapty.io/img/favicon/favicon.svg",
      fetched: NOV,
      note: "the SVG favicon; adapty.io has no brand or press page (404); unchanged when re-fetched on 2026-12-23",
    },
  },
  ecb_fx: {
    kind: "vendor",
    name: "ECB exchange rates",
    short: "€",
    file: "ecb_fx.svg",
    variant: "colour",
    source: {
      url: "https://www.ecb.europa.eu/shared/img/logo/logo_only.svg",
      fetched: NOV,
      note: "the site header logo, unchanged when re-fetched on 2026-12-23",
    },
  },
  tenjin: {
    kind: "text",
    name: "Tenjin",
    short: "TJ",
    reason:
      "no file to use as delivered: tenjin.com has no brand or press page (404 on 2026-12-23) and serves its logo only inline in the page header and as an .ico favicon",
  },
  adjust: {
    kind: "text",
    name: "Adjust",
    short: "AD",
    reason:
      "no file found: adjust.com answered 403 or 429 to its brand, press, home page and favicon URLs on 2026-11-05 and again on 2026-12-23",
  },
  app_store_connect: { kind: "text", name: "App Store Connect", short: "AS", reason: APPLE },
  apple_ads: { kind: "text", name: "Apple Ads", short: "AA", reason: APPLE },
};

// The build's file set follows the same flag (vite.config.ts): in text mode it holds no vendor file.
const FILES: Readonly<Record<string, string>> = SOURCE_MARKS_MODE === "logos" ? MARK_FILES : {};

export type ResolvedMark =
  | { kind: "vendor"; name: string; url: string; fill: boolean }
  | { kind: "text"; name: string; short: string };

/** What a provider shows under the flag: its vendor file, or a text tile. */
export function resolveMark(provider: ProviderId): ResolvedMark {
  const entry = PROVIDER_MARKS[provider];
  const url = entry.kind === "vendor" ? FILES[entry.file] : undefined;
  if (entry.kind === "vendor" && url !== undefined) {
    return { kind: "vendor", name: entry.name, url, fill: entry.fill === true };
  }
  return { kind: "text", name: entry.name, short: entry.short };
}

/** The bundled file of a provider's mark, or undefined for a text tile. */
export function markUrl(provider: ProviderId): string | undefined {
  const mark = resolveMark(provider);
  return mark.kind === "vendor" ? mark.url : undefined;
}
