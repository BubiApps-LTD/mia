// SPDX-License-Identifier: AGPL-3.0-only

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "@/app";
import { createAppRouter } from "@/router";
import {
  GO_TARGETS,
  goTargetFor,
  isTypingTarget,
  PALETTE_ACTIONS,
  paletteMatch,
} from "@/shell/palette";
import type { McpTab, ProjectInfo } from "@/api/client";
import { DEMO_PROJECTS, demoBody, demoClient } from "@/test/demo-api";
import { expectAccessible } from "@/test/axe";

// P24.08 (docs/panel/panel.md#command-palette): Ctrl K and ⌘ K open the palette from any signed-in page,
// G then a letter opens a page, the search matches names in any script, and no entry approves, applies or
// reveals a secret (U-02, U-08).

async function signedInAt(path: string) {
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={demoClient()} />);
  await screen.findByRole("navigation", { name: "Main" });
  await waitFor(() => {
    expect(router.state.status).toBe("idle");
  });
  return router;
}

function press(key: string, init: KeyboardEventInit = {}) {
  act(() => {
    fireEvent.keyDown(document.body, { key, ...init });
  });
}

async function openPalette(init: KeyboardEventInit = { ctrlKey: true }) {
  press("k", init);
  return screen.findByRole("dialog", { name: "Command palette" });
}

describe("command palette (P24.08)", () => {
  it("opens on Ctrl K and on ⌘ K, and closes on Escape", async () => {
    await signedInAt("/");
    const dialog = await openPalette({ ctrlKey: true });
    expect(within(dialog).getByRole("combobox")).toHaveFocus();
    press("Escape");
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Command palette" })).toBeNull();
    });
    await openPalette({ metaKey: true });
  });

  it("groups Needs you, Actions, Go to and Search, and passes axe", async () => {
    await signedInAt("/");
    const dialog = await openPalette();
    for (const group of ["Needs you", "Actions", "Go to", "Search"]) {
      expect(within(dialog).getByText(group)).toBeInTheDocument();
    }
    // a pending ad change and the held memory edit from the demo fixture reach the palette
    expect(
      await within(dialog).findByText("Ad change waits for your approval"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Memory edit held for your review")).toBeInTheDocument();
    const goTo = within(dialog).getByRole("group", { name: "Go to" });
    for (const target of GO_TARGETS) {
      expect(
        within(goTo).getByRole("option", { name: new RegExp(`^${target.label}`) }),
      ).toBeInTheDocument();
    }
    await expectAccessible(dialog);
  });

  it("opens an expiring access token on the Access tokens tab (P24.60)", async () => {
    const soon = new Date(Date.now() + 3 * 86_400_000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const mcp = demoBody("/api/mcp") as McpTab;
    const client = demoClient([], {
      "/api/mcp": {
        ...mcp,
        tokens: [{ ...mcp.tokens[0], token_id: "t-soon", name: "ci box", expires_at: soon }],
      },
    });
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} client={client} />);
    await screen.findByRole("navigation", { name: "Main" });
    const dialog = await openPalette();
    const option = await within(dialog).findByRole("option", {
      name: /^Access token ci box expires .* \(in 3 days\)/,
    });
    fireEvent.click(option);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/agents");
    });
    expect(router.state.location.search).toEqual({ section: "tokens" });
    expect(await screen.findByRole("tab", { name: "Access tokens" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("goes to Approvals on G then A, and does nothing on G then an unknown key", async () => {
    const router = await signedInAt("/projects");
    press("g");
    press("x");
    press("a"); // the sequence ended at the unknown key: a lone A is no sequence
    expect(router.state.location.pathname).toBe("/projects");
    press("g");
    press("a");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/actions");
    });
    press("g");
    press("y");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/activity");
    });
  });

  it("never starts a G sequence while the user types in a field", async () => {
    const router = await signedInAt("/projects");
    const field = document.createElement("input");
    document.body.append(field);
    act(() => {
      fireEvent.keyDown(field, { key: "g" });
      fireEvent.keyDown(field, { key: "a" });
    });
    expect(router.state.location.pathname).toBe("/projects");
    field.remove();
    expect(isTypingTarget(field)).toBe(true);
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    expect(isTypingTarget(checkbox)).toBe(false);
  });

  it("finds projects, connections and notes written in Cyrillic and Japanese", async () => {
    const router = await signedInAt("/");
    const dialog = await openPalette();
    const input = within(dialog).getByRole("combobox");
    fireEvent.change(input, { target: { value: "Москва" } });
    expect(await within(dialog).findByRole("option", { name: /^Москва Maps/ })).toBeInTheDocument();
    expect(
      await within(dialog).findByRole("option", { name: /^Москва pricing/ }),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole("option", { name: /^Kite Notes/ })).toBeNull();

    fireEvent.change(input, { target: { value: "東京" } });
    expect(
      await within(dialog).findByRole("option", { name: /^東京 Ads account\s*Connection$/ }),
    ).toBeInTheDocument();
    expect(
      await within(dialog).findByRole("option", { name: /^東京 launch plan/ }),
    ).toBeInTheDocument();
    // the alias finds its project
    expect(within(dialog).getByRole("option", { name: /^Москва Maps/ })).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("option", { name: /^東京 launch plan/ }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-moscow/memory");
    });
    expect(router.state.location.search).toEqual({ note: "tokyo-launch" });
  });

  it("has no entry that approves, applies or reveals as a command", async () => {
    await signedInAt("/");
    const dialog = await openPalette();
    await within(dialog).findByText("Ad change waits for your approval");
    const entries = within(dialog)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(entries.length).toBeGreaterThan(GO_TARGETS.length + PALETTE_ACTIONS.length);
    for (const text of entries) {
      expect(text).not.toMatch(/\b(approve|apply|applies|reveal)\b/i);
    }
  });
});

describe("project tabs and settings pages in the palette (P24.66)", () => {
  const MOSSY = {
    ...(DEMO_PROJECTS[0] as ProjectInfo),
    project_id: "p-garden",
    name: "Mossy Garden",
  };

  it("lists a Memory entry per project and Enter opens that project's Memory tab", async () => {
    const router = await signedInAt("/");
    const dialog = await openPalette();
    const input = within(dialog).getByRole("combobox");
    fireEvent.change(input, { target: { value: "mem" } });
    for (const project of DEMO_PROJECTS) {
      expect(
        await within(dialog).findByRole("option", {
          name: new RegExp(`^Memory\\s*Project tab · ${project.name}$`),
        }),
      ).toBeInTheDocument();
    }
    const selected = () =>
      within(dialog)
        .getAllByRole("option")
        .find((o) => o.getAttribute("aria-selected") === "true")?.textContent ?? "";
    for (let n = 0; n < 20 && selected() !== "MemoryProject tab · Kite Notes"; n++) {
      fireEvent.keyDown(input, { key: "ArrowDown" });
    }
    expect(selected()).toBe("MemoryProject tab · Kite Notes");
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-puzzle/memory");
    });
  });

  it("narrows 'sources mossy' to that project's Sources tab", async () => {
    const client = demoClient([], { "/api/projects": [...DEMO_PROJECTS, MOSSY] });
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} client={client} />);
    await screen.findByRole("navigation", { name: "Main" });
    const dialog = await openPalette();
    fireEvent.change(within(dialog).getByRole("combobox"), {
      target: { value: "sources mossy" },
    });
    const option = await within(dialog).findByRole("option", {
      name: /^Sources\s*Project tab · Mossy Garden$/,
    });
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
    fireEvent.click(option);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-garden/sources");
    });
  });

  it("finds a settings page by its name", async () => {
    const router = await signedInAt("/");
    const dialog = await openPalette();
    fireEvent.change(within(dialog).getByRole("combobox"), { target: { value: "backups" } });
    const option = await within(dialog).findByRole("option", { name: /^Backups\s*Settings$/ });
    fireEvent.click(option);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings/backups");
    });
  });

  it("matches a Cyrillic or Japanese project name or alias to its tabs", async () => {
    await signedInAt("/");
    const dialog = await openPalette();
    const input = within(dialog).getByRole("combobox");
    fireEvent.change(input, { target: { value: "москва overview" } });
    expect(
      await within(dialog).findByRole("option", { name: /^Overview\s*Project tab · Москва Maps$/ }),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
    fireEvent.change(input, { target: { value: "東京 sources" } });
    expect(
      await within(dialog).findByRole("option", { name: /^Sources\s*Project tab · Москва Maps$/ }),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole("option")).toHaveLength(1);
  });
});

describe("palette search match", () => {
  it("matches every word in any script and case, and matches all on an empty search", () => {
    expect(paletteMatch("project:p-moscow", "москва", ["Москва Maps"])).toBe(1);
    expect(paletteMatch("x", "東京 guide", ["Москва Maps", "東京 Guide"])).toBe(1);
    expect(paletteMatch("x", "東京 tokyo", ["東京 Guide"])).toBe(0);
    expect(paletteMatch("x", "   ", [])).toBe(1);
    // full-width letters fold to ASCII (NFKC)
    expect(paletteMatch("x", "ｋｉｔｅ", ["Kite Notes"])).toBe(1);
  });

  it("knows the eight G targets and no others", () => {
    expect(GO_TARGETS.map((t) => t.key).join("")).toBe("hayp dcks".replace(" ", ""));
    expect(goTargetFor("A")?.to).toBe("/actions");
    expect(goTargetFor("x")).toBeUndefined();
  });
});
