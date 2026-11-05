// SPDX-License-Identifier: AGPL-3.0-only

import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";

import { blockingFindings } from "@/test/axe";

// P13.35: axe-core allows one run at a time. A test that times out or fails leaves its run going;
// the helper must queue the next audit behind it instead of failing it with "Axe is already running".

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("axe helper", () => {
  it("waits for a run that is still going instead of failing the next audit", async () => {
    document.body.innerHTML = '<main><h1>Page</h1><img src="logo.png"></main>';
    const abandoned = blockingFindings(); // what a timed-out test leaves behind
    const next = blockingFindings();
    await expect(next).resolves.toEqual([expect.stringContaining("critical image-alt:")]);
    await expect(abandoned).resolves.toEqual([expect.stringContaining("critical image-alt:")]);
  });

  it("starts the next audit after a run that failed", async () => {
    vi.spyOn(axe, "run").mockRejectedValueOnce(new Error("audit broke"));
    document.body.innerHTML = "<main><h1>Page</h1></main>";
    await expect(blockingFindings()).rejects.toThrow("audit broke");
    await expect(blockingFindings()).resolves.toEqual([]);
  });
});
