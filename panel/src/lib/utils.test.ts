import { describe, expect, it } from "vitest";

import { cn } from "./utils";

describe("cn", () => {
  it("drops falsy inputs and merges conflicting Tailwind classes, last one wins", () => {
    const hidden: boolean = Number("0") > 0;
    expect(cn("px-2 text-sm", hidden && "hidden", "px-4")).toBe("text-sm px-4");
  });
});
