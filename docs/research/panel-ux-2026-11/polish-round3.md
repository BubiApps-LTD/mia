# Polish round 3 — task specs (P13.31–P13.32)

> Last updated: 2026-11-05 — P13.16 defect closure check
> Source: independent defect-closure check of R-01…R-28 on the final captures (25 closed, 11 partly, 1 open by design, 1 new major and 18 new minors), [verify-round2.md](verify-round2.md); tasks in [TODO](../../../TODO.md) P13.

## P13.31 — Account names, first sync and the last state gaps

- A newly verified connection gets its first sync planned by the scheduler right away (`next_due` set when the credential test passes), so every screen can say "First sync at 14:05" or "Starts in a moment"; "No first sync is planned yet" no longer appears for a working key (R-06, V-01); regression test on the scheduler state and the panel copy.
- The Google Ads account name reaches every place that shows an account: Guardrails account options and limit labels ("Snap Notes Ads (123-456-7890)"), project-source rows ("Campaigns in Snap Notes Ads (123-456-7890)") and the connection page's assignment and discovery tables; those tables use plain columns (Project · Account or app · Added by) with formatted IDs, no "Part" (R-08, R-27, V-05).
- OAuth source before sign-in: the stats card says "Sign-in: needed" instead of "Key: Never expires", "Sync errors" is hidden, Test is disabled with the reason (dialog and page).
- Running state: the stats card's Last sync matches the feed rows; the Overview waiting line uses the same icon as the Sources list for "First sync running"; the header's next sync is the earliest due feed, never later than an hourly feed's next run; the Overview does not repeat the same state twice (status line and attention list).

## P13.32 — Demo names and copy leftovers

- Demo connections get display names like "Demo Studio · App Store Connect" and "RevenueCat · Habit Harbor" (`backend/mia/demo/generator.py`, `identity.py`), never raw source keys or project IDs.
- Category chips with zero sources are hidden; Projects and Connections use the same words for unassigned items ("2 campaigns aren't in a project yet").
- Guardrails: grammatical helper copy for the daily budget increase limit, the Save button aligned with its inputs, no label that repeats the sentence above it, ceiling inputs disabled with the reason while no campaign is synced.
- Settings → Security: the copy-off-the-server command uses the real key file path shown above it.
- Done: one label for the question ("Ask your agent"). Project Settings: section heading matches its fields.
- Toasts never cover the setup header or page header controls (placed below the header bar).
