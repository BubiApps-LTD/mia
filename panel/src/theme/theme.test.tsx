// SPDX-License-Identifier: AGPL-3.0-only

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";

import { App } from "@/app";
import { createApiClient } from "@/api/client";
import { createAppRouter } from "@/router";
import { blockingFindings, expectAccessible } from "@/test/axe";
import { contrast } from "@/test/contrast";
import { applyTheme, followSystemTheme, THEME_STORAGE_KEY } from "@/theme/theme";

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

// [foreground, surface, minimum]: text 4.5:1 (1.4.3); control boundaries, the focus ring and status
// dots 3:1 (1.4.11). The ADR-0035 pairs of ui-stack §4.3. Token math holds for flat fills; thin
// strokes are checked as drawn by e2e/contrast-rendered.spec.ts.
const TEXT = 4.5;
const NON_TEXT = 3;
const PAIRS: [string, string, number][] = [
  ...["background", "card", "muted", "popover"].map((bg): [string, string, number] => [
    "foreground",
    bg,
    TEXT,
  ]),
  ["card-foreground", "card", TEXT],
  ["popover-foreground", "popover", TEXT],
  ...["background", "card", "muted", "popover"].map((bg): [string, string, number] => [
    "muted-foreground",
    bg,
    TEXT,
  ]),
  ["primary-foreground", "primary", TEXT],
  ["primary", "background", TEXT],
  ["primary", "card", TEXT],
  ["secondary-foreground", "secondary", TEXT],
  ["accent-foreground", "accent", TEXT],
  ["destructive", "background", TEXT],
  ["destructive", "card", TEXT],
  ["destructive", "muted", TEXT],
  ["destructive", "destructive-soft", TEXT],
  ["destructive-foreground", "destructive", TEXT],
  ...(["success", "warning", "info"] as const).flatMap((s): [string, string, number][] => [
    [s, "background", TEXT],
    [s, "card", TEXT],
    [s, `${s}-soft`, TEXT],
  ]),
  ["sidebar-foreground", "sidebar", TEXT],
  ["sidebar-accent-foreground", "sidebar-accent", TEXT],
  ["sidebar-accent-foreground", "sidebar", TEXT],
  ["sidebar-primary-foreground", "sidebar-primary", TEXT],
  // P24.67: the sidebar count badge, bone on ink in both themes
  ["sidebar", "sidebar-foreground", TEXT],
  ...["background", "card", "popover", "muted"].map((bg): [string, string, number] => [
    "input",
    bg,
    NON_TEXT,
  ]),
  ["ring", "background", NON_TEXT],
  ["ring", "card", NON_TEXT],
  ["sidebar-ring", "sidebar", NON_TEXT],
  ["primary", "card", NON_TEXT],
  ["brand", "card", NON_TEXT],
  // the active segment (V-19): its text, and its 2 px primary underline against the muted track
  ["foreground", "segment-active", TEXT],
  ["primary", "muted", NON_TEXT],
  ["primary", "segment-active", NON_TEXT],
  // provider marks (P13.03; V-27, P13.23): every mark on the one theme-neutral tile
  ["mark-ink", "mark-tile", NON_TEXT],
  // P13.28 (R-17): helper text on a hovered row, a secondary chip and the active segment; the filled
  // destructive button (Disconnect) in its own deep-red pair, white text in both themes
  ["muted-foreground", "accent", TEXT],
  ["muted-foreground", "secondary", TEXT],
  ["muted-foreground", "segment-active", TEXT],
  ["destructive-solid-foreground", "destructive-solid", TEXT],
];

// Decorative separation (no WCAG minimum; O-01 "very hard to see"): card and tile edges and the
// hover step must stay visible. 1.5 clears the 1.18-1.26:1 the owner rejected (rendered-contrast §4).
const DECORATIVE: [string, string, number][] = [
  ["border", "background", 1.5],
  ["border", "card", 1.5],
  ["border", "popover", 1.4],
  ["accent", "popover", 1.15],
  ["sidebar-border", "sidebar", 1.3],
  // the active segment is a lighter step than its track in both themes, never darker (V-19)
  ["segment-active", "muted", 1.1],
];

function sourceFiles(dir: string, pattern = /\.(ts|tsx)$/): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === "test" ? [] : sourceFiles(path, pattern);
    return pattern.test(name) && !/\.(test|d)\.tsx?$/.test(name) ? [path] : [];
  });
}

// Provider marks are third-party files kept as delivered (ADR-0035): the only place in panel/src
// where a colour value may live outside the token blocks.
const MARKS_DIR = join(SRC, "sources", "marks");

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

/** A media stub that answers each query on its own: the phone-width query and the dark-scheme query. */
function phoneMedia(dark: boolean) {
  const listeners = new Set<() => void>();
  const scheme = {
    matches: dark,
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  };
  const other = (matches: boolean) => ({
    matches,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
  window.matchMedia = vi.fn(
    (q: string) =>
      (q.includes("prefers-color-scheme")
        ? scheme
        : other(q.includes("max-width"))) as unknown as MediaQueryList,
  );
  return {
    flip(next: boolean) {
      scheme.matches = next;
      listeners.forEach((fn) => {
        fn();
      });
    },
    listeners,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const signedIn = createApiClient({
  baseUrl: "http://panel.test",
  fetch: (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    const path = new URL(request.url).pathname;
    if (path === "/api/auth/status") {
      return Promise.resolve(
        json({ setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "c" }),
      );
    }
    if (path === "/api/activity") return Promise.resolve(json({ events: [], next_cursor: null }));
    if (path === "/api/setup") return Promise.resolve(json({ completed: true }));
    if (path === "/api/projects" || path === "/api/connections") return Promise.resolve(json([]));
    if (path === "/api/actions") return Promise.resolve(json({ actions: [] }));
    return Promise.resolve(json({ detail: "Not Found" }, 404));
  },
});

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
        expect(set[fg], `--${fg}`).toBeDefined();
        expect(set[bg], `--${bg}`).toBeDefined();
        const ratio = contrast(set[fg] as string, set[bg] as string);
        return ratio >= min ? [] : [`${fg} on ${bg}: ${ratio.toFixed(2)} < ${String(min)}`];
      });
      expect(failures).toEqual([]);
    });

    it(`keeps surfaces, edges and the hover step apart in the ${name} theme`, () => {
      const failures = DECORATIVE.flatMap(([fg, bg, min]) => {
        const ratio = contrast(set[fg] as string, set[bg] as string);
        return ratio >= min ? [] : [`${fg} on ${bg}: ${ratio.toFixed(2)} < ${String(min)}`];
      });
      expect(failures).toEqual([]);
    });
  }

  // P13.28 (R-17): status pills were 11-12 px grey-on-grey; the pill text is 12 px (text-xs) and its
  // muted pair is in PAIRS above; nothing in the panel draws text below 12 px
  it("keeps status pills and every text at 12 px or more", () => {
    const badge = readFileSync(join(SRC, "components", "ui", "badge.tsx"), "utf8");
    expect(badge).toMatch(/rounded-full[^"]* text-xs /);
    const tiny = /\btext-\[(?:[0-9]|1[01])(?:\.\d+)?px\]|\btext-\[0?\.[0-6]\d*rem\]|\btext-2xs\b/;
    const offenders = sourceFiles(SRC).filter((path) => tiny.test(readFileSync(path, "utf8")));
    expect(offenders).toEqual([]);
  });

  // P24.67 (ADR-0057): the solid pair is the destructive button's alone; a status pill is a wash
  it("draws the filled destructive button with the solid pair and every pill as a wash (R-17)", () => {
    const controls = readFileSync(join(SRC, "theme", "controls.ts"), "utf8");
    expect(controls).toContain("bg-destructive-solid text-destructive-solid-foreground");
    const badge = readFileSync(join(SRC, "components", "ui", "badge.tsx"), "utf8");
    expect(badge).not.toContain("destructive-solid");
    expect(badge).toContain("border-destructive/40 bg-destructive-soft text-destructive");
    // white text on the fill in both themes, never the dark theme's light red
    for (const set of Object.values(THEMES)) {
      expect(set["destructive-solid-foreground"]).toBe("oklch(1 0 0)");
    }
  });

  // P24.67 (ADR-0057): brass fills only what the owner acts on. Status, counts, selections and
  // completed steps use neutral or status tokens; these are the only primary marks in panel/src.
  it("solid primary marks only primary actions (ADR-0057)", () => {
    const ALLOWED: Record<string, string[]> = {
      // the primary button, and the checked switch track
      "theme/controls.ts": [
        "bg-primary",
        "not-disabled:hover:bg-primary/90",
        "data-[state=checked]:border-primary",
        "data-[state=checked]:bg-primary",
      ],
      "components/ui/checkbox.tsx": [
        "data-[state=checked]:border-primary",
        "data-[state=checked]:bg-primary",
      ],
      // the skip link is an action
      "routes/root.tsx": ["bg-primary"],
      // tab underlines: the line tab, and the aria-current bottom border of the page tabs
      "components/ui/tabs.tsx": ["after:bg-primary"],
      "projects/project-page.tsx": ["aria-[current=page]:border-primary"],
      "settings/settings-page.tsx": ["aria-[current=page]:border-primary"],
    };
    const MARK =
      /[^\s"'`{}()]*\b(?:bg-primary|bg-sidebar-primary|border-primary|ring-primary)(?:\/\d+)?(?![\w-])/g;
    const offenders = sourceFiles(SRC).flatMap((path) => {
      const rel = path.slice(SRC.length + 1);
      const allowed = ALLOWED[rel] ?? [];
      return [...readFileSync(path, "utf8").matchAll(MARK)]
        .map((m) => m[0])
        .filter((mark) => !allowed.includes(mark))
        .map((mark) => `${rel}: ${mark}`);
    });
    expect(offenders).toEqual([]);
  });

  it("defines every ADR-0035 semantic token", () => {
    const required = [
      "card",
      "popover",
      "secondary",
      "accent",
      "brand",
      "success",
      "success-soft",
      "warning",
      "warning-soft",
      "info",
      "info-soft",
      "destructive-soft",
      "destructive-foreground",
      "destructive-solid",
      "destructive-solid-foreground",
      "overlay",
      "sidebar",
      "sidebar-foreground",
      "sidebar-primary",
      "sidebar-primary-foreground",
      "sidebar-accent",
      "sidebar-accent-foreground",
      "sidebar-border",
      "sidebar-ring",
    ];
    for (const set of Object.values(THEMES)) {
      expect(required.filter((k) => !(k in set))).toEqual([]);
    }
    // every token is usable as a Tailwind colour utility
    for (const key of Object.keys(THEMES.dark)) {
      expect(CSS, key).toContain(`--color-${key}: var(--${key});`);
    }
  });

  it("keeps the rendered-contrast values: page, edge and control boundary (O-01)", () => {
    expect(
      contrast(THEMES.light["card"] as string, THEMES.light["background"] as string),
    ).toBeGreaterThan(1.08);
    expect(
      contrast(THEMES.dark["card"] as string, THEMES.dark["background"] as string),
    ).toBeGreaterThan(1.1);
    expect(
      contrast(THEMES.dark["popover"] as string, THEMES.dark["card"] as string),
    ).toBeGreaterThan(1.05);
    // 2 px control boundaries in every shared control, never 1 px
    const controls = readFileSync(join(SRC, "theme/controls.ts"), "utf8");
    expect(controls).toContain('CONTROL_BOUNDARY_CLASS = "border-2 border-input bg-card"');
    const oneP = sourceFiles(SRC).flatMap((file) =>
      /\bborder border-input\b/.test(readFileSync(file, "utf8")) ? [file] : [],
    );
    expect(oneP).toEqual([]);
    expect(CSS).toMatch(/input\[type="radio"\] \{[^}]*border: 2px solid var\(--input\)/);
  });

  it("keeps raw colour values out of the components (tokens only)", () => {
    const files = sourceFiles(SRC, /\.(ts|tsx|svg)$/).filter((f) => !f.startsWith(MARKS_DIR + "/"));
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

  it("exempts only the provider marks folder from the raw-colour test", () => {
    // the marks do carry vendor colours, so the exemption is real and nothing else is exempt
    const marks = readdirSync(MARKS_DIR).filter((f) => f.endsWith(".svg"));
    expect(marks.length).toBeGreaterThan(10);
    expect(marks.some((f) => RAW_COLOUR.test(readFileSync(join(MARKS_DIR, f), "utf8")))).toBe(true);
    const svgElsewhere = sourceFiles(SRC, /\.svg$/).filter((f) => !f.startsWith(MARKS_DIR + "/"));
    expect(svgElsewhere.filter((f) => RAW_COLOUR.test(readFileSync(f, "utf8")))).toEqual([]);
  });

  it("draws every provider mark on one theme-neutral tile, monochrome ones in black (ADR-0035, V-27)", () => {
    // AppLovin forbids recolouring and AppsFlyer allows black or white only: black on the white tile
    expect(THEMES.light["mark-ink"]).toBe("oklch(0 0 0)");
    expect(THEMES.dark["mark-ink"]).toBe("oklch(0 0 0)");
    // the same white tile in both themes, so monochrome and multi-colour marks read as one set
    expect(THEMES.light["mark-tile"]).toBe("oklch(1 0 0)");
    expect(THEMES.dark["mark-tile"]).toBe("oklch(1 0 0)");
  });

  it("marks the active segment with the token fill and a 2 px primary underline (V-19)", () => {
    const tabs = readFileSync(join(SRC, "components/ui/tabs.tsx"), "utf8");
    expect(tabs).toContain(
      "group-data-[variant=default]/tabs-list:data-[state=active]:bg-segment-active",
    );
    expect(tabs).toContain(
      "group-data-[variant=default]/tabs-list:data-[state=active]:shadow-[inset_0_-2px_0_var(--color-primary)]",
    );
    // lighter than the track in both themes (the old dark pill was darker than its track, ~1.1:1)
    const lightness = (value: string | undefined) =>
      Number(/oklch\(([\d.]+)/.exec(value ?? "")?.[1]);
    for (const set of Object.values(THEMES)) {
      expect(lightness(set["segment-active"])).toBeGreaterThan(lightness(set["muted"]));
    }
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
    const stop = followSystemTheme();
    onTestFinished(stop);
    await renderShell();
    // P13.22 (V-14): outside the shell the theme is a sun/moon switch, not a native select
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(document.documentElement.dataset["theme"]).toBe("dark");
    media.flip(false);
    expect(document.documentElement.dataset["theme"]).toBe("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();

    fireEvent.click(await screen.findByRole("button", { name: "Switch to dark theme" }));
    expect(document.documentElement.dataset["theme"]).toBe("dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    media.flip(false);
    expect(document.documentElement.dataset["theme"]).toBe("dark");

    fireEvent.click(await screen.findByRole("button", { name: "Switch to light theme" }));
    expect(document.documentElement.dataset["theme"]).toBe("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("follows the system setting on a phone-width shell with the sidebar closed (P24.37)", async () => {
    const media = phoneMedia(false);
    applyTheme();
    const stop = followSystemTheme();
    try {
      render(<App router={createAppRouter({ initialPath: "/activity" })} client={signedIn} />);
      await screen.findByRole("heading", { level: 1, name: "Activity" });
      // the drawer is closed: the account menu (and its theme choice) is not mounted
      expect(screen.queryByRole("button", { name: /theme/i })).toBeNull();
      expect(document.documentElement.dataset["theme"]).toBe("light");
      media.flip(true);
      expect(document.documentElement.dataset["theme"]).toBe("dark");
      media.flip(false);
      expect(document.documentElement.dataset["theme"]).toBe("light");

      // a stored pick wins over the system setting
      window.localStorage.setItem(THEME_STORAGE_KEY, "light");
      media.flip(true);
      expect(document.documentElement.dataset["theme"]).toBe("light");

      // a pick made in another tab applies here too
      window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
      window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
      expect(document.documentElement.dataset["theme"]).toBe("dark");
    } finally {
      stop();
    }
    expect(media.listeners.size).toBe(0);
  });

  it("starts following the system setting once, from the entry point (P24.37)", () => {
    const main = readFileSync(join(SRC, "main.tsx"), "utf8");
    expect(main).toMatch(/applyTheme\(\);\s*followSystemTheme\(\);/);
    const theme = readFileSync(join(SRC, "theme", "theme.ts"), "utf8");
    // the hook no longer listens on its own: only followSystemTheme registers the media listener
    expect(theme.match(/addEventListener\("change"/g)).toHaveLength(1);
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
    const controls = readFileSync(join(SRC, "theme/controls.ts"), "utf8");
    expect(controls).toContain("focus-visible:ring-2 focus-visible:ring-ring");
    for (const name of ["INPUT_CLASS", "SELECT_CLASS", "BUTTON_BASE_CLASS"]) {
      expect(controls, name).toMatch(new RegExp(`${name} =[^;]*\\$\\{FOCUS_RING_CLASS\\}`));
    }
    for (const [file, name] of [
      ["components/ui/button.tsx", "BUTTON_BASE_CLASS"],
      ["components/ui/input.tsx", "INPUT_CLASS"],
      ["projects/shared.ts", "SELECT_CLASS"],
    ] as const) {
      expect(readFileSync(join(SRC, file), "utf8"), file).toMatch(
        new RegExp(
          `import \\{[^}]*\\b${name}\\b[^}]*\\} from "@/theme/controls"|export \\{ ${name} \\} from "@/theme/controls"`,
        ),
      );
    }
    expect(CSS).toContain("outline: 2px solid var(--ring);");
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
