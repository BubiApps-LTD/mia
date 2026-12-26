# Logo v3: the nameplate draft the owner approved

> Last updated: 2026-12-21 — owner picked the logo colour and the square mark · Source: the round-3 logo draft of the public-readiness round, drawn from the owner's chosen concept; decision in [ADR-0057](../../../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)

On 2026-12-21 the owner looked at the two sheets below and picked **n1** (all bone: no brass in the logo) and **r2** (the `M` alone inside the double rule) for the favicon, the sidebar mark and the avatar. The files here are that pick as outlined SVGs. They are a research reference, not the shipped assets: [P23.01](../../../product/public-readiness-demo-brand-tasks.md#p2301) builds `docs/assets/brand/` with its own builder and keeps these proportions.

| File | What |
|---|---|
| [contact.png](contact.png) | The sheet the owner saw: variants n1 (all bone), n2 (inner rule in brass) and n3 (the two stops in brass) as plate, lockup, size ladder, avatar circles, social card and one-colour marks |
| [reductions.png](reductions.png) | The seven square reductions at 16, 24 and 32 px and in 20 and 40 px circles, real size and zoomed; r2 is the pick, r2i is r2 inside the avatar circle |
| [nameplate-dark.svg](nameplate-dark.svg), [nameplate-light.svg](nameplate-light.svg) | The plate for dark and light grounds |
| [lockup-dark.svg](lockup-dark.svg), [lockup-light.svg](lockup-light.svg) | The horizontal lockup (letters beside the three-line caption) |
| [mark.svg](mark.svg) | The square mark r2 on a 64-unit grid: both rules 4 units, the `M` 32 units high with 8-unit stems, so at 16 px each rule is 1 px and each stem 2 px |
| [avatar.svg](avatar.svg) | The same drawing inside the circle inscribed in the square (r2i) |
| [nameplate-ink.svg](nameplate-ink.svg), [nameplate-bone.svg](nameplate-bone.svg), [mark-ink.svg](mark-ink.svg), [mark-bone.svg](mark-bone.svg) | One-colour versions |

## Type and geometry

The letters are outlined from **Archivo** (Omnibus-Type, Copyright 2020 The Archivo Project Authors, SIL Open Font License 1.1). No file holds text or depends on a font.

| Element | Value |
|---|---|
| Letters `M.I.A` | Archivo, width 62, weight 840; two stops, none trailing; the stops are the face's own full stop |
| Caption `MOBILE INTELLIGENCE AGENT` | Archivo, width 62, weight 700; its ink edges equal the letters' width (tracking 0.122 of its cap height) |
| Square-mark `M` | Archivo's `M` redrawn as 13 straight-line points on the 64-unit grid |
| Rules | Two rules, each 5.3 % of the letters' cap height, 4.4 % apart on all four sides |
| Padding inside the inner rule | 15 % of the cap height at the sides, 13 % above and below |
| Letter spacing | 7.5 % of the cap height between a stem and a stop; 6 % between the second stop and the `A` |
| Caption | Cap height 14 % of the letters' cap height, 9.4 % below their baseline |
| Plate | 312.6 by 179.4 for a cap height of 100 (ratio 1.742) |
| Colours | Ink `#0b1220`, paper `#f6f5f0`; no brass |

## Not carried over

- The draft's social card had a second line under "Talk to your app data."; the built card has one line ([P23.01](../../../product/public-readiness-demo-brand-tasks.md#p2301)).
- The variants n2 and n3 and the reductions other than r2 exist only on the two sheets.
