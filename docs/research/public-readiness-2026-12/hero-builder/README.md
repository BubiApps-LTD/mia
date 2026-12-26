# Hero v2 builder (research prototype)

> Last updated: 2026-12-21 — public-readiness plan · Source: the round-2 hero generator (raw folder `raw/hero-v2/`, kept outside the repo), described in [hero-design.md](../hero-design.md)

The generator and checker behind the round-2 hero ("Signal flow" v2), which the judges scored 7.33 (Claude) and 8.67 / 8.50 (cross-family visual judge, real marks / permission-free). P25.03 turns it into the real `docs/assets/readme/` generator.

| File | What |
|---|---|
| [build_hero_v2.py](build_hero_v2.py) | One `COPY` dict, colours from [brand-tokens.json](../brand-tokens.json) only; writes `hero.svg`, `hero-free.svg`, `hero-mobile.svg`, `hero-mobile-free.svg` and `text-metrics.json`; refuses to build when a text run has less than 15 % width headroom (DejaVu Sans as the wide case) |
| [check_hero.py](check_hero.py) | The rules of [hero-design.md](../hero-design.md) §8: size ≤ 120 KB, no script or external reference, colours from the token set, 18 s loop with no delay, at most two moving things, minimum type sizes, text headroom, no agency-style initialism |

Run from the repository root, writing to a scratch folder (the output carries vendor marks and is not committed):

```sh
python3 -I docs/research/public-readiness-2026-12/hero-builder/build_hero_v2.py . <out> [<logo_dir>]
python3 -I docs/research/public-readiness-2026-12/hero-builder/check_hero.py . <out>
```

Changes from the judged files: SPDX headers; the token file is read from this pack; the logo folder is an argument (default `docs/assets/brand/`); the checker's initials test no longer spells out an agency's initials. Open gaps, kept as found so the copy matches what was judged: the logo symbols expect the round-2 insignia files (Superseded 2026-12-21: the owner chose the nameplate (decisions.md)); Apple Ads and App Store Connect still use vendor marks and must become text tiles (J-10); copy fixes J-05 to J-09 and J-39 are open. Each of these is P25.03 acceptance.
