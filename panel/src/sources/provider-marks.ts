// SPDX-License-Identifier: AGPL-3.0-only

/**
 * Provider marks (P13.03, ADR-0035): one entry per provider, the 17 sources plus GitHub, keyed by
 * the connector id. Each mark is a bundled local SVG in `./marks/` (nothing is loaded from a vendor
 * host at run time, U-05), taken by the source rule in this order; the first tier that yields a
 * vector file wins:
 *   1. the official vendor file from its brand, press or logo page, as delivered;
 *   2. the Simple Icons 16.36.0 path (CC0 path data; the trademark stays the owner's);
 *   3. the SVG the vendor serves on its own website (site header logo or SVG favicon);
 *   4. a monogram tile with the `reason` no tier yielded a vector file.
 * No mark is traced from a raster, redrawn or invented. Every mark sits on the same theme-neutral
 * `--mark-tile` (white in both themes, V-27): `tone: "mono"` marks are drawn in the `--mark-ink` token
 * (exactly black: AppLovin forbids recolouring, AppsFlyer allows black or white only); `tone: "colour"`
 * marks stay unchanged.
 * Each entry is listed in `panel/NOTICE`. Swapping a provider to a monogram (M08) is a data change.
 */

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
  /** What, if anything, differs from the file as fetched. */
  note?: string;
}

export type ProviderMarkEntry =
  | {
      kind: "mark";
      name: string;
      tier: 1 | 2 | 3;
      tone: "mono" | "colour";
      source: MarkSource;
      /** The file already carries the vendor's clear space, so it fills the whole tile. */
      clearspace?: boolean;
    }
  | { kind: "monogram"; name: string; initials: string; reason: string };

const FETCHED = "2026-11-05";
const SI_PACKAGE = "https://registry.npmjs.org/simple-icons/-/simple-icons-16.36.0.tgz";
const SI = (slug: string): MarkSource => ({
  url: SI_PACKAGE,
  fetched: FETCHED,
  note: `package/icons/${slug}.svg (CC0-1.0)`,
});

export const PROVIDER_MARKS: Readonly<Record<ProviderId, ProviderMarkEntry>> = {
  revenuecat: {
    // V-11 (P13.23): the full-colour app icon fills the tile; the bare logomark read as a cramped "RC"
    kind: "mark",
    name: "RevenueCat",
    tier: 1,
    tone: "colour",
    clearspace: true,
    source: {
      url: "https://cdn.sanity.io/images/c3qnx9b0/production/1ac3957bc41a9933193b1fd1adc3f86023be8b89-512x512.svg",
      fetched: FETCHED,
      note: "full-colour app icon from https://www.revenuecat.com/press-kit",
    },
  },
  applovin_max: {
    kind: "mark",
    name: "AppLovin MAX",
    tier: 1,
    tone: "mono",
    clearspace: true,
    source: {
      url: "https://storage.googleapis.com/applovin_assets_us/libraries/logos/company/AppLovin%20Logos.zip",
      fetched: FETCHED,
      note: "Mark/SVG/mark-applovin-light-bg-clearspace-half-width.svg from https://www.applovin.com/en/brand",
    },
  },
  appsflyer: {
    kind: "mark",
    name: "AppsFlyer",
    tier: 1,
    tone: "mono",
    source: {
      url: "https://drive.google.com/uc?export=download&id=1mcaijOPnUwaX9bW9d_B1yy91pDnzDbAK",
      fetched: FETCHED,
      note: "Buttefly symbol_black.svg from the press kit linked by the AppsFlyer newsroom",
    },
  },
  github: {
    kind: "mark",
    name: "GitHub",
    tier: 1,
    tone: "mono",
    source: {
      url: "https://brand.github.com/GitHub_Logos.zip",
      fetched: FETCHED,
      note: "SVG/GitHub_Invertocat_Black.svg from https://github.com/logos",
    },
  },
  google_play: {
    kind: "mark",
    name: "Google Play",
    tier: 2,
    tone: "mono",
    source: SI("googleplay"),
  },
  ga4: {
    kind: "mark",
    name: "GA4 (Firebase Analytics)",
    tier: 2,
    tone: "mono",
    source: SI("googleanalytics"),
  },
  bigquery_bridge: {
    kind: "mark",
    name: "Firebase raw events (BigQuery)",
    tier: 2,
    tone: "mono",
    source: SI("googlebigquery"),
  },
  admob: { kind: "mark", name: "AdMob", tier: 2, tone: "mono", source: SI("googleadmob") },
  google_ads: { kind: "mark", name: "Google Ads", tier: 2, tone: "mono", source: SI("googleads") },
  meta_ads: { kind: "mark", name: "Meta Ads", tier: 2, tone: "mono", source: SI("meta") },
  tiktok_ads: { kind: "mark", name: "TikTok Ads", tier: 2, tone: "mono", source: SI("tiktok") },
  app_store_connect: {
    kind: "mark",
    name: "App Store Connect",
    tier: 2,
    tone: "mono",
    source: SI("appstore"),
  },
  apple_ads: { kind: "mark", name: "Apple Ads", tier: 2, tone: "mono", source: SI("apple") },
  adapty: {
    kind: "mark",
    name: "Adapty",
    tier: 3,
    tone: "colour",
    source: { url: "https://adapty.io/img/favicon/favicon.svg", fetched: FETCHED },
  },
  superwall: {
    kind: "mark",
    name: "Superwall",
    tier: 3,
    tone: "colour",
    source: { url: "https://superwall.com/favicon.svg", fetched: FETCHED },
  },
  ecb_fx: {
    kind: "mark",
    name: "ECB exchange rates",
    tier: 3,
    tone: "colour",
    source: { url: "https://www.ecb.europa.eu/shared/img/logo/logo_only.svg", fetched: FETCHED },
  },
  tenjin: {
    kind: "mark",
    name: "Tenjin",
    tier: 3,
    tone: "colour",
    source: {
      url: "https://tenjin.com/",
      fetched: FETCHED,
      note: "the inline site header logo; xmlns added and the viewBox cut to the symbol (0 0 28 28), paths unchanged",
    },
  },
  adjust: {
    kind: "monogram",
    name: "Adjust",
    initials: "AD",
    reason:
      "no tier yielded a vector file: Simple Icons 16.36.0 has no Adjust icon, and adjust.com answered 403 or 429 to its brand, press, home page and favicon URLs on 2026-11-05",
  },
};

const FILES = import.meta.glob<string>("./marks/*.svg", {
  query: "?url",
  import: "default",
  eager: true,
});

/** The bundled file of a provider's mark, or undefined for a monogram. */
export function markUrl(provider: ProviderId): string | undefined {
  return FILES[`./marks/${provider}.svg`];
}
