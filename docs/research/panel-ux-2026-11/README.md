# Panel UX round research (2026-11)

> Last updated: 2026-11-05 — P13 registration (panel UX round)

Research behind phase P13 (Panel UX round) in [TODO](../../../TODO.md) and its decisions: [ADR-0034](../../architecture/adr/0034-master-key-backup-confirm-to-close.md) (master-key backup), [ADR-0035](../../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md) (visual language, shell, provider marks) and [ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md) (logo). The owner's items were O-01 (a real visual language, legible in both themes), O-02 (the key step), O-03 (projects and apps), O-04 (the shell), O-05 (the Sources catalog) and O-06 (no further pilot testing before this round).

Raw material (screenshots, Mobbin references, competitor captures, mockups, logo renders, fetched vendor pages, logs and scripts) stays outside the repo for copyright and size reasons; files cite it as "(raw material kept outside the repo)", by a `raw/…` path, or by a bare evidence file name such as `crop-a.png` or `scale-test-results.txt`. A cited `.png`, `.html` or `.txt` that is not in this folder is raw material, missing on purpose, not a broken link. Line numbers in the files refer to commit `1ff5e29`. The files are research input: where they disagree with an ADR, the ADR wins (table below).

## Visual reference for implementers

The approved direction C ("Instrument") exists as static mockups in the working checkout of this round, outside git: `.ceo/design/mockups/c/` (`s1-sources.html`, `s1-sources-dark.html`, `s2-provider-dialog.html`, `s3-wizard-key.html`, `s4-home.html`, `s5-agents.html` and their `.png` renders). Use them as the look-and-layout reference for P13; where they disagree with an ADR, a P13 task or [judging.md](judging.md) (defects and grafts), those win. Their provider glyphs and the logo in them are placeholders: use the P13.03 registry and logo C. The dark mockup leaves the dialog light; that is a known defect, not the target.

## Files

| File | What it holds |
|---|---|
| [competitor-teardown.md](competitor-teardown.md) | 15 products (Airbyte, Fivetran, Segment, PostHog, Supabase, n8n, Coolify, …): catalog, wizard, recovery-key, shell, agent page and approval patterns; gaps nobody closes |
| [design-mobbin.md](design-mobbin.md) | Screen-by-screen spec from 60 Mobbin references: three visual directions, tokens, components, motion, every panel screen |
| [ux-audit.md](ux-audit.md) | Heuristic audit of every route and the wizard, 22 engineering bugs, target information architecture, shell and sitemap (§4.3–§4.4) |
| [ui-stack.md](ui-stack.md) | Component kit (shadcn new-york on `radix-ui`), lucide icons, bundle estimate, brand-mapped tokens and contrast pairs (§4), provider logos (§5), gate changes (§6), type and motion (§7) |
| [copy-audit.md](copy-audit.md) | Glossary and 40 ready-to-use copy rewrites with file and line keys |
| [logo.md](logo.md) | Logo directions A, B and C, round 2, and the source of the chosen C files |
| [judging.md](judging.md) | Score tables: the current panel, the three panel directions and the logo candidates |
| [persona.md](persona.md) | The persona brief ("Jake", 32, US founder) used for the review and the verification tour |
| [persona-consolidated.md](persona-consolidated.md) | 82 persona findings deduplicated into 58 (12 high) plus 22 engineering findings; the "this round" column is a P13 acceptance input |
| [followup/rendered-contrast.md](followup/rendered-contrast.md) | Why 1 px borders fall under 3:1 at fractional scales; the token and 2 px border changes (§4) and how a rendered test catches it (§5) |
| [followup/master-key-download.md](followup/master-key-download.md) | Reproduction of the key-step failures (gate bug, false success, swallowed network error) and contract options A–D |
| [followup/provider-marks.md](followup/provider-marks.md) | Each provider's official brand terms and assets, with quotes |
| [followup/app-icons.md](followup/app-icons.md) | Where real app icons could come from (App Store Connect, iTunes Lookup, Play) and why the pilot uses monograms with an icon endpoint |
| [verify-round1.md](verify-round1.md) | P13.16 round 1 on the built panel: old-finding status (26 fixed, 24 partly, 8 open) and 42 new issues V-01…V-42 that drive P13.18–P13.24 |

## Where a decision overrides the research

| Research said | Decision |
|---|---|
| design-mobbin §1.1 and Q6: direction A "Calm control room"; Q8: self-hosted Inter | Direction C "Instrument" with grafts from A and B; system font stacks, no web font ([ADR-0035](../../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md), [judging](judging.md)) |
| ui-stack §5 and provider-marks: monograms for App Store Connect, Apple Ads, TikTok, Superwall, Adjust, Tenjin, Adapty and ECB; Simple Icons glyphs for Google and Meta | The owner chose real logos for every provider, bundled locally, with the legal risk recorded and M08/M07 widened ([ADR-0035](../../architecture/adr/0035-panel-visual-language-shell-and-provider-marks.md)) |
| ux-audit §4.4: `/projects/$id` redirects to Sources; master-key download in Settings → Security (W-03) | `/projects/$id` redirects to Overview; Settings → Security shows the key file path only, never key material ([ADR-0034](../../architecture/adr/0034-master-key-backup-confirm-to-close.md)) |
| design-mobbin Q1 and ux-audit W-04: "Copy as text" for the key | Rejected (options C and D in master-key-download) |
| logo.md round 1: adopt A | The owner chose C ([ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md)) |
| ui-stack §1 and rendered-contrast §4: token values | Adopted with the rendered-contrast changes: `--input` #64748b / #94a3b8, `--border` #bcc6d3 / #3a4964, page #f1f5f9, 2 px borders on inputs, selects, outline buttons, checkbox, radio and switch |
