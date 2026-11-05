// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { expectAccessible } from "@/test/axe";

import { BrandLogo } from "./brand-logo";

// P13.03 / ADR-0036: the panel shows logo C from the canonical brand files. The served copies under
// panel/public are byte-identical to docs/assets/brand (site:check BRAND_COPIES, test_brand.py).
const PANEL = process.cwd();
const brand = (name: string) => readFileSync(resolve(PANEL, "../docs/assets/brand", name), "utf8");
const served = (path: string) => readFileSync(resolve(PANEL, "public", path.slice(1)), "utf8");

describe("BrandLogo", () => {
  it("shows the dark-ground lockup by default (the sidebar is ink in both themes)", async () => {
    const { container } = render(<BrandLogo />);
    const img = screen.getByRole("img", { name: "MIA" });
    const src = img.getAttribute("src") ?? "";
    expect(src).toBe("/brand/mia-logo-dark.svg");
    expect(served(src)).toBe(brand("mia-logo-dark.svg"));
    await expectAccessible(container);
  });

  it("offers the light-ground lockup and the mark (the favicon)", () => {
    render(
      <div>
        <BrandLogo ground="light" />
        <BrandLogo variant="mark" />
      </div>,
    );
    const [lockup, mark] = screen.getAllByRole("img", { name: "MIA" });
    expect(lockup?.getAttribute("src")).toBe("/brand/mia-logo.svg");
    expect(served("/brand/mia-logo.svg")).toBe(brand("mia-logo.svg"));
    expect(mark?.getAttribute("src")).toBe("/favicon.svg");
    expect(served("/favicon.svg")).toBe(brand("mia-mark.svg"));
  });

  it("can be decorative next to a visible name", () => {
    render(<BrandLogo decorative />);
    expect(screen.queryByRole("img", { name: "MIA" })).toBeNull();
  });

  it("is the favicon of the panel", () => {
    expect(readFileSync(resolve(PANEL, "index.html"), "utf8")).toContain(
      '<link rel="icon" type="image/svg+xml" href="/favicon.svg" />',
    );
  });
});
