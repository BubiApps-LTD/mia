// SPDX-License-Identifier: AGPL-3.0-only

import { afterEach, describe, expect, it, vi } from "vitest";

import { finishLaterStep, finishSetupLater, forgetFinishLater } from "@/setup/finish-later";

// P11.18 "Finish later": the step the owner left is remembered for the browser session, in memory where
// session storage refuses it.

afterEach(() => {
  vi.restoreAllMocks();
  forgetFinishLater();
  window.sessionStorage.clear();
});

describe("finish later", () => {
  it("remembers the step for the session and forgets it back in the wizard", () => {
    expect(finishLaterStep()).toBeNull();
    finishSetupLater(6);
    expect(finishLaterStep()).toBe(6);
    expect(window.sessionStorage.getItem("mia.setup.finish-later")).toBe("6");
    forgetFinishLater();
    expect(finishLaterStep()).toBeNull();
  });

  // P11.17-P11.18 review r2 (minor): a storage that refuses writes (quota, a privacy mode) but still
  // reads answered null, so the in-memory step was never consulted and the owner went back into setup.
  it("keeps the step in memory when storage refuses the write but still reads", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("The quota has been exceeded.", "QuotaExceededError");
    });
    finishSetupLater(7);
    expect(window.sessionStorage.getItem("mia.setup.finish-later")).toBeNull();
    expect(finishLaterStep()).toBe(7);
    forgetFinishLater();
    expect(finishLaterStep()).toBeNull();
  });

  it("keeps the step in memory when storage is blocked altogether", () => {
    for (const method of ["setItem", "getItem", "removeItem"] as const) {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException("The operation is insecure.", "SecurityError");
      });
    }
    finishSetupLater(5);
    expect(finishLaterStep()).toBe(5);
    forgetFinishLater();
    expect(finishLaterStep()).toBeNull();
  });

  it("returns the latest step, not an older one storage kept from before it refused writes", () => {
    finishSetupLater(6);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("The quota has been exceeded.", "QuotaExceededError");
    });
    finishSetupLater(8);
    expect(finishLaterStep()).toBe(8);
  });
});
