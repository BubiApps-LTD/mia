# ADR-0052: Agent memory writes are direct and labelled; confirmed text changes only by review

> Last updated: 2026-12-21 — P19.04 (review queue as built) · 2026-12-21 — P18.01 (owner decision M40 recorded) · 2026-12-12 — P18.18 (runlog append direct) · 2026-12-12 — P18.13 (as built) · 2026-12-09 — P18 plan · Status: Accepted (M40 option 1, owner decision 2026-12-21, [P18.01](../../product/project-memory-tasks.md#p1801))

## Context
An agent that learns something must put it where the next conversation finds it. Who decides that a fact is worth keeping, and when it takes effect, decides both usefulness and the risk of memory poisoning: OWASP's Agentic Top 10 (ASI06) and Anthropic's managed-agent memory guidance warn that an injection read in one session can be written to memory and replayed as trusted context later; Cisco reported such a chain against Claude Code auto memory in 2026. ChatGPT and Claude Code save memories directly and let the user review them; Mem0 and Basic Memory capture with no human step; the owner's own brain routes candidates through an inbox that a daily curator routine filters (about half are refused). MIA has no curator routine; the owner is the only reviewer, and the owner asked that agents learn without chores.

## Decision
Owner answer (M40, 2026-12-21): option 1 of [P18.01](../../product/project-memory-tasks.md#p1801), the recommended default — direct for new knowledge, review for owner-confirmed text:
- An agent with the `memory` scope writes **directly** when it creates a note, edits, archives or reverts a note no person has confirmed, or appends to the runlog. Each write is a revision with its author, client, reason and at least one non-note source; agent text no person has confirmed carries `unconfirmed` wherever it is shown; any change can be reverted.
- A change of any kind (edit, archive, revert) to an **owner-confirmed** note, any change to `decisions` or `conventions`, and every deletion of an archived note, is stored as a **proposal** that agents do not see until the owner approves it in the panel; the tool answers `pending_review`.
- A per-project setting **Review every agent write** (off by default) turns every agent write into a proposal. The routing is one constant (`REVIEW_POLICY`: `confirmed_only`, `every_write`, `none`), so the build did not wait for this decision; [P19.04](../../product/project-memory-tasks.md#p1904) keeps it at `confirmed_only`, the owner's answer.
- Confirming, approving proposals and the setting are panel-only; an approval asked for inside a chat is never an approval (a delayed-tool-invocation attack can script that question).

**As built (P18.13):** `mia/memory/policy.py` holds `REVIEW_POLICY` (`confirmed_only`, the owner's answer, kept by P19.04) and `held(...)` for all three options; `MemoryService.route_*` runs a held write through the whole pipeline inside a rolled-back savepoint and stores the would-be note as a pending proposal in the same transaction; `request_delete` is always a proposal; `review_every_write` is the per-project hook P19.05 wires. The MCP write tools (`mia/mcp/memory_write_tools.py`) answer `pending_review` with the project's memory page link. A runlog append (`memory_log`) is direct even after an owner's runlog entry confirmed the runlog; editing, archiving or reverting a confirmed runlog is held (P18.18).

**As built (P19.04):** `MemoryService.confirm`, `approve` and `reject` are the owner's only (`author_kind` `owner`). Confirm records the current revision in `confirmed_revision` without writing a revision. Approve runs the held write again through the whole pipeline against the note as it is now, with the agent's author, reason and sources (the agent write rate is not counted twice), then confirms the note at the result; "Edit and approve" writes the owner's text as the owner's revision. A base that moved is `memory_conflict` and the proposal stays pending; an approved delete is the owner's delete. Reject needs a reason. The panel routes `confirmMemoryNote`, `listMemoryProposals`, `approveMemoryProposal` and `rejectMemoryProposal` are `panel-only: approval` rows of the parity map; no memory tool confirms, lists held writes or decides them.

## Alternatives
- **Inbox for every write:** strongest against poisoning, but the memory only fills if the owner keeps emptying a queue; kept as the per-project setting.
- **Direct for everything with a `changed since confirmed` label:** simplest, but lets one poisoned conversation rewrite what the owner confirmed.
- **No label:** agents and owner cannot tell a stated fact from an agent's inference.

## Consequences
- The filter happens before the write: the rules page, the instructions, screening, budgets, the source rule and the duplicate check do the curation a curator would do.
- The panel needs a review queue (P19.04) even in direct mode, for confirmations, proposals and stale facts.

## Enforcement
`backend/tests/unit/test_mcp_memory_write.py` (direct, confirmed-note proposal, delete and review mode), `backend/tests/unit/test_panel_memory_api.py` (`test_confirm_and_proposal_decisions`, `test_no_memory_tool_confirms_or_decides`), `panel/src/projects/memory/memory-review.test.tsx`, P16 `mcp:parity` exemptions list.
