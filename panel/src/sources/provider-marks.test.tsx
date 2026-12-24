// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BrandLogo } from "@/components/brand-logo";
import { expectAccessible } from "@/test/axe";

import { ProviderMark } from "./provider-mark";
import { markUrl, PROVIDER_MARKS, type ProviderId, resolveMark } from "./provider-marks";

// P23.03 / ADR-0057 (amends ADR-0035): every source shows the vendor's own file, unmodified, in its
// official colours and static, or a text tile in the same tile shape (always for Apple). One checked-in
// flag (docs/assets/brand/source-marks.json, copied to ./source-marks.json) switches every source to a
// text tile. Nothing is loaded from a vendor host at run time (U-05).

const PANEL = process.cwd();
const MARKS = resolve(PANEL, "src/sources/marks");
const CONNECTORS = resolve(PANEL, "../backend/mia/connectors");
const NOTICE = readFileSync(resolve(PANEL, "NOTICE"), "utf8");
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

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
      // the text tile's short form: two characters at most, readable at 12 px or more
      expect(mark.short, id).toMatch(/^\S{1,2}$/);
    }
  });

  it("gives every provider the vendor's own file with its source, or a text tile with a reason", () => {
    for (const [id, mark] of entries) {
      if (mark.kind === "text") {
        expect(mark.reason.trim().length, `${id} reason`).toBeGreaterThan(20);
        continue;
      }
      expect(mark.kind, id).toBe("vendor");
      expect(mark.source.url, id).toMatch(/^https:\/\//);
      expect(mark.source.fetched, id).toMatch(ISO_DATE);
      expect(Number.isNaN(Date.parse(mark.source.fetched)), id).toBe(false);
      expect(["colour", "black", "white"], id).toContain(mark.variant);
      // third-party redraws are replaced (ADR-0057): no Simple Icons path is a mark any more
      expect(`${mark.source.url} ${mark.source.note ?? ""}`, id).not.toMatch(/simple-?icons/i);
      expect(existsSync(join(MARKS, mark.file)), mark.file).toBe(true);
      expect(markUrl(id), id).toBeTruthy();
    }
  });

  it("shows App Store Connect and Apple Ads as text tiles: Apple licenses no logo for this use", () => {
    for (const id of ["app_store_connect", "apple_ads"] as const) {
      const mark = PROVIDER_MARKS[id];
      expect(mark.kind, id).toBe("text");
      if (mark.kind === "text") expect(mark.reason, id).toContain("Apple");
      expect(markUrl(id), id).toBeUndefined();
    }
    const files = readdirSync(MARKS);
    expect(files.filter((f) => /apple|app_store/i.test(f))).toEqual([]);
  });

  it("bundles only the registered files, each static and as delivered", () => {
    const files = readdirSync(MARKS).sort();
    const registered = entries.flatMap(([, m]) => (m.kind === "vendor" ? [m.file] : []));
    expect(files).toEqual(registered.sort());
    for (const file of files) {
      if (file.endsWith(".png")) {
        const head = readFileSync(join(MARKS, file)).subarray(0, 8);
        expect(head.toString("hex"), file).toBe("89504e470d0a1a0a");
        continue;
      }
      expect(file, file).toMatch(/\.svg$/);
      const svg = readFileSync(join(MARKS, file), "utf8");
      expect(svg, file).toMatch(/<svg[^>]*viewBox="/);
      // never recoloured, animated, filtered or scripted (legal §3.2); never a traced raster or an
      // outside reference
      expect(svg, file).not.toMatch(/currentColor|<animate|<set\b|<script|filter|@keyframes/i);
      // no CSS transform, animation or transition; a static geometry attribute the vendor drew with
      // (`transform="matrix(…)"` on a shape, as delivered) is part of the file and stays
      expect(svg, file).not.toMatch(/transform\s*:|animation|transition/i);
      expect(svg, file).not.toMatch(
        /<image|<foreignObject|\son\w+=|data:image|https?:\/\/(?!www\.w3\.org\/)/i,
      );
      expect(svg.replace(/url\(#[\w-]+\)/g, ""), file).not.toMatch(/url\(|href=/);
    }
  });

  it("lists every vendor file with its URL and date, and every text tile with its reason, in the NOTICE", () => {
    for (const [id, mark] of entries) {
      const row = NOTICE.split("\n").find((line) => line.startsWith(`${id}:`));
      expect(row, `NOTICE row for ${id}`).toBeDefined();
      if (mark.kind === "text") {
        expect(row, id).toContain("text tile");
        expect(row, id).toContain(mark.reason);
        continue;
      }
      expect(row, id).toContain(mark.file);
      expect(row, id).toContain(mark.source.url);
      expect(row, id).toContain(mark.source.fetched);
    }
    expect(NOTICE).not.toMatch(/simple-icons|tier \d|monogram/i);
  });
});

describe("ProviderMark", () => {
  it("shows a vendor file as an <img> of the delivered file, never masked or recoloured", () => {
    const vendors = entries.filter(([, m]) => m.kind === "vendor").map(([id]) => id);
    const { container } = render(
      <div>
        {vendors.map((id) => (
          <ProviderMark key={id} provider={id} />
        ))}
      </div>,
    );
    const imgs = [...container.querySelectorAll("img")];
    expect(imgs).toHaveLength(vendors.length);
    imgs.forEach((img, i) => {
      const id = vendors[i] as ProviderId;
      expect(img.getAttribute("src"), id).toBe(markUrl(id));
      expect(img.style.maskImage, id).toBe("");
      expect(img.style.filter, id).toBe("");
      expect(img.style.transform, id).toBe("");
      expect(img.className, id).not.toMatch(
        /animate|transition|rotate|scale|filter|invert|grayscale/,
      );
    });
    expect(container.querySelector("[style*='mask']")).toBeNull();
    const source = readFileSync(resolve(PANEL, "src/sources/provider-mark.tsx"), "utf8");
    expect(source).not.toMatch(
      /maskImage|currentColor|text-foreground|style=|animate-|transition-|filter-|blur-|rotate-|scale-|invert/,
    );
  });

  it("puts every source, vendor file or text tile, on the same theme-neutral tile (J-10)", () => {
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
    const shape = tiles[0]?.className;
    for (const tile of tiles) {
      expect(tile.className).toBe(shape);
      expect(tile.className).toContain("bg-mark-tile");
      expect(tile.className).toContain("border-border");
      expect(tile.className).toContain("size-10");
    }
  });

  it("keeps every vendor file, a filling one too, smaller than MIA's own mark and inside its tile (P23.06)", () => {
    // Tailwind's size-N is N x 4 px; the tile's 1 px border leaves 38 px inside the 40 px tile.
    const px = (className: string): number => {
      const sizes = [...className.matchAll(/(?:^|\s)size-(\d+)(?=\s|$)/g)].map((m) => Number(m[1]));
      expect(sizes, className).toHaveLength(1);
      return (sizes[0] as number) * 4;
    };
    const { container: logo } = render(<BrandLogo variant="mark" />);
    const miaMark = px((logo.querySelector("img") as HTMLImageElement).className);
    expect(miaMark).toBe(32);
    const vendors = entries.filter(([, m]) => m.kind === "vendor").map(([id]) => id);
    const fills = vendors.filter((id) => {
      const mark = resolveMark(id);
      return mark.kind === "vendor" && mark.fill;
    });
    expect(fills).toEqual(expect.arrayContaining(["tiktok_ads", "applovin_max", "superwall"]));
    const { container } = render(
      <div>
        {vendors.map((id) => (
          <ProviderMark key={id} provider={id} />
        ))}
      </div>,
    );
    const imgs = [...container.querySelectorAll("img")];
    expect(imgs).toHaveLength(vendors.length);
    imgs.forEach((img, i) => {
      const id = vendors[i] as ProviderId;
      const size = px(img.className);
      expect(size, id).toBeLessThan(miaMark);
      expect(size, id).toBeLessThanOrEqual(38);
    });
  });

  it("shows a text tile with its short form and the full name as accessible name", async () => {
    const { container } = render(
      <div>
        <ProviderMark provider="app_store_connect" label />
        <ProviderMark provider="apple_ads" label />
        <ProviderMark provider="adjust" label />
        <ProviderMark provider="revenuecat" />
        <ProviderMark provider="ecb_fx" label />
      </div>,
    );
    expect(screen.getByRole("img", { name: "App Store Connect" })).toHaveTextContent("AS");
    expect(screen.getByRole("img", { name: "Apple Ads" })).toHaveTextContent("AA");
    expect(screen.getByRole("img", { name: "Adjust" })).toHaveTextContent("AD");
    expect(screen.getByRole("img", { name: "ECB exchange rates" })).toBeInTheDocument();
    // unlabelled marks are decorative next to the provider name
    expect(screen.queryByRole("img", { name: "RevenueCat" })).toBeNull();
    await expectAccessible(container);
  });

  it("switches every provider to a text tile when the flag says text", async () => {
    vi.resetModules();
    vi.doMock("./source-marks.json", () => ({ default: { mode: "text" } }));
    try {
      const registry = await import("./provider-marks");
      const { ProviderMark: Mark } = await import("./provider-mark");
      expect(registry.SOURCE_MARKS_MODE).toBe("text");
      const ids = Object.keys(registry.PROVIDER_MARKS) as ProviderId[];
      for (const id of ids) {
        expect(registry.resolveMark(id).kind, id).toBe("text");
        expect(registry.markUrl(id), id).toBeUndefined();
      }
      const { container } = render(
        <div>
          {ids.map((id) => (
            <Mark key={id} provider={id} label />
          ))}
        </div>,
      );
      expect(container.querySelector("img")).toBeNull();
      expect(screen.getByRole("img", { name: "RevenueCat" })).toHaveTextContent("RC");
      expect(screen.getAllByRole("img")).toHaveLength(ids.length);
    } finally {
      vi.doUnmock("./source-marks.json");
      vi.resetModules();
    }
  });

  it("follows the checked-in flag, which is logos today", () => {
    const flag: unknown = JSON.parse(
      readFileSync(resolve(PANEL, "src/sources/source-marks.json"), "utf8"),
    );
    expect(flag).toEqual({ mode: "logos" });
    expect(resolveMark("revenuecat").kind).toBe("vendor");
    expect(resolveMark("apple_ads").kind).toBe("text");
  });
});
