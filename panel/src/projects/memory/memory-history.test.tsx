// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type MemoryNoteView,
  type MemoryOverview,
  type MemoryRevisionView,
  type ProjectRepoInfo,
  setCsrfToken,
} from "@/api/client";
import { sideBySide } from "@/projects/memory/editing";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.03 (docs/product/project-memory-tasks.md#p1903): the history drawer with the side-by-side diff of two
// revisions and their sources, "Restore this version" (a revert with a required reason), and Restore and
// Delete (typed-slug confirm) of an archived note.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

function note(slug: string, extra: Partial<MemoryNoteView> = {}): MemoryNoteView {
  return {
    slug,
    kind: "topic",
    status: "active",
    title: slug,
    summary: `Summary of ${slug}`,
    body: "",
    links: [],
    backlinks: [],
    as_of: null,
    supersedes: null,
    verified_at: null,
    review_by: null,
    revision: 1,
    confirmed_revision: 1,
    confirmed: true,
    updated_at: "2026-12-10T09:00:00Z",
    created_at: "2026-12-01T09:00:00+00:00",
    author_kind: "owner",
    client_name: null,
    stale: false,
    flags: [],
    linked_from: null,
    ...extra,
  };
}

function revision(
  n: number,
  body: string,
  extra: Partial<MemoryRevisionView> = {},
): MemoryRevisionView {
  return {
    revision: n,
    action: n === 1 ? "create" : "update",
    created_at: `2026-12-0${String(n)}T10:30:00Z`,
    author_kind: "owner",
    actor: "panel-session",
    client_name: null,
    reason: null,
    sources: [],
    reverted_from: null,
    status: "active",
    title: "Ads",
    summary: "Ad networks and naming",
    body,
    diff: "",
    ...extra,
  };
}

const R1 = "# Ads\n\nMeta only.\n";
const R2 = "# Ads\n\nMeta and Google Ads.\nTikTok paused in November.\n";
const R3 = "# Ads\n\nMeta and Google Ads.\nTikTok stopped for good.\n";

class FakeMemory {
  overview: MemoryOverview = {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "# Memory of Snap Notes",
    notes: [
      {
        slug: "ads",
        kind: "ads",
        status: "active",
        title: "Ads",
        summary: "Ad networks and naming",
        updated: "2026-12-03",
        flags: [],
        body_bytes: 60,
        author_kind: "agent",
        client_name: "Claude Code",
        revision: 3,
        confirmed_revision: null,
      },
    ],
    archived: [
      {
        slug: "old-tests",
        kind: "topic",
        status: "archived",
        title: "Old tests",
        summary: "Creative tests from the spring",
        updated: "2026-11-01",
        flags: [],
        body_bytes: 40,
        author_kind: "owner",
        client_name: null,
        revision: 1,
        confirmed_revision: null,
      },
    ],
    usage: {
      notes: 1,
      note_limit: 30,
      bytes_used: 60,
      bytes_limit: 80_000,
      pending_review: 0,
      to_review: 0,
    },
  };
  notes: Record<string, MemoryNoteView> = {
    ads: note("ads", {
      kind: "ads",
      title: "Ads",
      summary: "Ad networks and naming",
      body: R3,
      revision: 3,
      author_kind: "agent",
      client_name: "Claude Code",
    }),
    "old-tests": note("old-tests", { title: "Old tests", status: "archived", revision: 5 }),
  };
  repos: ProjectRepoInfo[] = [
    {
      repo: "acme/web",
      role: "backend",
      paths: [],
      default_branch: "main",
      connection_id: "github-1",
      connection_name: "Acme org",
      created_at: "2026-11-01T00:00:00Z",
    },
    {
      repo: "Acme/Snap",
      role: "app",
      paths: ["apps/ios"],
      default_branch: "release/2.x",
      connection_id: "github-1",
      connection_name: "Acme org",
      created_at: "2026-11-01T00:00:00Z",
    },
  ];
  revisions: MemoryRevisionView[] = [
    revision(3, R3, {
      author_kind: "agent",
      actor: "tok_7",
      client_name: "Claude Code",
      reason: "TikTok account closed",
      sources: ["sql:q_81f2", "repo:acme/snap:docs/ads.md", "TikTok UI", "conversation"],
    }),
    revision(2, R2, { reason: "Google Ads added" }),
    revision(1, R1),
  ];
  posts: { path: string; body: unknown }[] = [];
  conflict = false;
  deletes: string[] = [];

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
    if (path === "/api/projects/p-1/memory") return json(this.overview);
    if (path === "/api/projects/p-1/repos") return json(this.repos);
    if (path === "/api/github/connections") return json([]);
    if (path === "/api/projects/p-1/memory/notes/ads/revisions") {
      return json({
        provenance: "provenance: test",
        project_id: "p-1",
        slug: "ads",
        current_revision: this.revisions[0]?.revision ?? 0,
        revisions: this.revisions,
      });
    }
    const action = /^\/api\/projects\/p-1\/memory\/notes\/([^/]+)\/(revert|restore|archive)$/.exec(
      path,
    );
    if (action !== null && request.method === "POST") {
      const body: unknown = await request.json();
      this.posts.push({ path, body });
      if (this.conflict)
        return json(
          {
            detail: {
              code: "memory_conflict",
              message: "The note changed: its current revision is r4.",
            },
          },
          409,
        );
      const slug = action[1] ?? "";
      const current = this.notes[slug];
      if (current === undefined)
        return json({ detail: { code: "memory_not_found", message: "gone" } }, 404);
      const written = { ...current, revision: current.revision + 1, status: "active" as const };
      return json({
        provenance: "provenance: test",
        project_id: "p-1",
        action: action[2],
        note: written,
      });
    }
    const one = /^\/api\/projects\/p-1\/memory\/notes\/([^/]+)$/.exec(path);
    if (one !== null && request.method === "DELETE") {
      this.deletes.push(`${one[1] ?? ""}?${url.searchParams.toString()}`);
      return new Response(null, { status: 204 });
    }
    if (one !== null) {
      const found = this.notes[one[1] ?? ""];
      if (found === undefined)
        return json({ detail: { code: "memory_not_found", message: "no such note" } }, 404);
      return json({ provenance: "provenance: test", project_id: "p-1", notes: [found] });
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

function renderAt(fake: FakeMemory, path: string) {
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

describe("sideBySide", () => {
  it("pairs a removed line with its replacement and keeps unchanged lines on both sides", () => {
    expect(sideBySide("a\nold\nc", "a\nnew\nextra\nc")).toEqual([
      { left: "a", right: "a", change: "same" },
      { left: "old", right: "new", change: "changed" },
      { left: null, right: "extra", change: "added" },
      { left: "c", right: "c", change: "same" },
    ]);
    expect(sideBySide("a\ngone", "a")).toEqual([
      { left: "a", right: "a", change: "same" },
      { left: "gone", right: null, change: "removed" },
    ]);
  });
});

describe("Memory tab: history drawer", () => {
  it("opens from the reader's History action and keeps the drawer in the URL", async () => {
    const router = renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads");
    const reader = await screen.findByRole("article", { name: "Ads" });
    const actions = within(reader).getByRole("group", { name: "Note actions" });
    const history = within(actions).getByRole("link", { name: "History" });
    expect(history).toHaveAttribute("href", "/projects/p-1/memory?note=ads&history=true");
    fireEvent.click(history);
    expect(await screen.findByRole("dialog", { name: "History of Ads" })).toBeInTheDocument();
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ note: "ads", history: true });
    });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ note: "ads" });
    });
  });

  it("opens on the revision the URL names, so a History row's View diff shows that revision (P24.19)", async () => {
    const router = renderAt(
      new FakeMemory(),
      "/projects/p-1/memory?note=ads&history=true&revision=2",
    );
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    expect(await within(drawer).findByRole("heading", { name: "Revision r2" })).toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: "r2 · update" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(within(drawer).getByRole("list", { name: "Changes from r1 to r2" })).toBeInTheDocument();
    expect(router.state.location.search).toEqual({ note: "ads", history: true, revision: 2 });
    // another choice in the drawer still works
    fireEvent.click(within(drawer).getByRole("button", { name: "r3 · update" }));
    expect(await within(drawer).findByRole("heading", { name: "Revision r3" })).toBeInTheDocument();
  });

  it("opens on the current revision when the URL's revision is malformed or not kept", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads&history=true&revision=9");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    expect(await within(drawer).findByRole("heading", { name: "Revision r3" })).toBeInTheDocument();
    cleanup();
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads&history=true&revision=x");
    const again = await screen.findByRole("dialog", { name: "History of Ads" });
    expect(await within(again).findByRole("heading", { name: "Revision r3" })).toBeInTheDocument();
  });

  it("lists the revisions newest first and diffs two revisions side by side", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    const list = await within(drawer).findByRole("list", { name: "Revisions" });
    const items = within(list)
      .getAllByRole("listitem")
      .filter((li) => li.parentElement === list);
    expect(items.map((li) => li.querySelector("button")?.textContent)).toEqual([
      "r3 · update",
      "r2 · update",
      "r1 · create",
    ]);
    // number, date, author and client, reason, sources
    expect(items[0]).toHaveTextContent("2026-12-03 10:30 UTC · by Claude Code");
    expect(items[0]).toHaveTextContent("Reason: TikTok account closed");
    expect(items[1]).toHaveTextContent("by you");
    const sources = within(items[0] as HTMLElement).getByRole("list", { name: "Sources of r3" });
    const sql = within(sources).getByRole("link", { name: "sql:q_81f2" });
    expect(new URL(sql.getAttribute("href") ?? "", "http://x").searchParams.get("sql")).toBe(
      "-- sql:q_81f2: an agent's query ID; MIA keeps no copy of its SQL\n",
    );
    expect(sql.getAttribute("href")).toMatch(/^\/data\?/);
    // P19 review r1 (P19-R0-10): the console opens on the note's project, not on all projects
    expect(new URL(sql.getAttribute("href") ?? "", "http://x").searchParams.get("project")).toBe(
      "p-1",
    );
    // P19.10: a `repo:` source keeps the cited repository and file path in the Repos tab's URL
    const repo = within(sources).getByRole("link", { name: "repo:acme/snap:docs/ads.md" });
    const repoHref = new URL(repo.getAttribute("href") ?? "", "http://x");
    expect(repoHref.pathname).toBe("/projects/p-1/repos");
    expect(repoHref.searchParams.get("repo")).toBe("acme/snap");
    expect(repoHref.searchParams.get("path")).toBe("docs/ads.md");
    expect(within(sources).queryByRole("link", { name: "TikTok UI" })).toBeNull();
    expect(within(sources).getByText("TikTok UI")).toBeInTheDocument();
    // P24.69: the default source reads in words; a source the agent typed stays verbatim
    expect(within(sources).getByText("the conversation with the agent")).toBeInTheDocument();
    expect(within(sources).queryByText("conversation")).toBeNull();

    // P24.05 (X-11): the diff is inline by default; side by side is an option
    const inline = within(drawer).getByRole("list", { name: "Changes from r2 to r3" });
    expect(
      Array.from(inline.querySelectorAll("[data-op='-'], [data-op='+']")).map(
        (l) => l.lastElementChild?.textContent,
      ),
    ).toEqual(["Removed: TikTok paused in November.", "Added: TikTok stopped for good."]);
    fireEvent.click(within(drawer).getByRole("button", { name: "Side by side" }));
    expect(within(drawer).getByRole("button", { name: "Side by side" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    // the current revision is chosen first: r2 on the left, r3 on the right
    const table = within(drawer).getByRole("table", { name: "Changes from r2 to r3" });
    const changed = Array.from(table.querySelectorAll("tbody tr[data-change='changed']"));
    expect(changed).toHaveLength(1);
    const [left, right] = Array.from(changed[0]?.querySelectorAll("td") ?? []);
    expect(left).toHaveTextContent("TikTok paused in November.");
    expect(right).toHaveTextContent("TikTok stopped for good.");
    expect(within(drawer).getByText("This is the current version.")).toBeInTheDocument();

    // choosing r2 compares it with r1
    fireEvent.click(within(list).getByRole("button", { name: "r2 · update" }));
    const older = within(drawer).getByRole("table", { name: "Changes from r1 to r2" });
    const rows = Array.from(older.querySelectorAll("tbody tr"));
    const pairs = rows
      .filter((tr) => tr.getAttribute("data-change") !== "same")
      .map((tr) => Array.from(tr.querySelectorAll("td")).map((td) => td.textContent));
    expect(pairs).toEqual([
      ["Removed: Meta only.", "Added: Meta and Google Ads."],
      ["", "Added: TikTok paused in November."],
    ]);
    // the first revision has nothing before it
    fireEvent.click(within(list).getByRole("button", { name: "r1 · create" }));
    expect(
      within(drawer).getByRole("table", { name: "Revision r1, the first one" }),
    ).toBeInTheDocument();
    await expectAccessible(document.body);
  });

  it("renders an inline diff of non-Latin text with the client that wrote it (P24.05)", async () => {
    const fake = new FakeMemory();
    fake.revisions = [
      revision(2, "# Ads\n\n\u0412\u044b\u0440\u0443\u0447\u043a\u0430 \u2014 \u6771\u4eac\n", {
        author_kind: "agent",
        client_name: "Claude Desktop",
      }),
      revision(1, "# Ads\n\n\u6771\u4eac\n"),
    ];
    renderAt(fake, "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    const inline = await within(drawer).findByRole("list", { name: "Changes from r1 to r2" });
    const added = inline.querySelector("[data-op='+']");
    expect(added).toHaveTextContent(
      "Added: \u0412\u044b\u0440\u0443\u0447\u043a\u0430 \u2014 \u6771\u4eac",
    );
    expect(inline.querySelector("[data-op='-']")).toHaveTextContent("Removed: \u6771\u4eac");
    const list = within(drawer).getByRole("list", { name: "Revisions" });
    expect(list).toHaveTextContent("by Claude Desktop");
    await expectAccessible(document.body);
  });

  it("says what history means when a note has no revision kept yet", async () => {
    const fake = new FakeMemory();
    fake.revisions = [];
    renderAt(fake, "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    expect(
      await within(drawer).findByText(
        "No revisions kept yet. Every later change by you or an agent is kept here as a revision.",
      ),
    ).toBeInTheDocument();
    expect(within(drawer).queryByRole("list", { name: "Revisions" })).toBeNull();
  });

  it("restores a version only with a reason and sends the chosen revision and the current base", async () => {
    const fake = new FakeMemory();
    renderAt(fake, "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    fireEvent.click(await within(drawer).findByRole("button", { name: "r1 · create" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Restore this version" }));
    const submit = within(drawer).getByRole("button", { name: "Restore r1" });
    fireEvent.click(submit);
    expect(await within(drawer).findByRole("alert")).toHaveTextContent(
      "Say why you restore this version.",
    );
    expect(fake.posts).toEqual([]);
    fireEvent.change(within(drawer).getByLabelText("Why restore this version?"), {
      target: { value: "  Google Ads was never launched  " },
    });
    fireEvent.click(submit);
    expect(await within(drawer).findByRole("status")).toHaveTextContent("Restored r1 as r4.");
    expect(fake.posts).toEqual([
      {
        path: "/api/projects/p-1/memory/notes/ads/revert",
        body: { revision: 1, base_revision: 3, reason: "Google Ads was never launched" },
      },
    ]);
  });

  it("shows the server's refusal when the note moved on and keeps the reason", async () => {
    const fake = new FakeMemory();
    fake.conflict = true;
    renderAt(fake, "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    fireEvent.click(await within(drawer).findByRole("button", { name: "r2 · update" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Restore this version" }));
    const reason = within(drawer).getByLabelText("Why restore this version?");
    fireEvent.change(reason, { target: { value: "back to r2" } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Restore r2" }));
    expect(await within(drawer).findByRole("alert")).toHaveTextContent(
      "The note changed: its current revision is r4.",
    );
    expect(reason).toHaveValue("back to r2");
    expect(within(drawer).queryByRole("status")).toBeNull();
  });
});

describe("Memory tab: archived notes", () => {
  it("restores an archived note at its current revision", async () => {
    const fake = new FakeMemory();
    renderAt(fake, "/projects/p-1/memory?note=old-tests");
    const reader = await screen.findByRole("article", { name: "Old tests" });
    const actions = within(reader).getByRole("group", { name: "Note actions" });
    expect(within(actions).queryByRole("link", { name: "Edit" })).toBeNull();
    fireEvent.click(within(actions).getByRole("button", { name: "Restore" }));
    await waitFor(() => {
      expect(fake.posts).toEqual([
        { path: "/api/projects/p-1/memory/notes/old-tests/restore", body: { base_revision: 5 } },
      ]);
    });
  });

  it("deletes an archived note only after its slug is typed", async () => {
    const fake = new FakeMemory();
    const router = renderAt(fake, "/projects/p-1/memory?note=old-tests");
    const reader = await screen.findByRole("article", { name: "Old tests" });
    fireEvent.click(within(reader).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete old-tests for good?" });
    const confirm = within(dialog).getByRole("button", { name: "Delete note" });
    expect(confirm).toBeDisabled();
    const input = within(dialog).getByLabelText("Type the note's slug");
    fireEvent.change(input, { target: { value: "old" } });
    expect(confirm).toBeDisabled();
    fireEvent.change(input, { target: { value: "old-tests" } });
    expect(confirm).toBeEnabled();
    await expectAccessible(document.body);
    fireEvent.click(confirm);
    await waitFor(() => {
      expect(fake.deletes).toEqual(["old-tests?base_revision=5"]);
    });
    await waitFor(() => {
      expect(router.state.location.search).toEqual({});
    });
  });

  it("offers no Delete on an active note", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads");
    const reader = await screen.findByRole("article", { name: "Ads" });
    expect(within(reader).queryByRole("button", { name: "Delete" })).toBeNull();
    expect(within(reader).getByRole("button", { name: "Archive" })).toBeInTheDocument();
  });
});

// P19.10 (docs/product/project-memory-tasks.md#p1910-review): a `repo:<owner/name>:<path>` source opens the
// Repos tab on the cited repository and file, not the generic tab with only the project.
describe("Memory tab: repository sources (P19.10)", () => {
  it("opens the Repos tab with the cited repository marked and the file linked on GitHub", async () => {
    const router = renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    const sources = await within(drawer).findByRole("list", { name: "Sources of r3" });
    fireEvent.click(within(sources).getByRole("link", { name: "repo:acme/snap:docs/ads.md" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/projects/p-1/repos");
    });
    expect(router.state.location.search).toEqual({ repo: "acme/snap", path: "docs/ads.md" });

    const cited = await screen.findByRole("region", { name: "Cited file" });
    expect(cited).toHaveTextContent("docs/ads.md in Acme/Snap");
    // GitHub names are case-insensitive: the bound repository's canonical name and default branch are used
    expect(within(cited).getByRole("link", { name: "Open docs/ads.md on GitHub" })).toHaveAttribute(
      "href",
      "https://github.com/Acme/Snap/blob/release/2.x/docs/ads.md",
    );
    const table = screen.getByRole("table", { name: "Repositories of this project" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.getAttribute("aria-current"))).toEqual([null, "true"]);
    expect(rows[1]).toHaveTextContent("Acme/Snap");
    await expectAccessible(document.body);
  });

  it("keeps a colon inside the file path and encodes each path segment for GitHub", async () => {
    const fake = new FakeMemory();
    const first = fake.revisions[0];
    if (first !== undefined) first.sources = ["repo:acme/snap:lib/a b:c#1.dart"];
    renderAt(fake, "/projects/p-1/memory?note=ads&history=true");
    const drawer = await screen.findByRole("dialog", { name: "History of Ads" });
    const link = await within(drawer).findByRole("link", {
      name: "repo:acme/snap:lib/a b:c#1.dart",
    });
    const href = new URL(link.getAttribute("href") ?? "", "http://x");
    expect(href.searchParams.get("repo")).toBe("acme/snap");
    expect(href.searchParams.get("path")).toBe("lib/a b:c#1.dart");
    fireEvent.click(link);
    const cited = await screen.findByRole("region", { name: "Cited file" });
    expect(within(cited).getByRole("link", { name: /on GitHub$/ })).toHaveAttribute(
      "href",
      "https://github.com/Acme/Snap/blob/release/2.x/lib/a%20b%3Ac%231.dart",
    );
  });

  it("says so when the cited repository is not connected to the project", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/repos?repo=other%2Fapp&path=lib%2Fpaywall.dart");
    const cited = await screen.findByRole("region", { name: "Cited file" });
    expect(cited).toHaveTextContent(
      "lib/paywall.dart in other/app, which is not connected to this project.",
    );
    expect(within(cited).queryByRole("link")).toBeNull();
    const table = screen.getByRole("table", { name: "Repositories of this project" });
    expect(table.querySelector("[aria-current]")).toBeNull();
  });

  it("ignores a malformed repository, and a path that leaves the repository", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/repos?repo=not-a-repo&path=lib%2Fx.dart");
    await screen.findByRole("table", { name: "Repositories of this project" });
    expect(screen.queryByRole("region", { name: "Cited file" })).toBeNull();
    cleanup();

    renderAt(new FakeMemory(), "/projects/p-1/repos?repo=acme%2Fsnap&path=..%2F.env");
    const cited = await screen.findByRole("region", { name: "Cited file" });
    expect(cited).toHaveTextContent("Acme/Snap");
    expect(cited).not.toHaveTextContent(".env");
    expect(within(cited).queryByRole("link")).toBeNull();
  });
});
