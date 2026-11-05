// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CopyCommand } from "@/components/copy-command";

describe("CopyCommand", () => {
  it("makes the scrolling command block reachable by keyboard (axe scrollable-region-focusable, P13 review r2)", () => {
    // A long command scrolls sideways; axe (in the Playwright smoke) flags a scrollable block that a
    // keyboard user cannot focus to scroll it.
    render(<CopyCommand label="the copy command" command="ssh you@your-server 'a long line'" />);
    const block = screen.getByRole("region", { name: "the copy command" });
    expect(block.tagName).toBe("PRE");
    expect(block).toHaveAttribute("tabindex", "0");
    expect(block).toHaveTextContent("ssh you@your-server 'a long line'");
  });
});
