> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: statutes and brand pages fetched 2026-12-21 (copies and `.txt` extractions in `raw/legal-brand/`, cited below as `raw/<file>:<line>`); USPTO Trademark Search API and WIPO Global Brand Database queried 2026-12-21 (`raw/uspto-*.json`, `raw/wipo-gbd-*.txt|png`); GitHub, npm, PyPI, Docker Hub and Product Hunt lookups (`raw/gh-*.json`, `raw/npm-*.json`, `raw/pypi-*.json`, `raw/dockerhub-*.json`, `raw/producthunt-mia.md`); prior repo research `docs/research/panel-ux-2026-11/followup/provider-marks.md`, `panel/NOTICE`, `docs/research/panel-ux-2026-11/ui-stack.md`; `diagnosis.md`, `brand-voice.md`. CEO finding C-07, owner items M08 and M09.

# Legal and trademark check for the launch assets (C-07)

**This is research, not legal advice.** It lists what the primary sources say and where MIA's plans touch them. Anything filed with a trademark office or sent to a vendor needs the owner, and a trademark search report from a lawyer is the right step before any filing. Writing rule for this file: following the owner's brief, it does not write the initials or the name of any real agency. Statutes that protect agency names are named by their section number. The exact statute text is in the raw files.

## 0. Answer in one screen

| Question | Answer | Owner action |
|---|---|---|
| (1) Can the brand carry intelligence-service gravity? | **Yes, within limits.** US law protects specific agency names, initials and seals, and any "colorable imitation" of them, but only where the use is "reasonably calculated to convey the impression" that the agency approved, endorsed or authorized it. Tone, restraint and a three-letter initialism do not do that. Copying seal elements, "Agency" wording or government marking systems does. | Approve the seal guardrails in §1.4 as a hard brand rule. |
| (2) Is "MIA — Mobile Intelligence Agent" safe as a name? | **Use: medium risk. Registering bare "MIA": high risk.** The US register already holds live "MIA" marks in classes 9 and 42 for generative-AI software, and an "M MIA BY MEDIAMINT" application covers AI software for measuring ad performance. In the EU, "MiA" is a registered EU trade mark in classes 9, 35 and 42. On GitHub, an AI-agent project called "MIA — Memory Intelligence Agent" has 796 stars. | M09: confirm "keep the name, always pair it with 'Mobile Intelligence Agent', do not file bare 'MIA'". TÜRKPATENT was unreachable from this machine, so search it through e-Devlet. |
| (3) Can the hero show real vendor logos? | **Mostly no without permission.** Of the 19 brands, only 3 have published terms that allow a "works with" logo, each with conditions: **RevenueCat, AppLovin and GitHub**. Cursor publishes assets with no terms. **Apple, Google (Ads, Play, Firebase/GA4, AdMob, Gemini), Meta, TikTok, OpenAI (ChatGPT, Codex) and Anthropic (Claude)** require written permission or forbid the use. Adapty, Tenjin and Adjust publish no assets or licence. AppsFlyer and Superwall need a "yes" first. | M08: approve the per-brand table (§3) and choose hero option A or B (§3.3). Optionally send the permission requests in §3.4. |
| (4) Claims | Never write "official", "certified", "partner", "powered by <vendor>", "endorsed", "approved by". Add the attribution footer in §4.2. | — |
| (5) AGPL | Two FAQ answers are ready in §5. | — |

---

## 1. Agency-style branding: what the law forbids

### 1.1 United States

| Source | What it prohibits (paraphrase; exact text in raw) | Who enforces / penalty | Relevance to MIA |
|---|---|---|---|
| **50 U.S.C. § 3513** (foreign-intelligence agency) `raw/usc50-3513.txt:69-72` | Without the Director's written permission, no person may *knowingly* use the agency's words, its initials or its seal, "or any colorable imitation of such words, initials, or seal", "in connection with any merchandise, impersonation, solicitation, or commercial activity in a manner reasonably calculated to convey the impression that such use is approved, endorsed, or authorized by" the agency. | Civil injunction sought by the Attorney General (§ 3513(b)). | **The core rule.** It has two parts, and both must be met: (a) the agency's name, initials or seal, or a colorable imitation of them, and (b) a manner calculated to suggest the agency approved or endorsed the use. "MIA" is a different word. The risk lies in stacking cues until the whole reads as an imitation: a three-letter "-IA" initialism, a circular seal, "Agency", an eagle, and blue with gold. |
| **50 U.S.C. § 3613** (signals-intelligence agency) `raw/usc50-3613.txt:70-72` | The same wording, protecting the signals agency's name, initials and seal. | Civil injunction (AG). | The same guardrails apply. Its seal is also an eagle design, so the eagle ban in §1.4 covers it. |
| **18 U.S.C. § 709** (federal investigative bureau paragraph) `raw/usc18-709.txt:78` | Knowing use of the bureau's words or initials, or a colorable imitation, in any advertisement, publication, broadcast or production, in a manner calculated to suggest the bureau approved it. Criminal. | Fine or imprisonment. | Do not use bureau or "agent" badge tropes ("Special Agent", "Bureau"). |
| **18 U.S.C. § 701** `raw/usc18-701.txt:71` | Making or printing any badge, ID card or other insignia "of the design prescribed by the head of any department or agency of the United States", "or any colorable imitation thereof". Criminal. | Fine or up to 6 months. | **No badge or ID-card artwork** in the hero, the site or merchandise, not even a fictional one that resembles a federal design. |
| **18 U.S.C. § 712** `raw/usc18-712.txt:70` | For debt collection and private police, investigation or detective services only: using "national", "Federal", "United States", "U.S." or any emblem, insignia or name to give the false impression of a US government origin. | Fine or up to 1 year. | MIA is not a detective service, so this only touches MIA through copy. Do not describe MIA as an "investigation service" with US wording. |
| **15 U.S.C. § 1052(a), (b)** (Lanham Act § 2) `raw/usc15-1052.txt:72,74` | Registration is refused for marks that "falsely suggest a connection with … institutions … or national symbols", and for marks that comprise "the flag or coat of arms or other insignia of the United States … or of any foreign nation, or any simulation thereof". | USPTO refusal. | A seal logo with national or government insignia **cannot be registered** and would be a weak, contestable logo. |
| Executive Order 10111 (the foreign-intelligence agency's seal) `raw/eo-10111.txt:30-33` | Defines the protected seal: a shield bearing a **16-point compass rose**, an **eagle's head** crest, a **circular blue background with a narrow gold edge**, a ring inscription with the agency name, and a scroll reading the country's name. | — | This is the element list to avoid in §1.4. |

### 1.2 United Kingdom

- **Trade Marks Act 1994 s. 4** (specially protected emblems) `raw/uk-tma1994-s4.txt:57-76`: no registration for marks that contain the Royal arms, the crown, Royal or national flags, or emblems protected under ss. 57-58 (Paris Convention emblems and those of international organisations).
- **Companies House sensitive words** (Annex A, updated 17 December 2026) `raw/uk-sensitive-words.txt:60-200`: "Intelligence" and "Agency" are **not** on the list. Any name that "implies a connection with a government department" still needs a letter of non-objection (`:348`). This matters only if a UK company or trading name is registered.
- **Trade Marks Act 1994 s. 11(2)(c)** `raw/uk-tma1994-s11.txt:66-67`: using another party's mark "for the purpose of identifying or referring to goods or services as those of the proprietor" is allowed if done "in accordance with honest practices in industrial or commercial matters". This is the legal basis for writing vendor names as text (§3).

### 1.3 EU, Turkey and international

- **Paris Convention Art. 6ter** `raw/paris-6ter.txt:180`: prohibits "the registration and use of trademarks which are identical to, or present a certain similarity with" state emblems, official signs and the emblems of intergovernmental organisations. All EU states and Turkey are members.
- **EU Trade Mark Regulation 2017/1001**: Art. 7(1)(h)-(i) carries 6ter into EU refusals, and Art. 14(1)(c) mirrors the UK referential-use exception. **Not verified verbatim.** EUR-Lex answered every fetch with a bot challenge (HTTP 202, `raw/eutmr-2017-1001.txt` empty), and legislation.gov.uk shows only the revoked UK copy (`raw/eutmr-art14.txt:61-73`).
- **Turkey, Law No. 6769** (Industrial Property): the text page loads its body through an iframe (`raw/tr-6769.txt`), so the article on emblems was **not read**. Unknown. A Turkish IP attorney should confirm it if the owner files at TÜRKPATENT.

### 1.4 Guardrails for a seal-style logo that references no agency (proposed hard rules)

These rules match and tighten the motif table in `brand-voice.md:265-269`.

**Never use any of these** (each is a protected seal element, government insignia, or a step toward "colorable imitation"):
1. An eagle or any bird of prey, a shield or escutcheon, a 16-point (or any) compass rose, stars, a laurel or olive wreath, crossed keys, a globe with meridians, flags, a crown, or a lion.
2. A **blue disc with a gold edge**, and a palette of national red-white-blue or blue-gold. EO 10111 names the blue background and gold edge (`raw/eo-10111.txt:33`).
3. Ring or scroll text containing "Agency", "Bureau", "Department", "Service of", "United States", "Official", "Seal of", "Est. …", a Latin motto, or any country name.
4. Badge or ID-card shapes, credential cards with a photo, or "AGENT" wordmarks styled as law-enforcement credentials (18 U.S.C. § 701).
5. Government classification banners and stamps ("TOP SECRET", "UNCLASSIFIED", "EYES ONLY"). They imitate real government marking systems, and brand-voice already bans them (`brand-voice.md:269`).
6. The initials of any real agency, and agency names in any README, site, panel or MCP text, alt text or file name.

**Allowed**, with the brand-voice limits:
- A **circular ring as a secondary emblem** (footer, social card, not the primary logo). The ring text is only MIA's own name and domain, for example "MIA · MOBILE INTELLIGENCE AGENT · GETMIA.DEV" (domain pending M02). The centre holds the MIA mark. The colours are MIA's own tokens, with no blue-and-gold pair.
- Gravity from **typography, hairline rules, grids, UTC timestamps, monospace and restraint** (`brand-voice.md:263`).
- "M·I·A" drawn as artwork. It is a different set of letters and suggests no endorsement on its own. Two practical notes: (a) do not add a second agency cue to it, such as a seal ring with "Agency" or a blue/gold disc; (b) "M.I.A." with full stops is widely read as "missing in action". The USPTO holds several live POW/MIA veterans' marks (`raw/uspto-mia.json`, e.g. reg. 6297095 "MIA REMEMBERED"), so the interpunct form in brand-voice is the better choice.
- The phrase "intelligence" in its plain business sense, as in "business intelligence" and "mobile intelligence". The UK sensitive-word list does not include it.

**Test before launch (manual):** show the logo for 2 seconds to three developers and ask, "Who made this?" If anyone names a government body, change it.

---

## 2. The name: "MIA — Mobile Intelligence Agent" (owner item M09)

### 2.1 Register searches run on 2026-12-21

| Register | Query | Result | Evidence |
|---|---|---|---|
| **USPTO** (Trademark Search API, live and dead) | word mark contains MIA | 1,635 hits. **86 live** marks containing the word MIA have class 9, 35 or 42. | `raw/uspto-mia.json` (filter script output in this round) |
| USPTO | "MOBILE INTELLIGENCE" | 13 hits, **all dead** (abandoned or cancelled) | `raw/uspto-mobile-intelligence-agent.json` |
| USPTO | "INTELLIGENCE AGENT" | 2: "ARINA ARTIFICIAL INTELLIGENCE AGENT" reg. 8112799 (class 42, AI research) and a dead descriptive filing | `raw/uspto-intelligence-agent.json` |
| **WIPO Global Brand Database** (covers EUIPO, UKIPO, DPMA, IP Australia and others) | brand name exactly "MIA", Nice 9 or 42 | 49 records. The page lazy-renders, so 35 were captured. | `raw/wipo-gbd-mia-exact-9-42.txt`, `.png`, `.url` |
| **EUIPO eSearch** directly | — | Not queried separately. The EU trade marks appear through WIPO GBD (above). | — |
| **TÜRKPATENT** | — | **Unreachable.** `www.turkpatent.gov.tr` returned an empty response (curl and headless Chromium, `raw/turkpatent-search.txt`). Searches there need e-Devlet. **Unknown.** | — |

### 2.2 Marks that matter (live, same or adjacent classes)

| Mark | Owner | Office / no. | Status | Goods/services (short) | Conflict weight |
|---|---|---|---|---|---|
| **MIA** | Mia Labs, Inc. (US) | USPTO reg. **8128862** (cl. 9), reg. **7941111** (cl. 42); also "HEY MIA" 8128911/8128912 | Registered 2026-02-03 and 2025-09-09 | Downloadable gen-AI software and SaaS for sales and customer support; "integration of generative artificial intelligence software … into third-party systems" | **High for registration** (identical word, same classes, broad AI wording). **Lower for use**: different buyers (Mia Labs sells to car dealerships per press coverage, WebSearch 2026-12-21) |
| **M MIA BY MEDIAMINT** | Vuchi Media Pvt Ltd (India) | USPTO 99554627 (cl. 35, 42), 99554629 (cl. 9) | Pending, filed 2025-12-18 | AI SaaS for "planning, buying, and selling of media, and for creating, delivering, and **measuring the performance of advertising**" | **Closest field** (ad measurement). Watch for publication and the opposition window. |
| **MIA** | CART.COM, Inc. | USPTO reg. 6913634 (cl. 42) | Registered 2022-11-29 | SaaS middleware for omni-channel product marketing and e-commerce | Medium (marketing data) |
| **OMNISEND MIA** | Omnisend UAB | USPTO 99916393 (cl. 9, 42) | Pending, filed 2026-07-01 | AI marketing automation, analytics | Low-medium (house mark leads) |
| **MIA AI** | Mia AI, Corp. | USPTO reg. 8566198 (cl. 9, 42) | Registered 2026-12-01 | AI friend for health and wellness | Low (field) |
| **MIA** | MOTORMIA INC. | USPTO 98291952 (pending); UK00004007149, AU 2451391, SG 40202411333Q (registered) | Mixed | Voice/AI assistant software for the automotive aftermarket | Low (field) |
| **MIA** | MIA HEALTH AS | NO 338793 (registered); USPTO 79438415 (pending); international registration | Mixed | Health data analysis software | Low (field) |
| **E-MIA** | ENEL S.p.A. | USPTO reg. 7636906 | Registered 2025-01-07 | Software analysing statistics and data (ESG/financial) | Low-medium |
| **MiA** | CODEANKER GmbH (DE) | **EUTM 018905591** (cl. 9, 35, 42) | Registered 2024-01-24 | A "digital employee assistant" per the company's LinkedIn (WebSearch 2026-12-21; goods list not read) | **Medium in the EU** (identical word, same classes) |
| **MIA** | Julio Andre Rondo Ortiz (DE) | **EUTM 019457921** (cl. 9, 35, 42) | Pending (WIPO GBD shows 1 December 2026) | Not read | Unknown; watch it |
| **MIA** | Mia Wealth Ltd | UK00004144181 (cl. 9, 36, 41, 42) | Registered 2025-03-28 | Wealth/finance | Low |
| MIA | United Wholesale Mortgage | USPTO 99517180 | Pending | AI mortgage assistant | Low |

The rows above come from `raw/uspto-mia.json` and `raw/wipo-gbd-mia-exact-9-42.txt`. The goods text is shortened from the records.

### 2.3 Namesakes (not registers)

- **GitHub:** `ECNU-SII/MIA` "Memory Intelligence Agent", **796 stars**, created 2026-03-28, no licence (`raw/gh-ecnu-mia.json`). It is in the same AI-agent and agent-memory space as MIA's value #1, which hurts search and LLM answers more than it creates legal risk. `mia-platform` (Italian AI-native developer platform) ships a "Mia-Platform Console MCP Server" (`raw/gh-search-mia_mcp.json`). "Mobile Intelligence Agent" has one GitHub hit: MIA itself (`raw/gh-search-_22mobile_intelligence_agent_22.json`).
- **npm:** `mia` is taken (a documentation generator, last modified 2022, `raw/npm-mia.json`). `mia-mcp`, `mia-ai` and `getmia` are free (404).
- **PyPI:** `mia` is taken (a membership-inference-attack library, `raw/pypi-mia.json`). `mia-mcp`, `mia-ai` and `getmia` are free.
- **Docker Hub:** about 4,840 repos match "mia". There is no `library/mia` (404), and `ghcr.io/bubiapps-ltd/mia` is namespaced, so there is no clash (`raw/dockerhub-mia.json`).
- **Product Hunt** (`raw/producthunt-mia.md`): **"MIA" at mia.best, "Your company's data, answered in plain language", with an MCP server, launched 2026-12-15.** It is the closest concept, but it had 1 upvote. **"mia" at gomia.ai** was launched in 2025-10 as "Your AI agent for growth, insights, and strategy" and is now "decision intelligence" (`raw/gomia-ai.txt`). There are also many consumer "Mia" AI companions.
- **Domains:** `getmia.ai` is a voice-to-text app called "Mia" (`raw/getmia-ai.txt`). `getmia.com` returned Cloudflare 522. `getmia.dev` did not resolve from here, so its registration status is unknown (M02).

### 2.4 Risk rating and recommendation (prepared for the owner to confirm M09)

| Scenario | Rating | Why |
|---|---|---|
| Use "MIA — Mobile Intelligence Agent" as the name of a free, open-source, self-hosted repo and site | **Medium** | The word is identical to live class 9/42 AI-software marks (Mia Labs in the US, CODEANKER in the EU). Confusion needs related goods and channels. MIA is free, developer-targeted mobile-growth data infrastructure, which is a different market from dealership voice AI or an HR assistant. The pending MediaMint ad-measurement application is the closest. A cease-and-desist is possible. A court loss is less likely if "Mobile Intelligence Agent" and MIA's own logo are always present. |
| File "MIA" (word only) in class 9/42 at USPTO, EUIPO or TÜRKPATENT | **High** | It is likely to be refused or opposed over Mia Labs (US) and CODEANKER (EU), and the field is crowded with "MIA" marks. |
| File a composite "MIA Mobile Intelligence Agent" plus logo | **Medium** | "Mobile Intelligence Agent" is descriptive and adds little distinctiveness. The logo carries it. Run a lawyer's knockout search first. |
| Searchability and LLM SEO | **Medium-high nuisance** | "MIA" alone returns people's names, "missing in action", Miami airport and the 796-star "Memory Intelligence Agent". Always pair the name with "Mobile Intelligence Agent" or "mobile app data", and use the repo slug/topic `mia-mcp`. |

**Proposed M09 decision for the owner to confirm:** (1) keep the name for launch; (2) write it everywhere as "MIA — Mobile Intelligence Agent" or "MIA (Mobile Intelligence Agent)", never bare "MIA" in titles or meta tags; (3) do **not** file bare "MIA"; (4) before any paid marketing or filing, order a lawyer's clearance in TR, EU and US, and search TÜRKPATENT through e-Devlet (this machine could not reach it); (5) watch USPTO 99554627/99554629 (MediaMint) and EUTM 019457921 for publication; (6) keep a fallback name list in a rename ADR draft, since ADR-0001 says a rename needs a new ADR (`docs/architecture/adr/0001-product-name-mia.md`).

---

## 3. Third-party marks in the README hero, site and panel (owner item M08)

### 3.1 Per-brand table

Legend: **Allowed (cond.)** = published terms allow a referential "works with" logo with the conditions quoted. **Ask** = the vendor's own page says permission is required, or no licence exists. **No** = forbidden for this use. The text fallback is always the product name in plain text (UK TMA s. 11(2)(c); Google "use plain text", `raw/google-product-cobranding.txt:192`), optionally in a neutral MIA monogram tile in MIA's own colours.

| Brand | Verdict for hero/site | Quote (source) | Required wording / notice | Colour, clear space, animation |
|---|---|---|---|---|
| **Apple** (App Store, App Store Connect, Apple Ads) | **No** → text | "You may not use the Apple Logo or any other Apple-owned graphic symbol, logo, or icon … except pursuant to an express written trademark license from Apple" (`raw/apple-3p.txt:54`). The App Store icon and badge are licensed only for marketing "Your applications available on the App Store" (`raw/apple-appstore-marketing.txt:391-392`). "Don't use icons, logos, graphics, or images from www.apple.com" (`:156`). No Apple Ads asset page exists (`raw/apple-ads-mktg.txt`, 404). | Word marks in a referential phrase ("works with", "for use with"), less prominent than MIA, with no endorsement (`raw/apple-3p.txt:36-41`). Footer: "App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions." (`:96`). Spell names exactly, never plural or possessive (`:80,84`). | The badge may not be modified, angled or animated (`raw/apple-appstore-marketing.txt:152`). This is moot, because no Apple artwork is used. |
| **Google Ads, AdMob, Google Analytics / GA4, Gemini** | **Ask** (Partner Marketing Hub approval) → text | "To use a Google product icon in your work, create a Partner Marketing Hub account to find assets and request permission through our approval form." (`raw/google-brand-elements.txt:267`). Compatibility: "Use plain text … 'works with,' 'is compatible with,' or 'integrates with' a Google product" and "Use product icons only when necessary … a grid of products that are compatible" (`raw/google-product-cobranding.txt:192,198`). | "Any use of the Google Brand Features must be accompanied by a notice that clearly indicates that the Google Brand Features are trademarks or distinctive brand features of Google LLC." (`raw/google-brand-terms.txt:199`). Use the trademark as an adjective, spelled exactly (`raw/google-rules.txt`). | "Don't remove, distort, or alter any element"; "Don't display any Google Brand Features as the most prominent element" (`raw/google-rules.txt`, trademark don'ts). "Never use Google's brand colors or brand fonts in your work" (`raw/google-brand-elements.txt:277`), so a MIA monogram for Google sources must not use Google's four colours. |
| **Google Play** | **No** (icon) → text | "Don't use the icon in marketing materials." (`raw/google-play-badges.txt:248`). The "Get it on Google Play" badge is for your app's listing. Press releases need review (`raw/google-play-guidelines.txt:210`). | The Google notice above. | "Do not alter the logo in any way including … adding effects to the logo (drop shadows, glows, etc)" (`raw/google-play-badges.txt:219`). |
| **Firebase** | **Ask** for README/site (the terms fit slides and blog posts) → text. **No** in the panel. | "The standard lockup logo can be used in presentation slides and blog posts. You may not use it in a product or in any manner that suggests it is endorsed by or involved in building the product." "never use Firebase branding as the most prominent element on your page" (`raw/firebase-brand.txt:117,121`). | The Google notice above. | Do not "Alter color, shape, or angles", "Rotate or flip in any direction", "Overlap or crowd the logo"; minimum height 24 px; clear space "x-height x2" (`raw/firebase-brand.txt:205-221`). |
| **Meta** (Meta Ads) | **No** → text | "All usage of the Meta logo requires approval." The logo is listed for "Partnerships or sponsorships with a formal agreement in place with Meta" (`raw/meta-company-brand.txt:96,39`). The Meta logo must not be used to represent Facebook. | Text "Meta Ads". Footer: "Meta is a trademark of Meta Platforms, Inc." | Clear space is twice the symbol height. Minimum 12 px (`raw/meta-company-brand.txt`). Moot without approval. |
| **TikTok** (TikTok Ads) | **No** → text | "You must not use TikTok logos, icons, symbols, or designs without prior written permission from TikTok." "Don't redraw, recolor, or modify them." (`raw/tiktok-dev-design.txt:56,58`). The TikTok for Business brand page returned 403 (`raw/tiktok-business-brand-h.txt`). | Text "TikTok Ads". | Do not echo TikTok's signature colours (`raw/tiktok-dev-design.txt:62`). |
| **RevenueCat** | **Allowed (cond.)** | Public press kit with SVG/PNG/EPS: "Monochrome usage is preferred"; logomark "for tight layouts or logo-only grids" (`raw/revenuecat-presskit.txt:101-112`). **No licence or prohibition text** is on the page. | No stated notice. Add it to the generic footer. | Use the delivered black or white monochrome logomark unmodified. No clear-space rule is stated, so use the 20 px-in-40 px inset from `provider-marks.md:43`. **Fix needed:** `panel/NOTICE:47` bundles the full-colour 512×512 file, which looks like the app icon (`provider-marks.md:76`). Switch to the monochrome logomark. |
| **AppLovin** (AppLovin MAX) | **Allowed (cond.)** | "By downloading or using any assets from this page, you agree to follow our Brand Guidelines." The standalone mark is for where "space is limited, or the full logo has already been prominently featured" (`raw/applovin-brand.txt:15-16`). | Text "AppLovin MAX" next to the mark. "AppLovin MAX" exists only as a wide lockup (`provider-marks.md:20`). | "Don't change the color of the logo." "Don't rotate", "distort", "outline" (`raw/applovin-brand.txt:43-48`). Clear space = mark width, or half-width when space is limited (`:26`). Use the black or white file as delivered, not `currentColor`. |
| **AppsFlyer** | **Ask** → text | The logo is used "in black or white only"; partner announcements must "refrain from using … logo without permission" (`provider-marks.md:21`, from the Nov 2026 fetch). The newsroom still links to a Brand Book and Press Kit (`raw/appsflyer-newsroom-h.txt:191-196`). The Brand Book is a JS-only Figma page and was not read. | Text "AppsFlyer". | Black or white only, no other colours (`provider-marks.md:21`). |
| **Adjust** | **Ask / unknown** → text | `adjust.com/brand/` returned **403**, `/company/press/` returned **404** (`raw/adjust-brand-h.txt`, `raw/adjust-press-h.txt`). No published assets or terms were found. | Text "Adjust". | — |
| **Tenjin** | **Ask** → text | The terms list "trademarks, service marks … logos" as Tenjin Content, owned by Tenjin, with **no licence** for third-party use (`raw/tenjin-terms.txt:69,82-84`). There is no brand page (`provider-marks.md:23`). | Text "Tenjin". | — |
| **Adapty** | **Ask** → text | `adapty.io/brand/` and `/press-kit/` both return **404** (`raw/adapty-brand-h.txt`, `raw/adapty-presskit.txt`). No assets or licence. | Text "Adapty". | — |
| **Superwall** | **Ask** → text (sources conflict) | A **new** public brand page offers SVGs and says "Use the monochrome logo … wherever several brands appear as single-color logos" and "Use the icon where brands appear as app icons only: … integration listings" (`raw/superwall-brand-h.txt:27,41`). The ToS still says "Our trademarks and trade dress may not be used in connection with any product or service without the prior written consent of Superwall" (`raw/superwall-terms.txt:64`). | Text "Superwall". | Monochrome on multi-brand rows, if consent is given. |
| **GitHub** | **Allowed (cond.)** | "Show integration: Use a permitted GitHub logo to inform others that your project integrates with GitHub." "Secondary placement: Use the permitted GitHub logos less prominently than your own" (`raw/github-logos.txt:87-92`). | No "by GitHub" or endorsement (`:95`). The footer may use GitHub's own legal line (`:78`). | "Do not modify the permitted GitHub logos, including changing the color, dimensions, or combining with other words or design elements" (`:99`). "should only appear in white, black, or in few cases grey or green" (`:58`). |
| **Anthropic / Claude / Claude Code** | **No** → text | "You may only use our trademarks as specifically permitted by us and only in materials we approve beforehand." "No alterations of our trademarks (changes to color, font, proportion, or otherwise) are permitted." (`raw/anthropic-trademark.txt:15,17`). Requests go to marketing@anthropic.com, which applies to "an existing business relationship". | Text "Claude", "Claude Code". "Do not use a trademark symbol with the trademarks." (`:22`), so write no ™ or ® after Claude. | — |
| **OpenAI / ChatGPT / Codex** | **No** → text | For integrations: "Use words rather than OpenAI logos or brand assets to explain that your plugin is available in ChatGPT. **Don't use ChatGPT screenshots, recordings or simulated interfaces in promotional materials.**" "You need separate permission from OpenAI to use OpenAI or ChatGPT logos" (`raw/openai-brand.txt:133,150`). Logos: "Don't use the logo without permission or outside OpenAI's terms." (`:61`). | "Use it in ChatGPT / Codex" as text. Avoid "powered by OpenAI", "official", "endorsed by OpenAI", "partnering with OpenAI" (`:141-146`). | "You may not alter the OpenAI trademarks in any manner, including … color or shape" (`raw/openai-brand.txt` "Trademark Usage Terms"). |
| **Cursor** | **Allowed (cond.) — weak basis** | The brand page offers downloadable assets "to represent Cursor consistently and accurately" (`raw/cursor-brand.txt:36`). **No licence or prohibition** appears on the page or in the ToS (`raw/cursor-terms.txt`, no trademark clause). | "Refer to us as Cursor. Not Cursor AI or Cursor Code." (`:44`). | No stated rules. Use the official file unmodified, as the least prominent element. |
| **Gemini** | **Ask** (Google product icon) → text | As for the Google row above. A dedicated Gemini brand page was not found (`raw/gemini-brand.txt`, 404). | The Google notice. | As for the Google row. |
| (ECB, for completeness) | **No** → "€" monogram | Already decided (`provider-marks.md:26`). | — | — |

**Tally for a public hero without permission:** real marks are defensible for 3 brands (RevenueCat, AppLovin, GitHub) and weakly for a 4th (Cursor). **The owner's request for "every data source with its real icon" and "Codex/Claude icons" cannot be met as stated without written permission from Apple, Google, Meta, TikTok, OpenAI and Anthropic.**

### 3.2 Animation rules that come from the terms (they apply to any mark used)

1. **Never animate the mark itself.** Do not rotate, flip, morph, scale-pulse, glow, outline or add drop shadows. Do not recolour, tint to MIA's palette, apply gradients or put `fill="currentColor"` on vendor files. Sources: Google Play (`:219`), AppLovin (`:43-48`), Firebase (`:205-221`), GitHub (`:99`), OpenAI terms, Anthropic (`:17`), Apple badge (`:152`).
2. **Animate around the marks:** data lines, particles, pulses on the connectors, MIA's own mark, and typed text. The vendor tile stays static, full-opacity and unmodified.
3. **Use the vendor's black file on light and white file on dark.** README `<picture>` with `prefers-color-scheme` supports this. Do not invert by CSS filter, which recolours the mark (`provider-marks.md:42`).
4. **Keep MIA the most prominent element.** Every vendor mark must be smaller than the MIA mark (Google, Firebase, GitHub, Apple, OpenAI).
5. **Keep the clear space:** AppLovin = mark width (half when limited); Firebase = x-height × 2; Google Play = icon height. Apply the largest required clear space to every tile for consistency.
6. **The agent panel must be MIA-styled**, a neutral terminal or chat card. It must not reproduce the ChatGPT or Claude interface (`raw/openai-brand.txt:133`; Anthropic trade dress). Client names appear as text: "Claude Code · Codex · Cursor · ChatGPT · any MCP client".
7. **Copyright note:** Simple Icons' CC0 covers the path data, not the trademark (`docs/research/panel-ux-2026-11/ui-stack.md:241`). A CC0 glyph is therefore not a licence to show a Google, Meta, TikTok or Apple mark.

### 3.3 Hero banner: go / no-go list

**GO** (no permission needed):
- Source names as **text chips** in MIA's typography and colours: Google Ads · Meta Ads · Apple Ads · TikTok Ads · App Store Connect · Google Play · Firebase (GA4) · AdMob · AppLovin MAX · RevenueCat · Adapty · Superwall · AppsFlyer · Adjust · Tenjin · GitHub.
- **MIA-drawn category glyphs** (ads, revenue/subscriptions, store, analytics, attribution, ad revenue, code) next to the names. They must be original drawings, not imitations of vendor shapes or colours.
- Agent side: a **MIA-styled agent card** labelled "Claude Code · Codex · Cursor · ChatGPT · any MCP client", with the question typed out and the agent's tool calls shown in MIA's own UI.
- Animated connectors and data flow, and an MIA "watching" motif in MIA's own colours.
- A small attribution line under the hero (§4.2).

**GO WITH CONDITIONS** (owner approves under M08; §3.2 rules apply):
- RevenueCat monochrome logomark, AppLovin mark (black/white file, clear space), GitHub Invertocat (black/white, less prominent). Optionally the Cursor logo, whose basis is weak.
- **Option B, mixed row:** these 3-4 marks plus text chips for the rest. **Recommendation: Option A, all text plus MIA glyphs, for launch.** A row where some vendors have logos and others don't looks inconsistent and suggests a closer relationship with the logo vendors. Logos can be added later as permissions arrive.

Decided 2026-12-21 by the owner (M08): real vendor logos, unmodified, in official colours, static, in a "works with" context, with a trademark footnote; the Apple logo is never used (Apple sources are a text tile in the same tile shape); one flag switches every surface to the permission-free variant (P23.03, [decisions.md](decisions.md)).

**NO-GO** (until written permission):
- The Apple logo, App Store icon or badge, or any Apple Ads artwork.
- The Google G, and the Google Ads, AdMob, Analytics, Play prism, Firebase flame or Gemini spark icons.
- The Meta infinity mark. The TikTok note.
- The OpenAI Blossom, ChatGPT and Codex logos. The Claude or Anthropic logos.
- AppsFlyer, Superwall, Adapty, Tenjin and Adjust marks.
- ChatGPT or Claude screenshots, recordings, or "simulated interfaces".
- Recoloured, tinted, glowing, rotating or pulsing vendor marks. Any vendor mark larger than MIA's.
- Words such as "official", "certified", "partner", "powered by", "integration partner".
- Any seal element from §1.4.

**Panel and site (pre-existing, before M07):** `panel/src/sources/marks/` holds 17 vendor SVGs, including Simple Icons glyphs for Google, Meta, TikTok and Apple and vendor favicons for Adapty, Superwall, Tenjin and ECB (`panel/NOTICE:47-64`). The NOTICE itself says each mark needs permission "or a swap to a monogram" before the repository goes public (`panel/NOTICE:43-45`). Once public, git history keeps them (`provider-marks.md:46`). Replace every "No" or "Ask" mark with a monogram before the visibility flip, or accept that they stay in history.

### 3.4 Permission requests (owner only: external authority, AGENTS.md prohibitions)

If the owner wants real icons later, send one request per vendor: Google Partner Marketing Hub approval form (covers Ads, AdMob, Analytics, Play, Firebase, Gemini; `raw/google-brand-elements.txt:267`), Meta (Brand Review through a Meta counterpart, `raw/meta-company-brand.txt:96`), TikTok (developer support), Apple (express written licence; unlikely), OpenAI (partnercomms@openai.com, `raw/openai-brand.txt:127-128`), Anthropic (marketing@anthropic.com, `raw/anthropic-trademark.txt`), AppsFlyer (partners@ / comms@, `provider-marks.md:67`), Superwall (contact on the brand page), and Adapty, Tenjin and Adjust (support or press contacts). Proposed as manual item **M08b**.

---

## 4. Claims and attribution

### 4.1 Wording to avoid in README, site, panel, MCP text and posts

| Avoid | Why | Use instead |
|---|---|---|
| "official <vendor> integration", "official MCP server for RevenueCat/Google Ads" | Implies authorization (Apple `:58`, Google don'ts, OpenAI `:143`). Some vendors ship their own MCP servers. | "reads <vendor> data through its public API" |
| "certified", "verified by <vendor>", "approved by Apple/Google" | Endorsement claim | "checked on a real account" / "checked against the API documentation" (the README already says "Docs-verified", `README.md:23`, which is fine) |
| "partner", "in partnership with", "<vendor> partner" | OpenAI and Google say so explicitly (`raw/openai-brand.txt:93-103`) | "works with", "connects to", "integrates with" (Google's own examples, `raw/google-product-cobranding.txt:192`) |
| "powered by OpenAI / Claude / ChatGPT", "built with ChatGPT" | OpenAI lists "powered by" as a don't (`:103`). MIA is not built on these models: the user's agent connects to MIA. | "use MIA from Claude Code, Codex, Cursor, ChatGPT or any MCP client" |
| "ChatGPT plugin/app" (unless listed in OpenAI's directory) | Claims a listing that does not exist | "connect ChatGPT through MCP" (verify which ChatGPT plans support custom MCP connectors before writing it; not checked here) |
| "Claude™", "Google Ads®" | Anthropic forbids the symbol (`raw/anthropic-trademark.txt:22`). Apple forbids symbols on products distributed outside the US (`raw/apple-3p.txt:94`). | Plain names plus the footer |
| Vendor names in MIA's name, repo slug or topics, e.g. "mia-revenuecat", "GA4-MIA" | Apple `:53`, Google, Meta and OpenAI all forbid vendor names inside your own name | Vendor names may appear as GitHub *topics* that describe compatibility (`revenuecat`, `google-ads`). Low risk, and referential. |
| Agency words and initials, "classified", "TOP SECRET", "agent badge" | §1 | `brand-voice.md:183` banned list |

### 4.2 Trademark attribution footer (README end; site footer)

> MIA is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by any company named in this repository. Product names are used only to describe compatibility. App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions. Google Ads, AdMob, Google Analytics, Google Play, Firebase and Gemini are trademarks of Google LLC. Meta is a trademark of Meta Platforms, Inc. TikTok is a trademark of ByteDance Ltd. or its affiliates. Claude and Claude Code are trademarks of Anthropic, PBC. ChatGPT, Codex and OpenAI are trademarks of OpenAI. GitHub is a trademark of GitHub, Inc. RevenueCat, Adapty, Superwall, AppLovin, AppsFlyer, Adjust, Tenjin and Cursor are trademarks of their respective owners. All other names are the property of their respective owners.

Notes: Apple's own formula is used verbatim (`raw/apple-3p.txt:96`). Google requires a notice naming Google LLC (`raw/google-brand-terms.txt:199`); its legal-line generator was not run. The TikTok owner wording ("ByteDance Ltd. or its affiliates") was **not verified** against a TikTok page, because the TikTok trademark and brand pages returned 404 or 403. If in doubt, drop it into the last sentence.

---

## 5. AGPL-3.0: two honest FAQ answers

**Can my company run MIA internally without publishing anything?**
Yes. Running MIA unmodified for your own team triggers no obligation: the GPL FAQ says running copies you do not convey has no conditions ([gnu.org GPL FAQ #NoDistributionRequirements](https://www.gnu.org/licenses/gpl-faq.html#NoDistributionRequirements), `raw/gpl-faq.txt:2668-2672`), and copies inside one organization are not distribution (`#InternalDistribution`, `raw/gpl-faq.txt:1815-1823`). If you *modify* MIA, AGPL section 13 requires that the people who use your modified version over the network can get its source. When those people are your own staff, giving them access is enough, and nothing is published (`raw/agpl-text.txt:504-509`).

**What does the network clause mean for me, and does connecting my agent make my code AGPL?**
The network clause applies only if you modify MIA and let people outside your organization use that modified version over a network, for example by hosting it for clients. Then you must offer those users your modified source ([#UnreleasedModsAGPL](https://www.gnu.org/licenses/gpl-faq.html#UnreleasedModsAGPL), `raw/gpl-faq.txt:1806-1814`). Your agent, your app and your scripts talk to MIA over MCP/HTTP as separate programs, and the FAQ names sockets as communication "normally used between two separate programs" ([#MereAggregation](https://www.gnu.org/licenses/gpl-faq.html#MereAggregation), `raw/gpl-faq.txt:1458-1480`), so their code stays under your own licence.

Note: `CONTRIBUTING.md:13` requires a CLA. That is a separate topic and does not change these answers for users.

---

## 6. Unknowns and what was not done

- **TÜRKPATENT:** not reachable from this machine (empty response). Turkish marks are unknown, apart from what WIPO GBD shows.
- **EUIPO eSearch** was not queried directly. EU marks come from WIPO GBD, which lazy-rendered 35 of 49 records for "MIA" in classes 9/42, so up to 14 records were not read.
- **The EUTMR article text and TR Law 6769 article** were not read verbatim (bot challenge or iframe).
- **The Mia Labs (US) business description** comes from press coverage via WebSearch, not from the register.
- **The AppsFlyer Brand Book** (Figma, JS-only) and the **TikTok Brand Hub** (login) were not read.
- **Adjust** brand terms are unknown (403/404).
- **Cursor** has no licence text. The verdict is an inference from published assets.
- **Which ChatGPT plans accept custom MCP connectors** was not checked. Verify it before writing any ChatGPT setup claim.
- No lawyer reviewed this file. No forms, sign-ups or permission e-mails were sent.
