# Judging record: panel directions and logo

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: the CEO plan of 2026-11-05 approved by the owner; two blind Claude judges, the persona ([persona](persona.md)) and a cross-family judge (Codex GPT-6.1 Sol; the Grok balance was exhausted). Judge reports, mockups (HTML and PNG) and logo sheets are raw material kept outside the repo.

Calibration for every score: 10 better than the category's best · 8 shippable · 5 mediocre · 2 harmful. Gate for a direction or a logo: mean ≥ 8, lowest dimension ≥ 6, empty defect list, with one judge from another model family (G-JUDGE).

## 1. The current panel against reference products

One Claude judge scored the panel at commit `1ff5e29` against the products the [competitor teardown](competitor-teardown.md) rates highest. Motion could not be observed from static images, so the gate was `cannot_check`; the verdict was still clear.

| Dimension | MIA (current) | Airbyte | Fivetran | PostHog |
|---|---|---|---|---|
| task-clarity | 3 | 8 | 8 | 8 |
| exits-and-states | 3 | 7 | 8 | 9 |
| hierarchy | 3 | 7 | 8 | unknown |
| consistency | 4 | 7 | 7 | unknown |
| motion | unknown | unknown | unknown | unknown |
| accessibility | 5 | 6 | 7 | unknown |
| visual-craft | 2 | 8 | 8 | unknown |

PostHog's visual dimensions are unknown because only a marketing page was available; its flow scores come from its shipped UI code.

## 2. Panel directions (mockups: Sources catalog light and dark, provider dialog, key step, home, agents)

Blind identities for the judges: X = C, Y = A, Z = B (the cross-family judge used P = B, Q = C, R = A). Cells: mean · lowest dimension · rank.

| Direction | Judge 1 (Claude) | Judge 2 (Claude, UX) | Persona | Cross-family (Codex) |
|---|---|---|---|---|
| **C Instrument** | 8.14 · 7 · 1st | 8.07 · 7 · 1st | **chose it** | 7.57 · 6 · **1st** |
| A Calm control room | 8.0 · 7 · 2nd | 7.64 · 7 · 3rd | close second | 7.14 · 6 · 3rd |
| B Warm studio | 7.0 · 5 · 3rd | 7.64 · 6 · 2nd | prettiest, "not serious" | 7.43 · 7 · 2nd |

All four evaluators put C first. Agreement: C answers "what is connected, what is broken, what do I do now" on the first screen (the Shared / Project-only legend, the "Needs your attention" list, keyboard hints, terminal blocks). Disagreement: C's ink sidebar in the light theme feels cold next to A's softer tones; B is the most polished but off-brand and hides what needs attention.

**Gate at the mockup stage:** C was `concerns` with both Claude judges (mean ≥ 8, lowest 7) and `fail` with Codex (7.57). The direction is right; the mockup is not release quality, and the gate is measured again on the real panel at the end of P13.

**Defects to close in P13 (they became acceptance criteria):**
- terminal output contrast too low on the dark code block;
- "reused by every project" suggests every project sees the data; say "assigned to the projects you choose";
- the ECB tile is missing from the catalog;
- the copied command contains a `$` prompt;
- the setup checklist contradicts the project cards (says "Connect a source" while sources are connected);
- a connected source opens a second Connect dialog instead of Manage;
- 11 px faint category labels;
- the disabled Continue has low contrast;
- status dots on cards rely on colour alone;
- the dark mockup's dialog stays light (no real dark surface).

**Grafts taken into C:** from A the grouped wizard stepper, the line "Going back doesn't delete what you saved", the reason text next to a disabled Continue, the "waiting → connected" agent state and slate neutrals; from B the "ECB · built in" tile, the example search placeholder, the empty project card, the "your agent does the math" line, the `/mcp` check step, "Download again" and the download-folder hint.

## 3. Logo (two rounds; no candidate passed the gate)

Cells: mean · lowest dimension · rank.

| Candidate | Logo judge (Claude) | Persona | Cross-family (Codex) |
|---|---|---|---|
| **C Precise monogram** (m and violet dot on an ink tile) | 5.8 · 4 · 2nd: most legible at 16 px (9), weak meaning (4) | **chose it**: "a security-grade tool like 1Password or Linear" | 6.2 · 5 · 3rd: meaning needs explaining; dark grounds need their own drawing |
| B Talk to your data (data cylinder and speech bubble) | 7.0 · 4 · **1st**: meaning reads without text, but generic (distinctiveness 4) | "a generic chat-and-DB plugin, too playful" | 7.0 · 5 · 2nd: generic; implies a built-in chat |
| A Convergence (three streams into one node) | 5.4 · 4 · 3rd: organic misreading; the edge bleeds into the ground | "I'd be mocked on Twitter" | **8.0 · 7 · 1st**: best tells "source to store" |

Three evaluators picked three different candidates; only A touched the threshold, and only with Codex. By the two-round rule the candidates went to the owner with their scores. The CEO recommended C (the target user's trust reaction, best 16 px legibility, an ink tile stands out in a crowded violet market); the owner chose **C** ([ADR-0036](../../architecture/adr/0036-logo-precise-monogram.md)). Defect carried into P13.03: one tile treatment that reads on light and dark grounds. The trademark search stays with M09.

## Built panel, round 1 (P13.16, 2026-11-05)

On the P13.15 captures (light and dark), blind, with the old panel as calibration. Gate: mean ≥ 8 and lowest dimension ≥ 6 with an empty defect list, in two judges, one from another model family.

| Judge | task-clarity | exits-and-states | hierarchy | consistency | accessibility | visual-craft | brand-fit | Mean | Gate |
|---|---|---|---|---|---|---|---|---|---|
| Claude ux-1 (product design) | 7 | 7 | 6 | 6 | 6 | 6.5 | 7.5 | 6.57 | fail (17 defects) |
| Claude ux-2 (usability) | 7 | 6 | 6 | 6 | 6 | 7 | 8 | 6.57 | fail (16 defects) |
| Codex GPT-6.1 Sol (cross-family) | 7 | 7 | 7 | 8 | 7 | 7 | 8 | 7.29 | fail (6 major, 14 minor) |

All three call it usable for a guided internal pilot and not yet an 8. The persona ("Jake") would keep setting it up the same evening. Common to all: connection versus data readiness, the connection detail page, where the agent runs, and honest completion states. The issues are in [verify-round1.md](verify-round1.md); the polish round is P13.18–P13.24, then round 2.

## Built panel, round 2 (after P13.18–P13.24)

| Judge | task-clarity | exits-and-states | hierarchy | consistency | accessibility | visual-craft | brand-fit | Mean | Gate |
|---|---|---|---|---|---|---|---|---|---|
| Claude ux-1 | 7 | 5 | 7 | 6 | 6 | 7 | 8 | 6.57 | fail (17 defects, 6 major) |
| Claude ux-2 | 7 | 5 | 7 | 6 | 6 | 7 | 8 | 6.57 | fail (14 defects, 5 major; lowest 5) |
| Codex GPT-6.1 Sol (Grok balance exhausted) | 7 | 6 | 8 | 6 | 7 | 8 | 8 | 7.14 | fail (6 major, 7 minor) |

Round 1 issues V-01…V-42: 33 fixed, 9 partly, none open or regressed. The judges' drop in exits-and-states comes from states that contradict each other across screens (Done vs project, Connections vs project, header vs feed rows, demo projects), listed as R-01…R-28 in [verify-round2.md](verify-round2.md). The judging limit of two rounds is reached; the concrete defects are fixed in P13.25–P13.28 and checked by a defect checker, and the owner decides on the gate (M25).

## Owner decision (2026-11-05)

After the two judging rounds and the defect closure (P13.25–P13.35, independent defect check: 25 closed, 11 partly, 1 deferred by design, the rest fixed in P13.31–P13.32), the owner approved the light and dark captures (M25, G-VISUAL) and waived the G-JUDGE threshold. The owner's own tour on the reset pilot server is the next measure (P11.03).

