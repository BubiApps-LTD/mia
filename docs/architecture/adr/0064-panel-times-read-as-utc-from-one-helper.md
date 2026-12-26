# ADR-0064: Panel times read as UTC from one helper; the reader's time is the hover title

> Last updated: 2026-12-23 — P24.22 · Status: Accepted (records that the P24 binding rule supersedes U-55) · Source: P24.22 ([spec](../../product/public-readiness-panel-polish-tasks.md#p2422)), the P24 binding rule "Times are UTC in one format" ([readme tasks](../../product/public-readiness-panel-readme-tasks.md)), judge defects INDIE-05, GROWTH-08, OPS-06 · Touches V-03

## Context
- U-55 of the November persona review (P13.23, [polish round 1](../../research/panel-ux-2026-11/polish-round1.md)) made the panel show dates as the reader's local time ("Nov 5, 4:50 AM") with the exact UTC time on hover (`LocalTime`, `formatDateTime`).
- The P24 binding rule says the opposite: "Times are UTC in one format (`2026-12-21 14:05 UTC`), never AM/PM." Home, Activity, the run history, open requests and the published time followed it (P24.01–P24.10), each through an exemption in the U-55 copy test, while Approvals, Sessions, tokens, Freshness and the human pages kept local time. The judge round of 2026-12-23 scored consistency 5 of 10: the same instant read two ways on two screens, and three formatters (`formatDateTime`, `nextRunText`'s clock, the setup key step's `formatWhen`) wrote it.

## Decision
- **One rule.** Every time the panel shows is UTC in one format, from `panel/src/lib/time.ts`: `utcText` ("2026-12-21 14:05 UTC", seconds on request), `utcDay` ("2026-12-21"), `utcRange` ("2026-12-21 13:48 UTC – 14:00 UTC"), `ageText` ("12 min ago", the UTC day after a week), `aheadText` ("2026-12-23 12:48 UTC (in about 48 min)"). It parses with `Date` and writes the `getUTC*` fields, so an offset is converted, not cut; an unreadable input is shown as it is.
- **The reader's time is the hover title.** `<UtcTime>` (`panel/src/components/utc-time.tsx`) renders `<time dateTime title>`; the title is `localTitle` ("Your time: 2026-12-21 17:11 GMT+3", 24 hour clock). A relative age keeps the UTC time and the reader's time in its title. `localTitle` and `zoneText` hold the panel's only `Intl.DateTimeFormat`.
- **One exception (V-03):** a source's publication zone keeps its own short name ("after 09:00 PST", `zoneText`), because the source publishes its day in that zone.
- **U-55 is superseded.** `LocalTime` and `formatDateTime` are deleted; the copy test's U-55 case and its exemption list become "one time formatter".

## Alternatives
- **Keep local time and change the rest:** rejected; MCP tools, exports, logs and the backend's audit text all carry UTC, and an operator comparing the panel with an agent's answer would convert by hand.
- **Show both on screen:** doubles every time cell and still leaves two formats to read.

## Consequences
- A time on any screen matches what `activity_list`, `connection_get` and the exports give the agent.
- Readers far from UTC convert on hover; the title says "Your time" so the hover is not mistaken for the stored value.

## Enforcement
- `panel/src/lib/time.test.ts`: Z and offset input, seconds, the year boundary, invalid input, ages from 59 s to 8 days, `localTitle` under Asia/Tokyo with "GMT+9" and no AM/PM.
- `panel/src/copy.test.ts`: every route of the demo panel rendered under TZ=Asia/Tokyo; each `<time>` shows its UTC text, UTC day, a span ending at it, or a relative age whose title holds the UTC time; no AM/PM clock and no raw ISO instant in the text.
- `panel/src/test/copy.test.ts` "has one time formatter" and the `no-restricted-syntax` selectors of `panel/eslint.config.js`: no `LocalTime`, `formatDateTime`, `toLocaleDateString`/`toLocaleTimeString`, `toLocaleString` with options or an undefined locale, or `Intl.DateTimeFormat`/`RelativeTimeFormat` outside `src/lib/time.ts`.
