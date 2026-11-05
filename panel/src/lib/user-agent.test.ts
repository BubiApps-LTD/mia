// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { formatDateTime } from "@/connections/shared";
import { describeUserAgent } from "@/lib/user-agent";

// P13.23 (V-12, U-55): sessions name the browser in words, and dates read as local time.

describe("describeUserAgent", () => {
  it.each([
    [
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      "Chrome on Windows",
    ],
    [
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
      "Edge on Windows",
    ],
    [
      "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
      "Safari on macOS",
    ],
    [
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      "Safari on iOS",
    ],
    [
      "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
      "Chrome on Android",
    ],
    ["Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0", "Firefox on Linux"],
    ["curl/8.5.0", "Unknown browser"],
    [null, "Unknown browser"],
  ])("%s -> %s", (agent, words) => {
    expect(describeUserAgent(agent)).toBe(words);
  });
});

describe("formatDateTime", () => {
  const now = new Date("2026-11-05T12:00:00Z");

  it("reads as local month, day and clock time, without the year in the current year", () => {
    expect(formatDateTime("2026-11-05T04:50:00Z", now)).toBe("Nov 5, 4:50 AM");
  });

  it("adds the year when it differs", () => {
    expect(formatDateTime("2025-12-31T23:05:00Z", now)).toBe("Dec 31, 2025, 11:05 PM");
  });

  it("leaves an unreadable value as it is", () => {
    expect(formatDateTime("not a date", now)).toBe("not a date");
  });
});
