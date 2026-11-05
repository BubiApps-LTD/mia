// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { parseStoreLink } from "@/projects/store-link";

describe("parseStoreLink (P13.09)", () => {
  it("reads the App Store ID from App Store links", () => {
    for (const link of [
      "https://apps.apple.com/us/app/snap-notes/id6450000001",
      "https://apps.apple.com/app/id6450000001?platform=iphone",
      "apps.apple.com/tr/app/snap/id6450000001",
      "  https://itunes.apple.com/us/app/snap/id6450000001?mt=8  ",
      "https://APPS.APPLE.COM/app/id6450000001/",
    ]) {
      expect(parseStoreLink(link), link).toEqual({ platform: "ios", appleAdamId: "6450000001" });
    }
  });

  it("reads the package name from Google Play links", () => {
    for (const link of [
      "https://play.google.com/store/apps/details?id=com.acme.snap",
      "play.google.com/store/apps/details?hl=en&id=com.acme.snap_2",
      "https://play.google.com/store/apps/details/?id=com.acme.snap",
    ]) {
      expect(parseStoreLink(link)?.platform, link).toBe("android");
    }
    expect(parseStoreLink("https://play.google.com/store/apps/details?id=com.acme.snap")).toEqual({
      platform: "android",
      packageName: "com.acme.snap",
    });
  });

  it("refuses anything else", () => {
    for (const link of [
      "",
      "com.acme.snap",
      "https://example.com/app/id6450000001",
      "https://apps.apple.com.evil.test/app/id6450000001",
      "https://apps.apple.com/us/app/snap",
      "https://apps.apple.com/app/id0123",
      "https://play.google.com/store/apps/details",
      "https://play.google.com/store/apps/details?id=1com.bad",
      "https://play.google.com/store/apps/developer?id=Acme",
      "javascript:alert(1)",
      "ftp://apps.apple.com/app/id6450000001",
    ]) {
      expect(parseStoreLink(link), link).toBeNull();
    }
  });
});
