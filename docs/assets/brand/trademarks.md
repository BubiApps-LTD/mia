# Trademark footnote

> Last updated: 2026-12-23 — P23.03 · Source: legal research §4.2 ([legal-brand](../../research/public-readiness-2026-12/legal-brand.md#42-trademark-attribution-footer-readme-end-site-footer)), [ADR-0057](../../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)

The one canonical text. It appears verbatim at the end of `README.md` (the Trademarks section), in the site footer (`site/src/components/Footer.astro`) and in the root `NOTICE`; `infra/scripts/test_brand.py::test_source_marks_flag_and_footnote` holds every copy to it. Edit it here first, then the three copies.

- Apple's own formula covers App Store and Apple Ads; Google requires a notice naming Google LLC.
- No ™ or ® follows a product name anywhere, and "official", "certified", "partner" and "powered by" never stand next to a vendor name.
- The TikTok owner wording of the research draft ("ByteDance Ltd. or its affiliates") was not verified against a TikTok page, so TikTok sits in the respective-owners sentence.

<!-- footnote:start -->
MIA is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by any company named in this repository. Product names are used only to describe compatibility. App Store and Apple Ads are trademarks of Apple Inc., registered in the U.S. and other countries and regions. Google Ads, AdMob, Google Analytics, Google Play, Firebase, BigQuery and Gemini are trademarks of Google LLC. Meta is a trademark of Meta Platforms, Inc. Claude and Claude Code are trademarks of Anthropic, PBC. ChatGPT, Codex and OpenAI are trademarks of OpenAI. GitHub is a trademark of GitHub, Inc. RevenueCat, Adapty, Superwall, AppLovin, AppsFlyer, Adjust, Tenjin, TikTok and Cursor are trademarks of their respective owners. All other names are the property of their respective owners.
<!-- footnote:end -->
