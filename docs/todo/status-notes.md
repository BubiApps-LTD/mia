# TODO status notes

> Last updated: 2026-12-25 — final walk before approval point 2; 2026-12-25 — walkthrough and README judge round; 2026-12-25 — P25 README truth gaps; 2026-12-24 — P24.08 reopened (⏸M43); 2026-12-24 — P24.08 closed; 2026-12-24 — P24 judge round 2; 2026-12-23 — P24 judge round; 2026-12-23 — P24 budget decision; 2026-12-22 — P22 duplicates removed; 2026-12-22 — P21.13; 2026-12-22 — P21.12; 2026-12-22 — root-cause rewrites of P19.25 and P20.17, P16.30 dropped; 2026-12-22 — P21 root-cause plan; 2026-12-21 — P19.08; 2026-12-21 — P19.04; 2026-12-21 — P17.27; 2026-12-21 — P16.15; 2026-12-21 — public-readiness plan · Source: the "Next open task" cells of the [TODO.md](../../TODO.md#status-summary) status summary as they stood before the public-readiness registration of 2026-12-21

The status summary in `TODO.md` keeps one short cell per phase for the TODO budget; the longer history of a phase's cell lives here, word for word as it stood on 2026-12-21 before the cells were shortened. The task boxes in `TODO.md` and [archive.md](archive.md) stay the source of truth; these notes are a record and are not updated per task.

## P4

P4 — Connector wave 1, BLOCKED on 2026-12-21: P4.22 (⏸M23; P4.01–P4.21, P4.23–P4.26 done, phase recorded; Meta docs-verified, ADR-0033; Apple Ads checked on the owner's account in P11.19–P11.24; Google Ads and ASC checked live on 2026-11-25)

## P5

P5 — Connector wave 2, DONE on 2026-12-21: — (P5.09 skipped, ADR-0033; P5.01–P5.08, P5.10 done, phase recorded)

## P6

P6 — Connector wave 3, DONE on 2026-12-21: — (P6.09, P6.10 skipped, ADR-0033; P6.01–P6.08, P6.11, P6.12 done, phase recorded)

## P7

P7 — Link layer and automatic assignment, DONE on 2026-12-21: — (P7.01–P7.17 done, phase recorded)

## P8

P8 — GitHub integration, DONE on 2026-12-21: — (P8.01–P8.11 done, phase recorded)

## P9

P9 — Approved write engine, BLOCKED on 2026-12-21: P9.12 (⏸M26) open; P9.01–P9.11, P9.13–P9.22 done, phase recorded

## P10

P10 — Remote access, OAuth, backup, BLOCKED on 2026-12-21: P10.07 (⏸M24 public HTTPS name; P10.01–P10.06, P10.08 done, phase recorded)

## P11

P11 — Pilot, IN_PROGRESS on 2026-12-21: P11.04 ⏸M29; P11.05 ⏸M28 (reopened; Q-04, Q-06, Q-08 answered, Q-07 partly; MV-04…MV-11 open), P11.06 ⏸M26, P11.09 ⏸M11; P11.01–P11.03, P11.07, P11.08, P11.10–P11.66, P11.68–P11.73, P11.75–P11.79 done; P11.67, P11.74 skipped (folded); phase recorded (P11.75–P11.77 from review, P11.78, P11.79 from the 2026-12-17 redeploy)

## P12

P12 — Open source launch preparation, BLOCKED on 2026-12-21: P12.12 (⏸M21 waits on the first scheduled routine run; P12.09 ⏸M20 needs a person; P12.07 ⏸M12, P12.08 ⏸M02,M08, P12.10 ⏸M07,M08,M13,M14; P12.01–P12.06, P12.11, P12.13–P12.17 done, phase recorded after P12.14, after P12.15–P12.16 and after P12.17 (decision task), K2 PASS)

## P13

P13 — Panel UX round, DONE on 2026-12-21: — (P13.01–P13.35 done; G-JUDGE waived by the owner, M25 done; phase recorded)

## P14

P14 — Real-data chat readiness, DONE on 2026-12-21: — (P14.01–P14.29 done, phase recorded; P14.30 moved to P15.11)

## P15

P15 — Chat readiness leftovers, DONE on 2026-12-21: — (P15.01–P15.32 done, phase recorded)

## P16

P16 — MCP parity infrastructure and agent-first setup, IN_PROGRESS on 2026-12-22: no open task (P16.29 done: a completed older link is reported over a newer unused one and a token reveal ends its replacement links; P16.28 done: revision 0040 marks the unused pending links revision 0039 left as elicited; P16.26, P16.27 done: phase review deferred findings; P16.04–P16.09, P16.11–P16.13, P16.16–P16.25 done (P16.23–P16.25 from phase review); P16.15 done (`setup_admin_link` and the single-use admin setup page; `POST /api/auth/setup` needs the setup code); P16.14 done (`mia setup-token`: 60-minute setup token, `BOOTSTRAP_TOOLS` only); P16.10 done (printed single-use link for clients without URL mode); P16.01 done (M31 option 1, ADR-0044 accepted); P16.02 done (M32 option 1, ADR-0043 accepted); P16.03 done (M33 option 2, ADR-0045 accepted, amended by ADR-0058))

- 2026-12-22: P16.30 (databases that applied the earlier text of revision 0040 skip its backfill) is dropped, not built: revision 0040 was written and then edited on this unmerged branch, so no install outside a developer's throwaway data folder ever applied the earlier text. A migration is edited in place only before it reaches `main`. P16.29 stays open.

## P17

P17 — MCP tools for every panel screen, IN_PROGRESS on 2026-12-22: P17.45 done 2026-12-22 (phase review finding: without Read data the reveal page says no table may be queried); P17.44 done 2026-12-21 (phase review deferred finding: the reveal page shows the requested table access; r3 known issues done; P17.34–P17.43 done); P17.32 and P17.33 done (P17.33: `mcp:parity` strict, no `planned` row; P17.01–P17.31 done, P17.21 reveal page and P17.27 review page included; review r0–r5 recorded; phase recorded)

## P18

P18 — Project memory: store, budgets and agent access, IN_PROGRESS on 2026-12-21: P18.19–P18.22 open (phase review deferred findings) (P18.03–P18.06, P18.08–P18.18 done, phase recorded, phase review PASS; review follow-ups P18.17–P18.18 done; P18.01 (M40, ADR-0052) and P18.02 (M41, ADR-0053) decided 2026-12-21; P18.07 figure check built 2026-12-21)

## P19

- 2026-12-21: the chain parked P19 on P19-R3-1 (a runlog entry that the byte cap rotates out in its own write was never screened; held writes stored it in `memory_proposals.rotated`). The phase reverts broke the append-only RUNLOG gate, so the reverts were dropped before any push and the work was kept; P19.16 fixes the screening contract at its root and P19.17–P19.21 carry the five minor review leftovers. The first run's head is on `park/mia-202612210718-P19`.
- 2026-12-22: P19.16 done: `_log_guard` screens the new runlog entry on its own (finding field `entry`), so a self-rotating entry is refused before it reaches a month page or a held proposal's `rotated` list; `test_memory_screen_paths.py` pins the matrix.
- 2026-12-22: the P19 phase review (r0, codex) deferred three findings: P19.22 (approving an older held runlog entry publishes unscreened `rotated` text, major, preexisting), P19.23 (reopening the queue clears the Still true reread requirement), P19.24 (the approval diff hides the verification date a held update applies); the phase stays IN_PROGRESS for them.
- 2026-12-22: the P19 phase review (r0 codex, r1 Sonnet 5.5) deferred three more: P19.25 (Show r5 clears the remembered state, a later r6 counts as read, major), P19.26 (Edit and approve shows the held update's dates, not the owner save's), P19.27 (a newer revision of the same note resets `reviewed` to an unread revision); K2 r0 and r1 PASS.

P19 — Project memory: panel, curation and portability, IN_PROGRESS on 2026-12-21: — (P19.01–P19.07, P19.09–P19.15 done, phase recorded, re-review r0 clean; P19.04 review queue done 2026-12-21 after M40; P19.08 `scn_project_memory` done 2026-12-21; every P19 task done)
- 2026-12-22: the phase review kept finding one more hole in the Still true card (P19.21, P19.23, P19.25, P19.27). P19.25 is rewritten as the root cause: the card shows the note text it verifies and keeps no remembered revision; P19.27 is merged into it. P19.26 stays as written.

## P21

- 2026-12-22: the chain parked P21 on P21-R0-1 (a plain `docker compose up` upgrade of an existing install no longer mounted its key) and P21-FIX-3 (an upgrade test read git history and failed in a shallow checkout). The eight tasks' work was restored on the branch. P21.09 removes the cause: the compose file keeps the file secret as on `main`, and the key volume serves only the one-line `docker run`. P21.10 (the panel's backup line on a one-line install) and P21.11 (the `portfolio` read of the setup principal) carry the two deferred review findings. P21.06 stays reopened until `verify:smoke` reports its seconds.
- 2026-12-22: P21.09–P21.11 done; the phase review's hard finding P21-R2-3 (a `$` in the key path read back from compose) was fixed in the phase. P21.06 is closed with `verify:smoke` at 4c74d2c1: first demo answer after 37 s. P21.12 done (the printed backup line shell-quotes the key path). P21.13 done (a relative `MIA_DIR` under an exported `CDPATH` resolves to one folder). 2026-12-23: P21.14 done (the CDPATH test resolves its temp folder, so a `TMPDIR` behind a symlink passes).

## P20

- 2026-12-22: four review rounds each found one more `.env` shape the installer's own reader and compose read differently (P20.14, P20.15, P20.16, P20.17). P20.17 is rewritten as the root cause: the installer takes the port from `docker compose config` and parses no `.env`.

## P22

- 2026-12-22: the chain built P22.01–P22.06. A network failure lost the P22.05 agent's answer after its commit (1d8cc452), so the engine counted the task as failed and never started P22.07 and P22.08. The phase review then reported exactly those two missing tasks as findings, registered as P22.09 (the starter questions, which is P22.08) and P22.10 (the S0–S6 story eval, which is P22.07). Both are removed as duplicates; P22.07 and P22.08 run next.

## P24

- 2026-12-23: P24.10, P24.07 and P24.11 were built and then stopped on the panel JavaScript budget (questions KR46, KR47, KR48): the single bundle is at 299.95 KB of 300 KB and P24.02, P24.05 and P24.08 add more. Decision: the documented target is the first load, so pages load on demand and the budget measures the first load (300 KB, unchanged) plus a cap on all chunks (P24.17, ADR-0063). The three stopped tasks then land as built.
- 2026-12-23: P24.17 done (first load 210 KB of 300 KB); the three stopped tasks and P24.02, P24.05, P24.08 are built. G-JUDGE (panel), round 1 on the built panel: solo developer 6.67, growth marketer 6.67, self-hosting operator 5.92, consistency 5 in all three, against a mean of 8 and no dimension below 6. The defects were checked against the code and registered as P24.22–P24.43 ([specs](../product/public-readiness-panel-polish-tasks.md)); P24.08 stays reopened until the panel is scored again.
- 2026-12-24: P24.22–P24.43 and the review follow-ups are built. G-JUDGE (panel), round 2: 7.00, 7.00, 7.17 from the three personas and 7.33 from a judge of another model family; no dimension below 6, consistency 6 in all four. Two scored rounds are the limit, so the verified defects are registered as P24.48–P24.70 and the gate is the owner's choice at approval point 2 (M43). The Freshness and memory read errors in the capture were cancelled requests on a busy host, not endpoint failures (P24.48 adds the retry). P24.45 is merged into P24.61.
- 2026-12-24: P24.48–P24.70, P24.44, P24.46 and P24.47 are checked, so P24.08 closes under its 2026-12-24 amendment: both judge rounds are in the run log and no fix task is open. It ran no judge itself; the panel judge gate waits for the owner at approval point 2 (M43, P25.10).
- 2026-12-24 (review): the close above is withdrawn. The Accept line needs a judge mean of 8 and both rounds stayed below it, so P24.08 is open again as ⏸M43; the owner decides the judge gate at approval point 2 (M43 now also unblocks P24.08). P25.06 waits on P24.08, so the README swap follows that decision.
- 2026-12-24: P24 phase review r0 (codex_2) found 7 findings, r1 left 1 open; K2 r1 PASS. Registered as P24.71–P24.77 (P24.77 a known issue); none blocks the owner's M43 decision.

## P25

- 2026-12-25: the README swap (P25.06) and the launch kit (P25.09) are done. Reading the swapped README found two truth gaps the gate did not cover. (1) The context-cost line prints the full `tools/list` (502 KB) as the cost per turn; a model is given about 112 KB, and every token is handed all 98 tools although a read token can call 37: P25.22 lists by scope and states both figures. (2) Four sources are built but cannot be connected yet (Meta Ads, TikTok Ads, Adapty, Firebase raw events), while the README lists them as sources and says an agent can change Meta Ads and TikTok Ads: P25.23 makes every page say so.
- 2026-12-25: a clean-install walkthrough of the README and one scored round on the built README, hero and logo files: README 7.00, 6.29, 6.71 and 7.29 from four personas, hero 5.67, logo files 6.67, against a mean of 8. One step stopped the install (`sudo chown` of the key file) and the demo answer matched the planted cause. Each finding was checked against the repository: P24.78–P24.91 (product) and P25.24–P25.37 (README, hero, recordings, logo) are registered ([specs](../product/public-readiness-launch-polish-tasks.md)); P25.20 and P25.21 are merged into P25.34. The assets are not scored again; the gate is the owner's choice at approval point 2 (M43).
- 2026-12-25: the launch polish round is built (P24.78–P24.91, P25.22–P25.37) and the README path was walked a second time on a clean machine: 23 of the first walk's 28 findings are fixed, three partly, two stay (note text served escaped, by design; the demo repository's licence header, deferred). No `sudo`, the demo-only install made no outbound call, the first answer matched the planted cause, and `tools/list` gave an analyst token 50 tools and 54 KB as the README says. One major new finding (nothing says where the demo's known truths are) and thirteen minor ones are registered as P24.94–P24.96, P25.39 and P25.40. The branch is pushed as draft PR #38 for approval point 2.
