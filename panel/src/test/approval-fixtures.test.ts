// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { inboxFixture } from "../../e2e/inbox-fixture";
import {
  CAMPAIGN_NAME,
  FIXTURE_BUDGET_INCREASE_LIMIT,
  REVIEW_ACTION,
  WRITE_SETTINGS,
} from "../../e2e/review-fixture";
import { actionTitle, campaignNamesOf } from "@/actions/shared";
import type { WriteSettings } from "@/api/client";

// P24.94: the approval captures the owner reviews come from two e2e fixtures. A blocked 40.00 -> 45.00
// USD change was called "an increase of 60.0%" (the engine says 12.5%), the one-time review page named
// another limit for the same check, and it named the change by an ad set ID while the panel review named
// its campaign. The percentages here are the engine's own formula (guardrails.py: (after - before) /
// before, one decimal), never copied from the fixture.

function increase(before: string, after: string): string {
  const b = Number(before);
  const a = Number(after);
  return `${(((a - b) / b) * 100).toFixed(1)}%`;
}

function budgetDiff(action: { diff: { field: string; before: unknown; after: unknown }[] }) {
  const row = action.diff.find((d) => d.field === "daily_budget");
  if (row === undefined) throw new Error("no daily budget in the diff");
  return { before: String(row.before), after: String(row.after) };
}

describe("approval fixtures agree with the engine and with each other (P24.94)", () => {
  const fixture = inboxFixture("p-1", "Snap Notes");

  it("the inbox's guardrail refusal names the increase its own diff makes and the shared limit", () => {
    const blocked = fixture.review.actions.find((a) => a.outcome_kind === "guardrail");
    expect(blocked).toBeDefined();
    const event = fixture.review.events.find(
      (e) => e.action_id === blocked?.action_id && e.to_status === "failed",
    );
    const { before, after } = budgetDiff(
      blocked as { diff: { field: string; before: unknown; after: unknown }[] },
    );
    const pct = increase(before, after);
    expect(Number(pct.replace("%", ""))).toBeGreaterThan(FIXTURE_BUDGET_INCREASE_LIMIT);
    expect(event?.detail).toBe(
      `guardrail: the budget increase of ${pct} exceeds the limit of ${String(FIXTURE_BUDGET_INCREASE_LIMIT)}% per action; nothing was sent`,
    );
  });

  it("the review page's guardrail line names the same limit and the diff's own increase", () => {
    const check = REVIEW_ACTION.guardrails.find((g) => g.rule === "budget_increase_per_action");
    const { before, after } = budgetDiff(REVIEW_ACTION);
    expect(check?.value).toBe(increase(before, after));
    expect(check?.limit).toBe(`${String(FIXTURE_BUDGET_INCREASE_LIMIT)}%`);
    expect(Number(increase(before, after).replace("%", ""))).toBeLessThanOrEqual(
      FIXTURE_BUDGET_INCREASE_LIMIT,
    );
  });

  it("the review page names the change by its synced campaign, never by a bare ID", () => {
    const names = campaignNamesOf(WRITE_SETTINGS as unknown as WriteSettings);
    const title = actionTitle(REVIEW_ACTION, names);
    expect(title).toBe(`Set the daily budget of ${CAMPAIGN_NAME} to 45.00 USD`);
    expect(title).not.toMatch(/\d{6,}/);
  });
});
