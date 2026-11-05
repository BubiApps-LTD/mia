// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { expectAccessible } from "@/test/axe";

import { ProviderMark } from "./provider-mark";
import { markUrl, PROVIDER_MARKS, type ProviderId } from "./provider-marks";

// P13.03 / ADR-0035: every provider shows a bundled mark taken by the source rule (official vendor
// file -> Simple Icons 16.36.0 -> the SVG the vendor serves on its own site) or a monogram with the
// reason no tier yielded a vector file. Nothing is loaded from a vendor host at run time (U-05).

const PANEL = process.cwd();
const MARKS = resolve(PANEL, "src/sources/marks");
const CONNECTORS = resolve(PANEL, "../backend/mia/connectors");
const NOTICE = readFileSync(resolve(PANEL, "NOTICE"), "utf8");
const FETCHED = "2026-11-05";

function connectorIds(): string[] {
  return readdirSync(CONNECTORS, { withFileTypes: true })
    .filter((d) => d.isDirectory() && d.name !== "base" && !d.name.startsWith("_"))
    .map((d) => d.name)
    .sort();
}

function displayName(id: string): string | undefined {
  const yaml = join(CONNECTORS, id, "connector.yaml");
  if (!existsSync(yaml)) return undefined;
  return /^display_name:\s*(.+)$/m.exec(readFileSync(yaml, "utf8"))?.[1]?.trim();
}

const entries = Object.entries(PROVIDER_MARKS) as [
  ProviderId,
  (typeof PROVIDER_MARKS)[ProviderId],
][];

describe("provider-marks registry", () => {
  it("has one entry for each of the 18 providers (17 sources plus GitHub)", () => {
    expect(connectorIds()).toHaveLength(18);
    expect(Object.keys(PROVIDER_MARKS).sort()).toEqual(connectorIds());
    for (const [id, mark] of entries) {
      const name = displayName(id);
      if (name !== undefined) expect(mark.name, id).toBe(name);
    }
  });

  it("gives every provider a source, or a monogram with its reason", () => {
    for (const [id, mark] of entries) {
      if (mark.kind === "monogram") {
        expect(mark.reason.length, `${id} reason`).toBeGreaterThan(20);
        expect(mark.initials, id).toMatch(/^\S{1,2}$/);
        continue;
      }
      expect(mark.source.url, id).toMatch(/^https:\/\//);
      expect(mark.source.fetched, id).toBe(FETCHED);
      expect([1, 2, 3], id).toContain(mark.tier);
      expect(["mono", "colour"], id).toContain(mark.tone);
      if (mark.tier === 2) expect(mark.source.url, id).toContain("simple-icons-16.36.0.tgz");
      expect(existsSync(join(MARKS, `${id}.svg`)), `${id}.svg`).toBe(true);
      expect(markUrl(id), id).toBeTruthy();
    }
    // the owner decision: a real logo wherever a tier yields one; today only Adjust has none
    expect(entries.filter(([, m]) => m.kind === "monogram").map(([id]) => id)).toEqual(["adjust"]);
  });

  it("bundles only the registered files, each a self-contained vector", () => {
    const files = readdirSync(MARKS).sort();
    const marked = entries.filter(([, m]) => m.kind === "mark").map(([id]) => `${id}.svg`);
    expect(files).toEqual(marked.sort());
    for (const file of files) {
      const svg = readFileSync(join(MARKS, file), "utf8");
      expect(svg, file).toMatch(/<svg[^>]*viewBox="/);
      // never a traced raster, a script, an event handler or an outside reference
      expect(svg, file).not.toMatch(
        /<image|<script|<foreignObject|\son\w+=|data:image|https?:\/\/(?!www\.w3\.org\/)/i,
      );
      expect(svg.replace(/url\(#[\w-]+\)/g, ""), file).not.toMatch(/url\(|href=/);
    }
  });

  it("lists every mark and fallback in the NOTICE with tier, URL, date and the trademark line", () => {
    expect(NOTICE).toContain(
      "trademarks belong to their owners; used only to identify the service; no endorsement",
    );
    for (const [id, mark] of entries) {
      const row = NOTICE.split("\n").find((line) => line.startsWith(`${id}:`));
      expect(row, `NOTICE row for ${id}`).toBeDefined();
      if (mark.kind === "monogram") {
        expect(row, id).toContain("monogram");
        continue;
      }
      expect(row, id).toContain(`tier ${String(mark.tier)}`);
      expect(NOTICE, id).toContain(mark.source.url);
      expect(row, id).toContain(mark.source.fetched);
    }
  });
});

describe("ProviderMark", () => {
  it("fills monochrome marks with --mark-ink as delivered, never currentColor", () => {
    const { container } = render(<ProviderMark provider="applovin_max" />);
    const glyph = container.querySelector("[data-mark-tone='mono']");
    expect(glyph).not.toBeNull();
    expect(glyph?.className).toContain("bg-mark-ink");
    expect((glyph as HTMLElement).style.maskImage).toContain(markUrl("applovin_max"));
    const source = readFileSync(resolve(PANEL, "src/sources/provider-mark.tsx"), "utf8");
    expect(source).not.toMatch(/currentColor|text-foreground/);
  });

  it("keeps multi-colour marks unchanged on the light tile", () => {
    const { container } = render(<ProviderMark provider="superwall" />);
    const tile = container.firstElementChild as HTMLElement;
    expect(tile.className).toContain("bg-mark-tile");
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toBe(markUrl("superwall"));
  });

  it("puts every mark, monogram included, on the same theme-neutral tile (V-27, P13.23)", () => {
    const ids = entries.map(([id]) => id);
    const { container } = render(
      <div>
        {ids.map((id) => (
          <ProviderMark key={id} provider={id} />
        ))}
      </div>,
    );
    const tiles = [...(container.firstElementChild as HTMLElement).children] as HTMLElement[];
    expect(tiles).toHaveLength(ids.length);
    for (const tile of tiles) {
      expect(tile.className).toContain("bg-mark-tile");
      expect(tile.className).toContain("border-border");
      expect(tile.className).not.toContain("bg-muted");
    }
  });

  it("shows RevenueCat as its full-colour app icon filling the tile, not a cramped logomark (V-11)", () => {
    const rc = PROVIDER_MARKS.revenuecat;
    expect(rc.kind).toBe("mark");
    if (rc.kind !== "mark") return;
    expect(rc.tone).toBe("colour");
    expect(rc.clearspace).toBe(true);
    const svg = readFileSync(join(MARKS, "revenuecat.svg"), "utf8");
    // the delivered icon: its own coloured rounded square under the white mark
    expect(svg).toMatch(/<rect[^>]*fill="#F2545B"/);
    const { container } = render(<ProviderMark provider="revenuecat" />);
    expect(container.querySelector("img")?.className).toContain("size-10");
  });

  it("shows the monogram fallback and can be labelled", async () => {
    const { container } = render(
      <div>
        <ProviderMark provider="adjust" label />
        <ProviderMark provider="revenuecat" />
        <ProviderMark provider="ecb_fx" label />
      </div>,
    );
    expect(screen.getByRole("img", { name: "Adjust" })).toHaveTextContent("AD");
    expect(screen.getByRole("img", { name: "ECB exchange rates" })).toBeInTheDocument();
    // unlabelled marks are decorative next to the provider name
    expect(screen.queryByRole("img", { name: "RevenueCat" })).toBeNull();
    await expectAccessible(container);
  });
});
