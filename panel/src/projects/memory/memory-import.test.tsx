// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type MemoryImportReport,
  type MemoryOverview,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.07 (docs/product/project-memory-tasks.md#p1907): the Memory tab imports a zip of Markdown files. The
// owner uploads it, reads the dry-run table (accepted, refused with rule and line, renamed) and applies it;
// nothing is written by the check.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

const ROWS: MemoryImportReport["rows"] = [
  {
    path: "../x.md",
    slug: null,
    outcome: "refuse",
    renamed: false,
    held: false,
    revision: null,
    line: null,
    rule: "memory_import",
    message: "memory_import: a path with .. is refused; give paths inside the vault",
  },
  {
    path: "CLAUDE.md",
    slug: "claude",
    outcome: "create",
    renamed: true,
    held: false,
    revision: 1,
    line: null,
    rule: null,
    message: null,
  },
  {
    path: "leak.md",
    slug: "leak",
    outcome: "refuse",
    renamed: false,
    held: false,
    revision: null,
    line: 8,
    rule: "secret",
    message: "memory_screen: refused, secret in body line 3.",
  },
];

class FakeImport {
  overview: MemoryOverview = {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "# Memory of Snap Notes",
    notes: [],
    archived: [],
    usage: {
      notes: 0,
      note_limit: 30,
      bytes_used: 0,
      bytes_limit: 80_000,
      pending_review: 0,
      to_review: 0,
    },
  };
  imports: { dryRun: string | null; type: string | null; csrf: string | null; size: number }[] = [];
  overviewReads = 0;
  /** When set, the next import answer waits for it. */
  hold: Promise<void> | null = null;

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: async (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        return this.handle(request);
      },
      csrfToken: getCsrfToken,
    });
  }

  private async handle(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname;
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (path === "/api/system") return json({ name: "MIA", version: "1.0.0" });
    if (path === "/api/setup") return json({ completed: true, master_key_downloadable: false });
    if (path === "/api/projects") return json([PROJECT]);
    if (path === "/api/projects/p-1")
      return json({ project: PROJECT, bindings: [], connections: [] });
    if (path === "/api/actions") return json({ pending_approval: 0, proposals: [] });
    if (path === "/api/projects/p-1/memory") {
      this.overviewReads += 1;
      return json(this.overview);
    }
    if (path === "/api/projects/p-1/memory/import" && request.method === "POST") {
      const body = await request.arrayBuffer();
      const dryRun = url.searchParams.get("dry_run");
      const hold = this.hold;
      this.hold = null;
      if (hold !== null) await hold;
      this.imports.push({
        dryRun,
        type: request.headers.get("Content-Type"),
        csrf: request.headers.get("X-CSRF-Token"),
        size: body.byteLength,
      });
      const report: MemoryImportReport = {
        provenance: "provenance: test",
        dry_run: dryRun === "true",
        accepted: 1,
        refused: 2,
        skipped: 0,
        renamed: 1,
        rows: ROWS,
      };
      return json(report);
    }
    return json({ detail: `not in this fake: ${request.method} ${path}` }, 404);
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderAt(fake: FakeImport, path: string) {
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={fake.client()} />);
  return router;
}

beforeEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
});

describe("Memory tab: import", () => {
  it("checks a zip with a dry run, shows the table and applies it", async () => {
    const fake = new FakeImport();
    renderAt(fake, "/projects/p-1/memory");
    fireEvent.click(await screen.findByRole("button", { name: "Import Markdown" }));
    const region = await screen.findByRole("region", { name: "Import Markdown" });
    const check = within(region).getByRole("button", { name: "Check" });
    expect(check).toBeDisabled();

    const zip = new File([new Uint8Array([80, 75, 3, 4, 1, 2, 3])], "vault.zip", {
      type: "application/zip",
    });
    fireEvent.change(within(region).getByLabelText("Zip file"), { target: { files: [zip] } });
    fireEvent.click(check);

    expect(await within(region).findByRole("status")).toHaveTextContent(
      "1 would be imported, 2 refused, 0 skipped, 1 renamed.",
    );
    expect(fake.imports).toEqual([{ dryRun: "true", type: "application/zip", csrf: "c", size: 7 }]);
    const rows = within(region).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0]?.textContent)).toEqual([
      "../x.md",
      "CLAUDE.md",
      "leak.md",
    ]);
    expect(rows[0]).toHaveTextContent("Refused");
    expect(rows[0]).toHaveTextContent("memory_import: memory_import: a path with .. is refused");
    expect(rows[1]).toHaveTextContent("New note");
    expect(rows[1]).toHaveTextContent("renamed to claude");
    expect(rows[2]).toHaveTextContent("secret (line 8)");
    await expectAccessible(document.body);

    const reads = fake.overviewReads;
    fireEvent.click(within(region).getByRole("button", { name: "Apply" }));
    await waitFor(() => {
      expect(within(region).getByRole("status")).toHaveTextContent("1 imported, 2 refused");
    });
    expect(fake.imports.map((i) => i.dryRun)).toEqual(["true", "false"]);
    expect(within(region).queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(fake.overviewReads).toBeGreaterThan(reads); // the index reloads with the imported notes
    });
  });

  it("never applies a zip other than the one it checked", async () => {
    // P19 review r1 (P19-R0-4): picking zip B while A's check ran enabled Apply for B on A's report
    const fake = new FakeImport();
    let release = () => {};
    fake.hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    renderAt(fake, "/projects/p-1/memory");
    fireEvent.click(await screen.findByRole("button", { name: "Import Markdown" }));
    const region = await screen.findByRole("region", { name: "Import Markdown" });
    const picker = within(region).getByLabelText("Zip file");
    const a = new File([new Uint8Array(7)], "a.zip", { type: "application/zip" });
    const b = new File([new Uint8Array(9)], "b.zip", { type: "application/zip" });
    fireEvent.change(picker, { target: { files: [a] } });
    fireEvent.click(within(region).getByRole("button", { name: "Check" }));
    await waitFor(() => {
      expect(picker).toBeDisabled();
    });
    fireEvent.change(picker, { target: { files: [b] } });
    release();
    await waitFor(() => {
      expect(picker).toBeEnabled();
    });
    expect(fake.imports.map((i) => i.size)).toEqual([7]);
    const apply = within(region).queryByRole("button", { name: "Apply" });
    if (apply !== null) {
      expect(apply).toBeDisabled();
      fireEvent.click(apply);
    }
    expect(fake.imports.map((i) => i.dryRun)).toEqual(["true"]);

    // checking B and applying sends B
    fireEvent.click(within(region).getByRole("button", { name: "Check" }));
    fireEvent.click(await within(region).findByRole("button", { name: "Apply" }));
    await waitFor(() => {
      expect(fake.imports.map((i) => [i.dryRun, i.size])).toEqual([
        ["true", 7],
        ["true", 9],
        ["false", 9],
      ]);
    });
  });

  it("refuses a zip over 2 MB before sending it", async () => {
    const fake = new FakeImport();
    renderAt(fake, "/projects/p-1/memory");
    fireEvent.click(await screen.findByRole("button", { name: "Import Markdown" }));
    const region = await screen.findByRole("region", { name: "Import Markdown" });
    const big = new File([new Uint8Array(2_000_001)], "big.zip", { type: "application/zip" });
    fireEvent.change(within(region).getByLabelText("Zip file"), { target: { files: [big] } });
    fireEvent.click(within(region).getByRole("button", { name: "Check" }));
    expect(await within(region).findByRole("alert")).toHaveTextContent("larger than 2 MB");
    expect(fake.imports).toEqual([]);
    fireEvent.click(within(region).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "Import Markdown" })).not.toBeInTheDocument();
  });
});
