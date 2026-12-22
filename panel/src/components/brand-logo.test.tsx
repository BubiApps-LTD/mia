// SPDX-License-Identifier: AGPL-3.0-only

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { expectAccessible } from "@/test/axe";

import { BrandLogo } from "./brand-logo";

// P23.01 / ADR-0057: the panel shows the nameplate from the canonical brand files. The served copies
// under panel/public are byte-identical to docs/assets/brand (site:check BRAND_COPIES, test_brand.py).
const PANEL = process.cwd();
const brand = (name: string) => readFileSync(resolve(PANEL, "../docs/assets/brand", name), "utf8");
const served = (path: string) => readFileSync(resolve(PANEL, "public", path.slice(1)), "utf8");

describe("BrandLogo", () => {
  it("shows the square mark by default (the sidebar and the outer frame)", async () => {
    const { container } = render(<BrandLogo />);
    const img = screen.getByRole("img", { name: "MIA" });
    const src = img.getAttribute("src") ?? "";
    expect(src).toBe("/brand/mia-mark.svg");
    expect(served(src)).toBe(brand("mia-mark.svg"));
    expect(img).toHaveAttribute("width", "64");
    expect(img).toHaveAttribute("height", "64");
    await expectAccessible(container);
  });

  it("offers the plate for light and dark grounds in its own proportions", () => {
    render(
      <div>
        <BrandLogo variant="plate" ground="light" />
        <BrandLogo variant="plate" ground="dark" />
      </div>,
    );
    const [light, dark] = screen.getAllByRole("img", { name: "MIA" });
    expect(light?.getAttribute("src")).toBe("/brand/mia-logo.svg");
    expect(served("/brand/mia-logo.svg")).toBe(brand("mia-logo.svg"));
    expect(dark?.getAttribute("src")).toBe("/brand/mia-logo-dark.svg");
    expect(served("/brand/mia-logo-dark.svg")).toBe(brand("mia-logo-dark.svg"));
    // 321.52 x 188.2 units: the width/height attributes keep the plate's ratio
    const ratio = Number(light?.getAttribute("width")) / Number(light?.getAttribute("height"));
    expect(Math.abs(ratio - 321.52 / 188.2)).toBeLessThan(0.01);
  });

  it("can be decorative next to a visible name", () => {
    render(<BrandLogo decorative />);
    expect(screen.queryByRole("img", { name: "MIA" })).toBeNull();
  });

  it("serves the favicon drawing as the panel's favicon", () => {
    expect(readFileSync(resolve(PANEL, "index.html"), "utf8")).toContain(
      '<link rel="icon" type="image/svg+xml" href="/favicon.svg" />',
    );
    expect(served("/favicon.svg")).toBe(brand("mia-favicon.svg"));
  });
});
