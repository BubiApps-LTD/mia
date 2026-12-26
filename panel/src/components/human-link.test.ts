// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { reauthBody, reauthMissing } from "@/components/human-link";

// P24.51 (ADR-0044 decision (d)): with two-factor sign-in on, a confirm sends the password and the code;
// without it, the password. The password is never trimmed: it may begin or end with spaces.
describe("reauthBody", () => {
  it("sends the password and the code when two-factor sign-in is on", () => {
    expect(reauthBody("pass phrase", "123456", true)).toEqual({
      password: "pass phrase",
      totp_code: "123456",
    });
  });

  it("sends only the password when two-factor sign-in is off", () => {
    expect(reauthBody("123456", "", false)).toEqual({ password: "123456" });
  });

  it("sends a password wrapped in spaces unchanged", () => {
    expect(reauthBody("  pass phrase  ", "654321", true)).toEqual({
      password: "  pass phrase  ",
      totp_code: "654321",
    });
  });
});

describe("reauthMissing", () => {
  it("asks for the password alone without two-factor sign-in", () => {
    expect(reauthMissing("", "", false)).toBe("Enter your password.");
    expect(reauthMissing("pw", "", false)).toBeNull();
  });

  it("asks for both when two-factor sign-in is on and either is empty", () => {
    const both = "Enter your password and your authenticator code.";
    expect(reauthMissing("", "123456", true)).toBe(both);
    expect(reauthMissing("pw", "", true)).toBe(both);
    expect(reauthMissing("pw", "   ", true)).toBe(both);
    expect(reauthMissing("pw", "123456", true)).toBeNull();
  });
});
