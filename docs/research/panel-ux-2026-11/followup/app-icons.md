# App icons in the add-app flow (O-03 follow-up)

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: MIA code and docs at the line numbers below; official Apple and Google API documentation (URLs below, fetched 2026-11-05); one live iTunes Lookup call made from the research machine (not from MIA) as an observation. Fetched copies are raw material kept outside the repo.
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo.

This is research only. No code was changed. "Observed" means one live call made from the research machine. "Unknown" means the official docs say nothing on the point.

## 0. Summary

| Option | Icon available? | New egress hosts | ADR needed? | Pilot fit |
|---|---|---|---|---|
| **M. Monogram only** | no (drawn SVG) | none | no | ships now, no backend risk |
| **A. ASC build icon** (`GET /v1/builds/{id}/icons` or `Build.iconAssetToken`) | yes, documented | image host of `ImageAsset.templateUrl`: **unknown in the docs**; if it is `*.mzstatic.com` (unconfirmed), that host must be added | no ADR by precedent, but a connector doc update + live check (see §4) | good for Kashbok and VPN Atlantica (iOS); needs an ASC connection |
| **B. iTunes Lookup API** (public, no key) | yes (`artworkUrl512` observed; docs only name `artworkUrl60/100`) | `itunes.apple.com` is **already allowed** by ASC's `*.apple.com`; `is1-ssl.mzstatic.com` (observed) is not | **yes** if it runs without a connection (a new network path outside any connection); terms restrict use | works before any source is connected, but has terms risk |
| **C. Play `edits.images.list` (imageType `icon`)** | yes, documented | `Image.url` host **unknown in the docs** | no new scope; host addition = connector doc update + live check | works for all three pilot Android apps, but needs an edit (a POST) and maybe an extra permission |

**Recommendation for the internal pilot: monogram only (M).** Ship the icon pipeline after the pilot as A + C, from the connections the owner already has. Keep B out, or add it only by an ADR (see §6).

## 1. App Store Connect: does the pinned API expose an icon?

**MIA pins:** `api_version: v1` (`backend/mia/connectors/app_store_connect/connector.yaml:10`, `API_VERSION = "v1"` at `backend/mia/connectors/app_store_connect/connector.py:120`).

- **`App` resource:** no icon. Its attributes are `bundleId, name, primaryLocale, sku, contentRightsDeclaration, isOrEverWasMadeForKids, subscriptionStatusUrl*, accessibilityUrl, streamlinedPurchasingEnabled`. Source: https://developer.apple.com/documentation/appstoreconnectapi/app/attributes-data.dictionary. MIA asks only for `name,bundleId,sku,primaryLocale` (`connector.py:605-607`).
- **`AppInfo` resource:** no icon. It has age ratings and state only. Source: https://developer.apple.com/documentation/appstoreconnectapi/appinfo/attributes-data.dictionary
- **`Build.iconAssetToken`** (type `ImageAsset`): "The icon of the uploaded build". It has been there since API 1.0. Source: https://developer.apple.com/documentation/appstoreconnectapi/build/attributes-data.dictionary
- **`GET /v1/builds/{id}/icons`**: "List all the icons for various platforms delivered with a build". It returns `BuildIcon`, "a PNG icon image extracted from a build, used for display in App Store Connect and TestFlight", with `iconAsset` (ImageAsset), `iconType` (`APP_STORE`, `MESSAGES_APP_STORE`, `WATCH_APP_STORE`, `TV_OS_HOME_SCREEN`, `TV_OS_TOP_SHELF`, `ALTERNATE_EXPERIMENT`), `masked` and `name`. Sources: https://developer.apple.com/documentation/appstoreconnectapi/get-v1-builds-_id_-icons, https://developer.apple.com/documentation/appstoreconnectapi/buildicon, https://developer.apple.com/documentation/appstoreconnectapi/iconassettype. Both are under the `/v1` path MIA pins, so T-08 needs no version change.
- **`ImageAsset`** = `templateUrl` (string), `width`, `height`. The docs describe none of the three fields. The **template placeholders and the host that serves the image are unknown** from the docs. Source: https://developer.apple.com/documentation/appstoreconnectapi/imageasset. Store artwork from the public API comes from `is1-ssl.mzstatic.com` (observed, §2). Whether the ASC `templateUrl` uses the same host is **unknown** until the live check (§4).
- **What MIA does today:** the builds pull (`connector.py:917-930`) does not limit `fields[builds]`. `build_rows` (`backend/mia/connectors/app_store_connect/config.py:268-293`) keeps no icon field. The fake API has no icon data either: the only "icon" hits in `backend/mia/connectors/app_store_connect/fake.py:41,230-234` are product-page experiment names. **Unknown:** whether the real answer already carries `iconAssetToken`. The account fixtures stay on the owner's machine (`docs/connectors/revenuecat.md:34` describes that pattern), so this could not be checked here.
- **Role:** builds need the App Manager role (`connector.yaml` builds caveat, around line 259-275). The role the `/icons` endpoint needs is **unknown** (not stated on its page).
- **Limit:** a build icon needs at least one uploaded build. An app record with no build has no icon. Discovery (`connector.py:1018-1028`) lists apps by name and bundle ID only.

## 2. iTunes Search / Lookup API

- **Official docs:** https://performance-partners.apple.com/search-api (current) and https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/index.html with https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/LookupExamples.html (archive, updated 2017-09-19).
  - Lookup by iTunes ID (`/lookup?id=`) is documented. **Lookup by `bundleId` is not in the docs** (it works: observed, see below).
  - The docs show `artworkUrl60` and `artworkUrl100` in their sample. **`artworkUrl512` is not documented.** The sample host is an old `a1.itunes.apple.com`, and `mzstatic.com` is not mentioned.
  - Rate: "limited to approximately 20 calls per minute (subject to change)" (performance-partners page).
- **Terms (same pages, "Legal"):** developers "may use promotional content in the API, including … App icons only to promote store content and not for entertainment purposes". The Promo Content must be "(i) placed only on pages that promote the content … (ii) proximate to a 'Download on App Store' badge … (vi) not used to promote any other goods or services". A private admin panel that shows an icon as an app label does not clearly fit "promote store content". **This is a terms risk for MIA**, even for the owner's own apps, because the icon then comes through the API under these terms. A lawyer's reading is unknown and not given here.
- **Observed (2026-11-05, research machine, files `raw/followup-4/itunes_lookup_*.json`):** `https://itunes.apple.com/lookup?id=284882215&country=us` and `…?bundleId=com.facebook.Facebook&country=us` both return `resultCount 1`, with `artworkUrl512` = `https://is1-ssl.mzstatic.com/image/thumb/…/512x512bb.jpg`. The response `content-type` is `text/javascript; charset=utf-8`, not JSON, so a JSON media-type check would need to accept it, and `cache-control` is `max-age=48840`.
- **Country:** results are per storefront (`country`, default US). An app missing from the US storefront needs the right country. For a Japan-only app (Simple Kashbok, bundle `com.example.simplekashbok.jp`, `docs/product/pilot-apps.md`) a US lookup may return 0 results. This was not tested.

## 3. Google Play: `edits.images` with MIA's scopes

- **MIA pins:** `api_version: v3` (`backend/mia/connectors/google_play/connector.yaml:9`). Publisher base URL: `connector.py:105-108`. Scopes: `devstorage.read_only`, `playdeveloperreporting`, `androidpublisher` (`backend/mia/connectors/google_play/token.py:28-33`).
- **`edits.images.list`:** `GET androidpublisher/v3/applications/{packageName}/edits/{editId}/listings/{language}/{imageType}`, scope `https://www.googleapis.com/auth/androidpublisher`, `imageType` enum includes `icon`. **MIA already has this scope.** Sources: https://developers.google.com/android-publisher/api-ref/rest/v3/edits.images/list and the discovery document `https://androidpublisher.googleapis.com/$discovery/rest?version=v3` (revision 20261104).
- **Needed calls:** `POST …/edits` (open an edit), `GET …/edits/{id}/details` (gives `defaultLanguage`, because `language` must be a language with a store listing), then `GET …/listings/{defaultLanguage}/icon`, then `DELETE …/edits/{id}`. MIA's releases pull already does this open/read/delete pattern (`backend/mia/connectors/google_play/connector.py:795-815`).
- **`Image`** = `id`, `sha1`, `sha256`, `url` ("A URL that will serve a preview of the image"), `aiGeneratedState`. **The host of `url` is unknown** from the docs, and so is whether it needs the bearer token.
- **Edit side effects (official):** "Each user may have only a single edit open at a time. If you create a new edit, any existing edit you may have open is invalidated … if anyone commits an edit or makes changes … through the Play Console, all other edits … are invalidated" (https://developers.google.com/android-publisher/edits). So the service account's own icon read can invalidate its own open edit, but not a human's edit. **Unknown:** whether opening an edit affects a draft a human has open in Play Console.
- **Permission:** whether "View app information" is enough to open an edit is **unconfirmed** (`connector.py:134-137`; `docs/connectors/google-play.md:33,39`). The live check skips edits as a write (`backend/mia/connectors/base/readonly.py:12-14`), so this path was never exercised on the pilot account.
- **No icon elsewhere:** the Reporting API `App` has only `name, displayName, packageName` (discovery `https://playdeveloperreporting.googleapis.com/$discovery/rest?version=v1beta1`). MIA's discovery uses it (`connector.py:855-888`). There is no official public Play lookup API comparable to iTunes Lookup (none found; scraping play.google.com is out of scope).

## 4. Egress: exact additions and whether an ADR is needed

**Rules.**
- U-05: "Every outbound HTTP request passes through the domain allowlist that the connector declares", and CIMD is "the one fetch outside a connector allowlist" (`docs/architecture/invariants.md:32`).
- T-07/T-08: HTTP only from the connector layer, with one version constant (`invariants.md:48-49`).
- S-11: all network paths are inventoried (`invariants.md:77`).
- Matching: `*.x.com` matches subdomains only, never the apex (`backend/mia/connectors/base/http.py:99-108`; `docs/connectors/framework.md:43`).
- The panel API has no Content-Security-Policy today. The only CSP is on the OAuth pages (`backend/mia/oauth/server.py:76`). The "browser never calls Apple/Google" rule is therefore enforced by design, not by a header.

**Precedent.** A connector adding a host it needs for its own source is a connector doc change, not an ADR:
- Adapty: "`api.adapty.io` joined the egress allowlist" (`docs/connectors/adapty.md:36`).
- AppLovin MAX lists its report CDN hosts (`docs/connectors/applovin-max.md:17`).
- ASC added `*.apple.com` for Analytics Reports segments, with the exact host "confirmed by the live check (SP-06)" (`app_store_connect/connector.yaml:60-64`; `docs/connectors/app-store-connect.md:43`).
- No ADR covers egress additions. ADR-0031 covers only the CIMD exception.

| Option | Exact `egress_domains` change | ADR? |
|---|---|---|
| M | none | no |
| A (ASC build icon) | `api.appstoreconnect.apple.com` (already there). Plus the `templateUrl` host. If it is an `*.apple.com` host, it is already covered. If it is `is1-ssl.mzstatic.com` (unconfirmed), add **`*.mzstatic.com`** (or the exact `isN-ssl.mzstatic.com` names the live check sees) to `app_store_connect/connector.yaml`. | No, by precedent. Update `docs/connectors/app-store-connect.md:27,43`, run a live check, and extend `egress:test`. Apple-side ownership of mzstatic.com is not stated in any doc read. |
| B (iTunes Lookup) | `itunes.apple.com` is **already matched** by ASC's `*.apple.com` (`http.py:99-108`), which today is documented only for report segments. Add **`*.mzstatic.com`** (observed `is1-ssl.mzstatic.com`). | **Yes**, in either form. (a) As part of the ASC connector, it would need a stored ASC credential to run inside a connection, which defeats "works before any source". (b) As a credential-less lookup in the add-app flow (the design-mobbin Q2 intent, `../design-mobbin.md:91-96,622,625`), it is a new outbound path started by a panel action. That is either a new `reference` connector with `auth: none` (the precedent is `backend/mia/connectors/ecb_fx/connector.yaml:3-13`) or a second U-05 exception like ADR-0031. The ADR must also settle the Promo Content terms (§2) and the leak of bundle IDs to Apple. |
| C (Play icon) | `androidpublisher.googleapis.com` (already there, `google_play/connector.yaml:47-51`). Plus the `Image.url` host (**unknown**: add the exact host the live check sees). | No, by precedent. Update `docs/connectors/google-play.md`. The edit also needs an entry in the read-only guard (`readonly.py`), which is reviewed there by rule ("a new read POST is added here, reviewed"). |

The design note says "an ADR that adds those two hosts to the App Store connector's allowlist" (`design-mobbin.md:622`). It is half right. `itunes.apple.com` needs no allowlist change, because `*.apple.com` already matches it, and that wildcard is broader than documented. The ADR is needed for the credential-less path and the terms, not for the host names.

**Note to record.** ASC's `*.apple.com` already lets any `*.apple.com` host through for this connector, including `itunes.apple.com`. The SP-06 note says the exact segment host would be confirmed. Narrowing the wildcard is a separate finding, not done here.

## 5. Cache and serve: the browser never contacts Apple or Google

- **Fetch:** only in the writer/scheduler process, through the owning connector's `HttpClient` with `max_body` (for example 512 KB) and a content-type check (`image/png`, `image/jpeg`; `http.py:313-326`). Hash-check against `sha256` where Play provides it.
- **Store:** a new data-folder entry, for example `/data/icons/<project_id>/<app_id>.<png|jpg>` plus a small JSON sidecar (source, fetched_at, source URL host, sha256).
  - Today's layout is `LAYOUT = ("lake", "published", "tmp", "repos", "exports", "backups", "logs")` (`backend/mia/datadir.py:24`; `docs/architecture/overview.md:76-91`), so `icons` would be a new layout folder created `0700` by `mia init`.
  - Per project for U-09.
  - It is a cache, not raw data: not in the lake (U-04 is unaffected), regenerated on the next pull, and optionally excluded from backups.
  - Icons are not business metrics (U-01-safe), and they are not credentials (U-08).
- **Serve:** `GET /api/projects/{project_id}/apps/{app_id}/icon`, next to `addProjectApp` (`backend/mia/panel_api/projects.py:349`), behind the same session dependency (`projects.py:291`). It returns the cached bytes with `Cache-Control: private, max-age=86400`, an ETag (sha256), `X-Content-Type-Options: nosniff` and a fixed `Content-Type`. It returns **404 when there is no icon**, and the panel then draws the monogram. It never redirects to the source URL.
- **Optional hardening:** add a panel CSP with `img-src 'self' data:` so a stray remote URL can never load. None exists today (§4).
- **Never** put the remote URL in any API answer, MCP resource or the lake. The Tenjin connector already drops vendor icon URLs (`backend/mia/connectors/tenjin/reports.py:299-303`).

## 6. Recommendation

**Internal pilot: monogram only (M).**
- Draw an SVG tile with initials from the app name, a deterministic tint from the app ID, and an iOS/Android platform badge, as in the design-mobbin fallback (`design-mobbin.md:88,94`) and ux-audit N-05 (`../ux-audit.md:52`).
- Reasons:
  - It needs zero egress change and no ADR.
  - Option A's image host and option C's permission and image host are both unconfirmed on a real account.
  - The pilot has three apps, so the value of real icons is low compared with the risk.
- Build the AppIcon component so it requests `/api/projects/{id}/apps/{app_id}/icon` and falls back to the monogram on 404. That way the later step needs no panel change, and the endpoint can return 404 for every app during the pilot.

**Later (after the pilot), in this order:**
1. **A, the ASC build icon.**
   - Add an `app_icons` step to the ASC builds pull: take the newest build per app, call `GET /v1/builds/{id}/icons` with `iconType = APP_STORE`, then download the image.
   - First run a live check that records the `templateUrl` format and host, then add that exact host.
   - This is the developer's own build artwork from an authenticated API, so it carries none of the Promo Content terms of option B.
2. **C, the Play listing icon.**
   - Add it to the existing edit flow of the releases pull (one edit, so no second edit invalidates the first).
   - First confirm on the PX v4 account that "View app information" can open an edit, and record the `Image.url` host.
   - If Play refuses the edit, keep the monogram for Android.
3. **B, iTunes Lookup: only with an ADR, and probably not at all.**
   - It is the only option that works before any connection and for apps outside the owner's accounts.
   - Its terms limit icons to promoting store content, its rate limit is about 20 calls a minute, and it needs either a credential-less connector or a new U-05 exception.
   - If the owner wants "paste a link and see the icon" without a connection, open an ADR that weighs those points. Otherwise drop it.

## 7. Add-app flow that works with this path

1. **One field:** "App Store or Google Play link, bundle ID or package name". Parse locally (no network):
   - `apps.apple.com/…/id<digits>` → iOS with an App Store ID.
   - `play.google.com/store/apps/details?id=<pkg>` → Android with a package name.
   - A reverse-DNS string → ask for the platform with an iOS/Android toggle, pre-selected when the project already has a store connection of one kind.
   - This maps onto the existing `AppCreate` body (`platform`, `name`, `bundle_id`, `package_name`, `apple_adam_id`, `connection_id`; `projects.py:132-139`).
2. **Preview row:** monogram (pilot), name, platform badge and ID in mono. In the pilot, the name is typed by the user unless a connection supplies it. Then the "Add app" button.
3. **"Pick from a connected store" tab:** shown when an App Store Connect or Google Play connection exists. It lists the account's apps from the existing discovery (`POST /api/connections/{id}/discover`, `backend/mia/panel_api/sources.py:316`; ASC labels: name and bundle ID, `connector.py:1018-1028`; Play: display name and package, `google_play/connector.py:877-888`). Picking an app fills the name and ID and sends `connection_id`, so the `store_app` binding is created as well (`projects.py:10-11,351`).
   - Pilot: monograms.
   - Later: the real icon once A or C has cached it.
4. **Fallback:** "Enter details manually" expands the full form (platform, name, bundle ID or package name, App Store ID).
5. **After adding:** the app card shows the monogram. After A or C is built, the next store pull swaps in the cached icon with no user action.

## Unknowns to settle with a live check (owner's accounts, read-only where possible)

- The ASC `ImageAsset.templateUrl` placeholder format and host, and the role `/v1/builds/{id}/icons` needs.
- Whether today's real `/v1/builds` answer already carries `iconAssetToken`.
- Play: whether "View app information" can open an edit, the `Image.url` host, and whether that URL needs the bearer token.
- iTunes Lookup: storefront coverage for the Japan-only Kashbok bundle. `bundleId` and `artworkUrl512` are undocumented and could change.
