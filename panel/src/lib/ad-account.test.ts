// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { accountLabel, formatAccountId } from "@/lib/ad-account";
import { assignedParts } from "@/projects/shared";

describe("ad account names (P13.26)", () => {
  it("writes a Google Ads customer ID the way Google Ads shows it, every other ID as it is", () => {
    expect(formatAccountId("google_ads", "1234567890")).toBe("123-456-7890");
    expect(formatAccountId("google_ads", "123-456-7890")).toBe("123-456-7890");
    expect(formatAccountId("google_ads", "12345")).toBe("12345");
    expect(formatAccountId("meta_ads", "1234567890")).toBe("1234567890");
  });

  it("labels an account by its reported name and ID, never 'Google Ads (Google Ads)' (R-08)", () => {
    const base = { source: "google_ads", fallback: "Google Ads" };
    expect(accountLabel({ ...base, id: "1234567890", name: "Snap Notes Ads" })).toBe(
      "Snap Notes Ads (123-456-7890)",
    );
    expect(accountLabel({ ...base, id: "1234567890", name: null })).toBe(
      "Google Ads (123-456-7890)",
    );
    expect(accountLabel({ ...base, id: null, name: null })).toBe("Google Ads");
  });

  it("names the account on a project's Sources row (R-27)", () => {
    expect(
      assignedParts([
        {
          source: "google_ads",
          selector_type: "ad_account",
          selector_value: "1234567890",
          name: "Snap Notes Ads",
        },
        { source: "google_ads", selector_type: "campaign", selector_value: "1234567890" },
        { source: "meta_ads", selector_type: "ad_account", selector_value: "act_123" },
      ]),
    ).toEqual([
      { words: "Campaigns in", name: "Snap Notes Ads", id: "123-456-7890" },
      { words: "Campaign", name: null, id: "1234567890" },
      { words: "Campaigns in", name: null, id: "act_123" },
    ]);
  });
});
