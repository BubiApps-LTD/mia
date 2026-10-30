# Blueprint drafts

This folder holds the pre-freeze working drafts of the MIA blueprint.

| File | Description |
|---|---|
| `mia-blueprint-v1.1.tr.md` | Blueprint v1.1 draft (Turkish). Owner decisions plus 29 fixes from two independent reviews. |
| `reviews/review-prompt.md` | The brief given to both independent reviewers. |
| `reviews/review-gpt-6.1-sol.md` | Independent review by GPT-6.1-Sol (Codex). |
| `reviews/review-claude-sonnet-5.5.md` | Independent review by Claude Sonnet 5.5. |
| `reviews/evaluation.tr.md` | Evaluation of both reviews: what was accepted, what was rejected, and why (Turkish). |

Done on 2026-10-30: the approved draft was translated into English and frozen as [`docs/blueprint/mia-blueprint-v1.md`](../mia-blueprint-v1.md), the input of the `blueprint-system` setup. Everything else in this repository is in English (invariant U-07). These Turkish drafts are kept only as provenance; `lang:check` exempts this folder and `blueprint:check` pins the draft's hash ([ADR-0024](../../architecture/adr/0024-blueprint-system-setup.md)).
