// SPDX-License-Identifier: AGPL-3.0-only

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/app";
import { createApiClient } from "@/api/client";
import { createAppRouter } from "@/router";
import { blockingFindings, expectAccessible } from "@/test/axe";
import { contrast } from "@/test/contrast";
import { applyTheme, THEME_STORAGE_KEY } from "@/theme/theme";

// vitest runs from panel/ (vite root)
const SRC = resolve(process.cwd(), "src");
const CSS = readFileSync(join(SRC, "index.css"), "utf8");

/** The custom properties of the first rule whose selector list is exactly `selector`. */
function tokens(selector: string): Record<string, string> {
  const start = CSS.indexOf(`${selector} {`);
  expect(start, `token block ${selector}`).toBeGreaterThanOrEqual(0);
  const body = CSS.slice(CSS.indexOf("{", start) + 1, CSS.indexOf("}", start));
  return Object.fromEntries(
    [...body.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1] as string, m[2] as string]),
  );
}

const THEMES = {
  light: tokens(':root,\n:root[data-theme="light"]'),
  dark: tokens(':root[data-theme="dark"]'),
};

// [foreground, surface, minimum]: text 4.5:1 (1.4.3); control boundaries and the focus ring 3:1 (1.4.11)
const PAIRS: [string, string, number][] = [
  ["foreground", "background", 4.5],
  ["foreground", "muted", 4.5],
  ["muted-foreground", "background", 4.5],
  ["muted-foreground", "muted", 4.5],
  ["primary-foreground", "primary", 4.5],
  ["destructive", "background", 4.5],
  ["destructive", "muted", 4.5],
  ["input", "background", 3],
  ["ring", "background", 3],
  ["primary", "background", 3],
];

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === "test" ? [] : sourceFiles(path);
    return /\.(ts|tsx)$/.test(name) && !/\.(test|d)\.tsx?$/.test(name) ? [path] : [];
  });
}

const PALETTE =
  "red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|slate|gray|zinc|neutral|stone|black|white";
const RAW_COLOUR = new RegExp(
  `\\b(?:bg|text|border|ring|outline|divide|fill|stroke|from|via|to|shadow|accent|caret|decoration|placeholder)-(?:${PALETTE})\\b|#[0-9a-fA-F]{3,8}\\b|\\b(?:rgba?|hsla?|oklch|oklab|lab|lch)\\(|-\\[#`,
);

function mediaStub(dark: boolean) {
  const listeners = new Set<() => void>();
  const query = {
    matches: dark,
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  };
  window.matchMedia = vi.fn(() => query as unknown as MediaQueryList);
  return {
    flip(next: boolean) {
      query.matches = next;
      listeners.forEach((fn) => {
        fn();
      });
    },
  };
}

const client = createApiClient({
  baseUrl: "http://panel.test",
  fetch: () =>
    Promise.resolve(new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 })),
});

function renderShell() {
  render(<App router={createAppRouter({ initialPath: "/does-not-exist" })} client={client} />);
  return screen.findByRole("heading", { level: 1, name: "Page not found" });
}

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset["theme"];
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("theme tokens", () => {
  it("defines the same tokens in light and dark", () => {
    expect(Object.keys(THEMES.dark).sort()).toEqual(
      Object.keys(THEMES.light)
        .filter((k) => k !== "radius")
        .sort(),
    );
  });

  for (const [name, set] of Object.entries(THEMES)) {
    it(`meets WCAG 2.2 AA contrast in the ${name} theme`, () => {
      const failures = PAIRS.flatMap(([fg, bg, min]) => {
        const ratio = contrast(set[fg] as string, set[bg] as string);
        return ratio >= min ? [] : [`${fg} on ${bg}: ${ratio.toFixed(2)} < ${String(min)}`];
      });
      expect(failures).toEqual([]);
    });
  }

  it("keeps raw colour values out of the components (tokens only)", () => {
    const files = sourceFiles(SRC);
    expect(files.length).toBeGreaterThan(10);
    const offenders = files.flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .flatMap((line, i) =>
          RAW_COLOUR.test(line) ? [`${file}:${String(i + 1)}: ${line.trim()}`] : [],
        ),
    );
    expect(offenders).toEqual([]);
  });

  it("contrast helper rejects a failing pair", () => {
    expect(contrast("oklch(0.8 0 0)", "oklch(1 0 0)")).toBeLessThan(3);
    expect(contrast("oklch(0 0 0)", "oklch(1 0 0)")).toBeCloseTo(21, 0);
  });
});

describe("theme choice", () => {
  it("follows the system setting until the owner picks a theme, and remembers the pick", async () => {
    const media = mediaStub(true);
    expect(applyTheme()).toBe("dark");
    await renderShell();
    const select = screen.getByLabelText("Theme");
    expect(select).toHaveValue("system");
    expect(document.documentElement.dataset["theme"]).toBe("dark");
    media.flip(false);
    expect(document.documentElement.dataset["theme"]).toBe("light");

    fireEvent.change(select, { target: { value: "dark" } });
    expect(document.documentElement.dataset["theme"]).toBe("dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    media.flip(false);
    expect(document.documentElement.dataset["theme"]).toBe("dark");

    fireEvent.change(select, { target: { value: "system" } });
    expect(document.documentElement.dataset["theme"]).toBe("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
  });

  it("restores a stored choice and ignores an unknown value", () => {
    mediaStub(false);
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    expect(applyTheme()).toBe("dark");
    window.localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    expect(applyTheme()).toBe("light");
  });
});

describe("keyboard use", () => {
  it("offers a skip link as the first stop that moves focus to the page content", async () => {
    mediaStub(false);
    await renderShell();
    const focusable = document.body.querySelectorAll<HTMLElement>(
      'a[href], button, select, input, textarea, [tabindex]:not([tabindex="-1"])',
    );
    const skip = screen.getByRole("link", { name: "Skip to main content" });
    expect(focusable[0]).toBe(skip);
    expect(skip).toHaveAttribute("href", "#main");
    const main = screen.getByRole("main");
    expect(main).toHaveAttribute("id", "main");
    // focusable by script (the skip target) without adding a tab stop
    expect(main).toHaveAttribute("tabindex", "-1");
    main.focus();
    expect(main).toHaveFocus();
  });

  it("shows a visible focus ring on every shared control", () => {
    for (const file of [
      "components/ui/button.tsx",
      "components/ui/input.tsx",
      "projects/shared.ts",
    ]) {
      expect(readFileSync(join(SRC, file), "utf8"), file).toContain("focus-visible:ring-2");
    }
  });
});

describe("axe audit", () => {
  it("passes the panel shell", async () => {
    mediaStub(false);
    await renderShell();
    await expectAccessible();
  });

  it("reports a critical finding (the audit is live)", async () => {
    render(
      <main>
        <button type="button" />
      </main>,
    );
    expect((await blockingFindings()).join("\n")).toMatch(/^critical button-name/);
  });
});
