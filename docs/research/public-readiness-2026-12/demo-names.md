# Demo app names: coined, then cleared against the stores and the web

> Last updated: 2026-12-22 — P22.01 · Source: App Store Search API, web search restricted to `play.google.com` and an open-web exact-phrase search, all run on 2026-12-22 · Output: `_PROJECTS` in `backend/mia/demo/identity.py`

**Why.** The three working names of the demo projects (listed in `backend/tests/fixtures/retired_demo_names.json`) each had a close real app ([demo-story.md](demo-story.md) §6 item 1), so a visual about "a bug in <app>" could be read as being about a real product. P22.01 replaces all three with coined names that no store listing or web product uses.

**Rules for a candidate.** Two English words, ASCII letters only, each word at most 12 letters, pronounceable; no vendor or client name, no "MIA", no word ADR-0057 forbids. The genre each story needs stays: a casual puzzle game (ad campaigns, seeded memory), a habit tracker (the refund story) and a recipe app with a subscription paywall (the main story). A candidate passes when no app or product has the same name or a one-edit variant (case, spacing, plural, British spelling, an "App" suffix).

**Queries per candidate.**
- **App Store:** `https://itunes.apple.com/search?term=<name>&entity=software&country=<cc>&limit=50` for every country of `COUNTRIES` (`backend/mia/demo/generator.py:88`: US, DE, TR, BR, JP). A hit is an app whose title holds both words (plural-insensitive).
- **Google Play:** web search `"<name>" site:play.google.com`.
- **Web:** web search `"<name>"` (exact phrase).

The search is a read. Nothing was filed or registered; the trademark check stays the owner's manual row M09.

## Chosen names

The test `test_demo_names_are_the_cleared_names` parses this table: the `Name` column of every `chosen` row must equal a project name in `_PROJECTS`, and each row must carry the search date and the three queries.

| Slot | Name | Search date | App Store query | Google Play query | Web query | Verdict |
|---|---|---|---|---|---|---|
| casual puzzle game | Mossy Riddle | 2026-12-22 | `term=Mossy Riddle&entity=software`, US DE TR BR JP | `"Mossy Riddle" site:play.google.com` | `"Mossy Riddle"` | chosen |
| habit tracker | Cedar Ritual | 2026-12-22 | `term=Cedar Ritual&entity=software`, US DE TR BR JP | `"Cedar Ritual" site:play.google.com` | `"Cedar Ritual"` | chosen |
| recipe app | Saffron Ladder | 2026-12-22 | `term=Saffron Ladder&entity=software`, US DE TR BR JP | `"Saffron Ladder" site:play.google.com` | `"Saffron Ladder"` | chosen |

The slugs (`mossy-riddle`, `cedar-ritual`, `saffron-ladder`) keep the alphabetical order of the old slugs (puzzle game, habit tracker, recipe app in seed order; habit tracker first when sorted), so lists sorted by name or slug show the projects in the same order as before.

## Every candidate

All searches on 2026-12-22. "App Store" lists the nearest titles the API returned; no country other than US returned a title with both words unless noted.

| Candidate | Slot | App Store (US, DE, TR, BR, JP) | Google Play | Web (exact phrase) | Verdict |
|---|---|---|---|---|---|
| Mossy Riddle | puzzle | US 36 results, none with both words; nearest "A Year of Riddles"; 0 elsewhere | No listing; nearest "Triple Riddle: Clever words", "Riddle Storm" | No product; game-wiki "Mossy Rocks", "Mossy key" | **pass, chosen** |
| Pebble Lattice | puzzle | US 8 results, none with both words; nearest "Pebble Skip", "Crystal Lattice"; 0 elsewhere | No listing; nearest "Lattice: Number Logic" (a puzzle game, one word shared) | No product; pebble mosaic tiles, a 3D-print "Pebble Grid Mesh" | pass, alternate |
| Burrow Tiles | puzzle | US 45, none with both words; DE TR BR JP list "Coil & Burrow: Happy Snake Fun" | No listing; nearest "Burrr.io" | The board game *Burrows* names its pieces "Burrow tiles"; the itch.io puzzle "Burrowmino" | fail: a tile-laying game already uses the phrase |
| Cedar Ritual | habit | US 23 results, none with both words; nearest "Be Ceremonial"; 0 elsewhere | No listing; nearest developer "Cedars_" and an app "Ritual" | No product; cedar ceremony articles, the shop "Cedar and Myrrh" | **pass, chosen** |
| Tally Grove | habit | US 31, none with both words; nearest "Tally Marks: Counter"; 0 elsewhere | No listing; nearest "Tally Live", "THE ROYAL GROVE" | No product; place names "Tally Ho", "Tally Hollow" | pass, not chosen: its slug would sort after the other two and reorder every sorted project list |
| Hearth Tally | habit | US 43, none with both words; nearest "Tally Counter" | No listing; nearest "Final Tally" | Hearth Display sells a family organizer with habit streaks; the habit app "Tally" exists | fail: joins two habit-tracking brand words |
| Fern Tally | habit | "TallyFern" in DE TR BR JP | not searched | not searched | fail: one-edit variant (spacing) of a live app |
| Steady Kettle | habit | US 22, none with both words; nearest "kttl – Kettle Control" | No listing; "Steady Ember: Habit Tracker" in the same genre | No product; kettle shops | fail: a habit tracker named "Steady …" exists |
| Ember Ledger | habit | "Ember Ledger" exists in US TR BR JP | not searched | not searched | fail: exact App Store name |
| Ripple Almanac | habit | US 36, none with both words | No listing; "Ripple Rush" | Crypto pages ("XRP Almanach") | fail: Ripple is a company name (vendor rule) |
| Juniper Notch | habit | US 8, none with both words; nearest "Juniper Support Portal" | No listing; developer "Juniper" | No product; hiking pages | fail: Juniper is a company name (vendor rule) |
| Saffron Ladder | recipe | US 15 results, none with both words; nearest "Saffron To Go", "Ladder Association"; 0 elsewhere | No listing; nearest developer "saffron", "Rustic Hue Ladder" | No product; spice pages, knitting pattern "Saffron" | **pass, chosen** |
| Brine Orchard | recipe | US 35, none with both words; nearest "Gilcrease Orchard"; 0 elsewhere | No listing; nearest "Brine! - Brining Calculator" | No product | pass, alternate |
| Ladle Lantern | recipe | US 21, none with both words; nearest "MyLight – Flashlight & LED" | No listing; recipe apps "Ladle - Recipes and Cooking" and "Ladle Recipe Box" | No product | fail: recipe apps named "Ladle" exist in the same genre |

## Changing a name later

A later rename changes `_PROJECTS`, this table and the fixtures that hold the old name, nothing else; the names are shown to the owner at approval point 2 (M43).
