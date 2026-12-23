// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { reauthBody } from "@/components/human-link";

// KARAR review r1: the one re-authentication input of the Review and Confirm pages sends `totp_code` only
// for exactly six digits; any other value, a valid password with spaces included, goes as the password.
describe("reauthBody", () => {
  it("sends exactly six digits as the authenticator code when two-factor sign-in is on", () => {
    expect(reauthBody("123456", true)).toEqual({ totp_code: "123456" });
  });

  it("sends six digits as the password when two-factor sign-in is off", () => {
    expect(reauthBody("123456", false)).toEqual({ password: "123456" });
  });

  it("sends a password of six digits wrapped in spaces as the password, unchanged", () => {
    expect(reauthBody(" 123456 ", true)).toEqual({ password: " 123456 " });
  });

  it("sends a password with inner spaces unchanged", () => {
    expect(reauthBody("  pass phrase  ", true)).toEqual({ password: "  pass phrase  " });
  });

  it("does not take seven digits or non-ASCII digits for a code", () => {
    expect(reauthBody("1234567", true)).toEqual({ password: "1234567" });
    expect(reauthBody("١٢٣٤٥٦", true)).toEqual({ password: "١٢٣٤٥٦" });
  });
});
