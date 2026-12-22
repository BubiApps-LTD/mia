// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { activeNav, crumbsFor, NAV_GROUPS } from "@/shell/nav";

// P24.01: the sidebar of ADR-0060 ("Sitemap and labels"), groups as the P24.01 spec names them.

describe("navigation model (ADR-0060)", () => {
  it("has the ADR-0060 labels, paths and groups in order", () => {
    expect(NAV_GROUPS.map((g) => [g.label, g.items.map((i) => [i.label, i.to])])).toEqual([
      [
        "Work",
        [
          ["Home", "/"],
          ["Approvals", "/actions"],
          ["Activity", "/activity"],
        ],
      ],
      [
        "Data",
        [
          ["Projects", "/projects"],
          ["Data", "/data"],
        ],
      ],
      [
        "Setup",
        [
          ["Connections", "/connections"],
          ["Agents & access", "/agents"],
        ],
      ],
      ["System", [["Settings", "/settings/general"]]],
    ]);
  });

  it("writes 'Agents & access' with the ampersand and has no 'Needs project assignment' item", () => {
    const labels = NAV_GROUPS.flatMap((g) => g.items.map((i) => i.label));
    expect(labels).toContain("Agents & access");
    expect(labels.some((l) => /needs/i.test(l) || /assignment/i.test(l))).toBe(false);
    expect(labels).not.toContain("Agents");
  });

  it("marks one sidebar item per path", () => {
    expect(activeNav("/")).toBe("home");
    expect(activeNav("/projects")).toBe("projects");
    expect(activeNav("/projects/p-1/apps")).toBe("projects");
    expect(activeNav("/activity")).toBe("activity");
    expect(activeNav("/actions")).toBe("approvals");
    expect(activeNav("/connections/unassigned")).toBe("connections");
    expect(activeNav("/agents")).toBe("agents");
    expect(activeNav("/nope")).toBeNull();
  });

  it("gives the new pages their breadcrumbs and links project crumbs to /projects", () => {
    expect(crumbsFor("/").map((c) => c.label)).toEqual(["Home"]);
    expect(crumbsFor("/projects").map((c) => c.label)).toEqual(["Projects"]);
    expect(crumbsFor("/activity").map((c) => c.label)).toEqual(["Activity"]);
    expect(crumbsFor("/agents").map((c) => c.label)).toEqual(["Agents & access"]);
    expect(crumbsFor("/projects/p-1/memory")[0]).toEqual({
      label: "Projects",
      link: { to: "/projects" },
    });
  });
});
