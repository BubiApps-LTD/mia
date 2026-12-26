// SPDX-License-Identifier: AGPL-3.0-only

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  aheadText,
  ageText,
  localTitle,
  utcDay,
  utcInText,
  utcRange,
  utcText,
  zoneText,
} from "@/lib/time";

// P24.22 (INDIE-05, GROWTH-08, OPS-06): every time in the panel reads as UTC in one format, from this
// one helper, with the reader's local time only on hover. No AM/PM, no zone-less clock.

describe("utcText", () => {
  it("reads a Z instant as 'YYYY-MM-DD HH:MM UTC'", () => {
    expect(utcText("2026-12-21T14:05:00Z")).toBe("2026-12-21 14:05 UTC");
  });

  it("converts an offset to UTC instead of cutting the string", () => {
    expect(utcText("2026-12-21T17:11:00+03:00")).toBe("2026-12-21 14:11 UTC");
  });

  it("adds seconds only when asked", () => {
    expect(utcText("2026-12-23T18:42:51.123Z", { seconds: true })).toBe("2026-12-23 18:42:51 UTC");
    expect(utcText("2026-12-23T18:42:51.123Z")).toBe("2026-12-23 18:42 UTC");
  });

  it("crosses the year boundary when the offset says so", () => {
    expect(utcText("2026-12-31T23:59:00-01:00")).toBe("2027-01-01 00:59 UTC");
  });

  it("gives an unreadable input back unchanged", () => {
    expect(utcText("not a date")).toBe("not a date");
    expect(utcText("")).toBe("");
    expect(utcDay("明日 Москва")).toBe("明日 Москва");
  });
});

describe("utcDay and utcRange", () => {
  it("reads the UTC day", () => {
    expect(utcDay("2026-12-31T23:59:00-01:00")).toBe("2027-01-01");
    expect(utcDay("2026-10-02T08:00:00Z")).toBe("2026-10-02");
  });

  it("writes a range on one day with the day once", () => {
    expect(utcRange("2026-12-21T13:48:00Z", "2026-12-21T14:00:00Z")).toBe(
      "2026-12-21 13:48 UTC – 14:00 UTC",
    );
  });

  it("writes a range over midnight with both days", () => {
    expect(utcRange("2026-12-21T23:50:00Z", "2026-12-22T00:10:00Z")).toBe(
      "2026-12-21 23:50 UTC – 2026-12-22 00:10 UTC",
    );
  });
});

describe("ageText", () => {
  const now = new Date("2026-12-23T12:00:00Z");
  const before = (ms: number) => new Date(now.getTime() - ms).toISOString();

  it("is relative for a week, then the UTC day", () => {
    expect(ageText(null, now)).toBe("Never");
    expect(ageText(before(59_000), now)).toBe("Just now");
    expect(ageText(before(59 * 60_000), now)).toBe("59 min ago");
    expect(ageText(before(23 * 3_600_000), now)).toBe("23 h ago");
    expect(ageText(before(24 * 3_600_000), now)).toBe("1 day ago");
    expect(ageText(before(6 * 86_400_000), now)).toBe("6 days ago");
    expect(ageText(before(8 * 86_400_000), now)).toBe("2026-12-15");
  });
});

describe("aheadText", () => {
  const now = new Date("2026-12-23T12:00:00Z");

  it("names the UTC time and how far off it is", () => {
    expect(aheadText("2026-12-23T12:48:00Z", now)).toBe("2026-12-23 12:48 UTC (in about 48 min)");
    expect(aheadText("2026-12-23T15:00:00Z", now)).toBe("2026-12-23 15:00 UTC (in about 3 h)");
    expect(aheadText("2026-12-25T12:00:00Z", now)).toBe("2026-12-25 12:00 UTC (in about 2 days)");
    expect(aheadText("2026-12-24T12:00:00Z", now)).toBe("2026-12-24 12:00 UTC (in about 1 day)");
  });

  it("reads a moment that has passed or is due as any moment now", () => {
    expect(aheadText("2026-12-23T11:00:00Z", now)).toBe("any moment now");
    expect(aheadText("2026-12-23T12:00:30Z", now)).toBe("any moment now");
  });
});

describe("localTitle", () => {
  let saved: string | undefined;
  beforeEach(() => {
    saved = process.env.TZ;
  });
  afterEach(() => {
    process.env.TZ = saved;
  });

  it("gives the reader's time on a 24 hour clock with its offset", () => {
    process.env.TZ = "Asia/Tokyo";
    const title = localTitle("2026-12-21T14:11:00Z");
    expect(title).toBe("Your time: 2026-12-21 23:11 GMT+9");
    expect(title).toContain("GMT+9");
    expect(localTitle("2026-12-21T05:11:00Z")).not.toMatch(/AM|PM/);
    expect(localTitle("2026-12-21T15:30:00Z")).toBe("Your time: 2026-12-22 00:30 GMT+9");
  });

  it("names a half-hour offset and plain GMT", () => {
    process.env.TZ = "Asia/Kolkata";
    expect(localTitle("2026-12-21T14:11:00Z")).toBe("Your time: 2026-12-21 19:41 GMT+5:30");
    process.env.TZ = "UTC";
    expect(localTitle("2026-12-21T14:11:00Z")).toBe("Your time: 2026-12-21 14:11 GMT");
  });

  it("gives an unreadable input back unchanged", () => {
    expect(localTitle("soon")).toBe("soon");
  });
});

describe("zoneText", () => {
  it("names a source's publication zone in its short form (V-03)", () => {
    expect(zoneText("America/Los_Angeles", new Date("2026-12-23T12:00:00Z"))).toBe("PST");
    expect(zoneText("Not/AZone")).toBe("Not/AZone");
  });
});

// P24.23 (OPS-06, GROWTH-08, INDIE-05): MIA-written text (read-back and audit notes, provenance lines)
// carries ISO instants; the panel shows them in the same UTC format as every other time.
describe("utcInText", () => {
  it("rewrites the instant of a read-back note", () => {
    expect(utcInText("read-back at 2026-12-21T14:11:00Z: not applied (daily_budget)")).toBe(
      "read-back at 2026-12-21 14:11 UTC: not applied (daily_budget)",
    );
  });

  it("converts an offset instant with a fraction of a second", () => {
    expect(
      utcInText("dispatch intent k-1; live state checked at 2026-12-21T14:11:00.5+03:00"),
    ).toBe("dispatch intent k-1; live state checked at 2026-12-21 11:11 UTC");
  });

  it("reads a minute-only instant and several instants in one line", () => {
    expect(
      utcInText("core.ad_campaigns (pulled 2026-10-30T05:05Z), ads (pulled 2026-10-31T23:59:59Z)"),
    ).toBe("core.ad_campaigns (pulled 2026-10-30 05:05 UTC), ads (pulled 2026-10-31 23:59 UTC)");
  });

  it("leaves text without an instant unchanged", () => {
    expect(utcInText("the platform refused it: quota; nothing was sent")).toBe(
      "the platform refused it: quota; nothing was sent",
    );
    expect(utcInText("")).toBe("");
  });

  it("keeps Cyrillic and CJK neighbours intact", () => {
    expect(utcInText("Кампания 2026-12-21T14:11:00Z 予算")).toBe(
      "Кампания 2026-12-21 14:11 UTC 予算",
    );
  });

  it("does not touch a bare day or a zone-less clock", () => {
    expect(utcInText("window 2026-12-21 to 2026-12-22")).toBe("window 2026-12-21 to 2026-12-22");
    expect(utcInText("local 2026-12-21T14:11:00 only")).toBe("local 2026-12-21T14:11:00 only");
  });
});
