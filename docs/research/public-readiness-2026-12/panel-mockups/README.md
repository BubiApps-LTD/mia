# Panel v2 mockups (static HTML)

> Last updated: 2026-12-21 — public-readiness plan · Source: the round-2 panel design (raw folder `raw/panel-v2/html/`, kept outside the repo), described in [panel-design.md](../panel-design.md)

Static HTML for the 21 panel v2 screens plus one status chip strip, as the round-2 judges scored them (panel 7.33–7.50 from three Claude personas, 8.33 from the cross-family visual judge). They are the look-and-layout reference for P24.01–P24.09 and P20.05. Where they disagree with [decisions.md](../decisions.md), a P24 task or the J-defects in [README.md](../README.md), those win.

- **Open a file** in a browser; append `#light` or `#dark` to force a theme (otherwise it follows `prefers-color-scheme`). Each file is self-contained: the token CSS and the component CSS are inlined per file (the generator wrote one `<style>` block per screen; there is no separate shared stylesheet), and marks are inline data URIs. Nothing is fetched.
- **Screen ids** and sizes: [manifest.json](manifest.json); one row per id in [panel-design.md](../panel-design.md) §1.
- **Changes from the judged files:** an SPDX header and a provenance comment, and the Apple Ads and App Store Connect marks replaced by text tiles in the same tile shape (owner decision of 2026-12-21: the Apple logo is never used). Every other vendor mark is the panel's bundled SVG from `panel/src/sources/marks/`.
- **Embedded vendor marks are pre-ADR-0057 copies** (about 17 marks as base64 data URIs, some of them the third-party redraws ADR-0057 retires; Apple sources are text tiles). They are kept as a research record and are not a source for any product surface; P23.03's registry is. Before the repository goes public, M07's checklist covers this folder (keep as a record or replace the marks with text tiles).
- **Known mockup markers.** Items labelled "PROPOSED" and designer notes are mockup annotations: each one is built or cut (J-11). The second human user in one screen is an example only; MIA has one administrator. The sidebar logo is the round-2 mark. Superseded 2026-12-21: the owner chose the nameplate (decisions.md).
- **Not here:** PNG renders, the fixture (`work/fixture.json`), the derivation and check scripts. They stay in the raw folder; [panel-design.md](../panel-design.md) §1–§2 describes them.
