// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type MemoryIndexNote,
  type MemoryNoteView,
  type ActivityPage,
  type MemoryOverview,
  setCsrfToken,
} from "@/api/client";
import { renderMarkdown } from "@/projects/memory/markdown";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.01: the project's Memory tab (docs/panel/panel.md#memory-tab): the index grouped by kind with the
// author mark and badges, the usage line, search, and the reader with its sanitizing Markdown renderer.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

function row(slug: string, kind: string, extra: Partial<MemoryIndexNote> = {}): MemoryIndexNote {
  return {
    slug,
    kind,
    status: "active",
    title: slug.charAt(0).toUpperCase() + slug.slice(1).replace(/-/g, " "),
    summary: `What the ${slug} note holds for this project`,
    updated: "2026-12-10",
    flags: [],
    body_bytes: 400,
    author_kind: "owner",
    client_name: null,
    revision: 1,
    confirmed_revision: 1,
    ...extra,
  };
}

const ADS_BODY = [
  "# Ads",
  "",
  "## Networks",
  "",
  "- **Meta** and Google Ads, named as in [[campaign-naming|the naming note]].",
  "- See the [network docs](https://example.com/docs) and [a local file](file:///etc/passwd).",
  "",
  '<script>window.hacked = true</script><img src="https://evil.example/x.png" onerror="alert(1)">',
  "",
  "![tracking pixel](https://evil.example/pixel.png)",
  "",
  "```",
  "<b>not bold</b>",
  "```",
].join("\n");

function view(slug: string, extra: Partial<MemoryNoteView> = {}): MemoryNoteView {
  return {
    slug,
    kind: "topic",
    status: "active",
    title: slug,
    summary: `Summary of ${slug}`,
    body: `# ${slug}\n\nPlain text.\n`,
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

class FakeMemory {
  overview: MemoryOverview = {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "# Memory of Snap Notes",
    notes: [
      row("ads", "ads", {
        title: "Ads",
        author_kind: "agent",
        client_name: "Claude Code",
        flags: ["unconfirmed", "pending review"],
      }),
      row("overview", "overview", { title: "Overview" }),
      row("campaign-naming", "topic", {
        title: "Campaign naming",
        author_kind: "agent",
        client_name: "Cursor",
        flags: ["changed since confirmed", "stale"],
      }),
      row("runlog", "runlog", { title: "Runlog", author_kind: "system", client_name: null }),
    ],
    archived: [row("old-tests", "topic", { title: "Old tests", status: "archived" })],
    usage: {
      notes: 4,
      note_limit: 30,
      bytes_used: 38_400,
      bytes_limit: 80_000,
      pending_review: 1,
      to_review: 3,
    },
  };
  notes: Record<string, MemoryNoteView> = {
    ads: view("ads", {
      kind: "ads",
      title: "Ads",
      body: ADS_BODY,
      links: ["campaign-naming"],
      backlinks: ["overview"],
      revision: 3,
      confirmed_revision: null,
      confirmed: false,
      author_kind: "agent",
      client_name: "Claude Code",
      flags: ["unconfirmed", "pending review"],
    }),
    "campaign-naming": view("campaign-naming", {
      title: "Campaign naming",
      body: "# Campaign naming\n\nNames follow `<network>-<country>`.\n",
      backlinks: ["ads"],
    }),
  };
  searches: string[] = [];
  requests: string[] = [];
  /** The project's memory events on the Activity stream (`GET /api/activity?kind=memory`). */
  changes: ActivityPage["events"] = [];
  activity: URL[] = [];

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        return Promise.resolve(this.handle(request));
      },
      csrfToken: getCsrfToken,
    });
  }

  private handle(request: Request): Response {
    const url = new URL(request.url);
    const path = url.pathname;
    this.requests.push(`${request.method} ${path}`);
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
    if (path === "/api/activity") {
      this.activity.push(url);
      return json({ events: this.changes, next_cursor: null });
    }
    if (path === "/api/projects/p-1/memory/search") {
      const q = url.searchParams.get("q") ?? "";
      this.searches.push(q);
      const hits = q.toLowerCase().includes("naming")
        ? [
            {
              slug: "campaign-naming",
              kind: "topic",
              status: "active",
              title: "Campaign naming",
              summary: "How campaigns are named",
              updated: "2026-12-10",
              line: "Names follow the naming scheme.",
            },
          ]
        : [];
      return json({ provenance: "provenance: test", project_id: "p-1", query: q, hits });
    }
    const note = /^\/api\/projects\/p-1\/memory\/notes\/([^/]+)$/.exec(path);
    if (note !== null) {
      const found = this.notes[note[1] ?? ""];
      if (found === undefined)
        return json({ detail: { code: "memory_not_found", message: "no such note" } }, 404);
      return json({ provenance: "provenance: test", project_id: "p-1", notes: [found] });
    }
    return json({ detail: `not in this fake: ${path}` }, 404);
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

describe("Memory tab: index", () => {
  it("groups the notes by kind with hubs first, then topics and archived", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory");
    const index = await screen.findByRole("navigation", { name: "Memory notes" });
    const groups = within(index).getAllByRole("heading", { level: 3 });
    // P24.05: the runlog has its own view, so the Notes index holds hubs, topics and archived notes
    expect(groups.map((h) => h.textContent)).toEqual(["Hubs", "Topics", "Archived"]);
    const hubs = within(index).getByRole("list", { name: "Hubs" });
    // hubs in their fixed order (overview before ads), whatever order the rows came in
    expect(
      within(hubs)
        .getAllByRole("link")
        .map((l) => l.getAttribute("href")),
    ).toEqual(["/projects/p-1/memory?note=overview", "/projects/p-1/memory?note=ads"]);
    const archived = within(index).getByRole("list", { name: "Archived" });
    expect(within(archived).getByRole("link", { name: /Old tests/ })).toBeInTheDocument();
  });

  it("shows each row's summary, updated date, author mark and badges", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory");
    const index = await screen.findByRole("navigation", { name: "Memory notes" });
    const ads = within(index).getByRole("link", { name: /^Ads/ });
    expect(ads).toHaveTextContent("What the ads note holds for this project");
    expect(ads).toHaveTextContent("Updated 2026-12-10");
    expect(ads).toHaveTextContent("by Claude Code");
    expect(ads).toHaveTextContent("Unconfirmed");
    expect(ads).toHaveTextContent("Pending review");
    const naming = within(index).getByRole("link", { name: /^Campaign naming/ });
    expect(naming).toHaveTextContent("by Cursor");
    expect(naming).toHaveTextContent("Changed since confirmed");
    expect(naming).toHaveTextContent("Needs review"); // the "stale" flag
    const overview = within(index).getByRole("link", { name: /^Overview/ });
    expect(overview).toHaveTextContent("by you");
  });

  it("keeps the usage line in the tab footer and warns only past 80 % (P24.05, X-13)", async () => {
    const fake = new FakeMemory();
    renderAt(fake, "/projects/p-1/memory");
    // P24.69: the count includes the runlog, and the line says so
    const line = await screen.findByText(
      "38,400 of 80,000 bytes · 4 of 30 notes, the runlog included",
    );
    const footer = screen.getByRole("region", { name: "Memory usage" });
    expect(footer).toContainElement(line);
    // the footer comes after the notes, not ahead of them
    const index = screen.getByRole("searchbox", { name: "Search notes" });
    expect(index.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByTestId("memory-usage-bar")).toBeNull();
    expect(within(footer).queryByRole("status")).toBeNull();
    cleanup();
    const full = new FakeMemory();
    full.overview.usage = { ...full.overview.usage, bytes_used: 66_000 };
    renderAt(full, "/projects/p-1/memory");
    expect(
      await screen.findByText("66,000 of 80,000 bytes · 4 of 30 notes, the runlog included"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("memory-usage-bar")).toHaveAttribute("data-level", "warning");
    expect(screen.getByRole("status")).toHaveTextContent("The memory is almost full.");
    cleanup();
    // without an active runlog note the line is the plain count
    const bare = new FakeMemory();
    bare.overview.notes = bare.overview.notes.filter((n) => n.kind !== "runlog");
    bare.overview.usage = { ...bare.overview.usage, notes: 3 };
    renderAt(bare, "/projects/p-1/memory");
    expect(await screen.findByText("38,400 of 80,000 bytes · 3 of 30 notes")).toBeInTheDocument();
    expect(screen.queryByText(/the runlog included/)).toBeNull();
  });

  it("searches the notes and lists the hits instead of the index", async () => {
    const fake = new FakeMemory();
    renderAt(fake, "/projects/p-1/memory");
    const search = await screen.findByRole("searchbox", { name: "Search notes" });
    fireEvent.change(search, { target: { value: "naming" } });
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getByRole("link", { name: /Campaign naming/ })).toHaveTextContent(
      "Names follow the naming scheme.",
    );
    expect(fake.searches).toContain("naming");
    expect(screen.queryByRole("list", { name: "Hubs" })).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "nothing here" } });
    expect(await screen.findByText("No matches for “nothing here”.")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "" } });
    expect(await screen.findByRole("list", { name: "Hubs" })).toBeInTheDocument();
  });

  it("shows the eight hub templates as Start with… cards when the memory is empty", async () => {
    const fake = new FakeMemory();
    fake.overview = { ...fake.overview, notes: [], archived: [] };
    // an empty memory has nothing to review: to_review counts held writes and flagged notes
    fake.overview.usage = {
      ...fake.overview.usage,
      notes: 0,
      bytes_used: 0,
      pending_review: 0,
      to_review: 0,
    };
    renderAt(fake, "/projects/p-1/memory");
    const cards = await screen.findByRole("list", { name: "Start with…" });
    expect(
      within(cards)
        .getAllByRole("heading", { level: 3 })
        .map((h) => h.textContent),
    ).toEqual([
      "Start with Overview",
      "Start with Product",
      "Start with Ads",
      "Start with Revenue",
      "Start with Data notes",
      "Start with Decisions",
      "Start with Glossary",
      "Start with Conventions",
    ]);
    expect(screen.queryByRole("navigation", { name: "Memory notes" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Export as Obsidian vault" }),
    ).not.toBeInTheDocument();
    await expectAccessible(document.body);
  });

  it("offers the memory as an Obsidian vault download (P19.06)", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory");
    const link = await screen.findByRole("link", { name: "Export as Obsidian vault" });
    expect(link).toHaveAttribute("href", "/api/projects/p-1/memory/export");
    expect(link).toHaveAttribute("download");
  });
});

describe("Memory tab: reader", () => {
  it("renders the note with its provenance, backlinks and actions, without script or image", async () => {
    const fake = new FakeMemory();
    fake.notes.ads = { ...(fake.notes.ads as MemoryNoteView), verified_at: "2026-12-09T08:00:00Z" };
    renderAt(fake, "/projects/p-1/memory?note=ads");
    const reader = await screen.findByRole("article", { name: "Ads" });
    // P24.69: 'facts checked' (was 'verified'), and the confirmation goes last, said as who
    const line = within(reader).getByText(/Revision r3/);
    expect(line).toHaveTextContent(
      /^Revision r3 · updated 2026-12-10 · by Claude Code · facts checked 2026-12-09 · not confirmed by you$/,
    );
    expect(line).not.toHaveTextContent(/verified/i);
    expect(within(reader).getByRole("heading", { name: "Networks" })).toBeInTheDocument();
    expect(within(reader).getByText("Meta").tagName).toBe("STRONG");
    // a script and an image in the body are never rendered as elements, only as text
    expect(document.querySelector("script")).toBeNull();
    expect(reader.querySelector("img")).toBeNull();
    expect(reader.querySelector("[onerror]")).toBeNull();
    expect(within(reader).getByText(/window\.hacked = true/)).toBeInTheDocument();
    expect(within(reader).getByText(/Image not shown: tracking pixel/)).toBeInTheDocument();
    expect(within(reader).getByText("<b>not bold</b>").tagName).toBe("CODE");
    // a web link opens in a new tab without the opener; a non-web link is plain text
    const docs = within(reader).getByRole("link", { name: "network docs" });
    expect(docs).toHaveAttribute("href", "https://example.com/docs");
    expect(docs).toHaveAttribute("target", "_blank");
    expect(docs).toHaveAttribute("rel", "noopener noreferrer");
    expect(within(reader).queryByRole("link", { name: "a local file" })).toBeNull();
    // backlinks and the actions
    const backlinks = within(reader).getByRole("list", { name: "Linked from" });
    expect(within(backlinks).getByRole("link", { name: "overview" })).toHaveAttribute(
      "href",
      "/projects/p-1/memory?note=overview",
    );
    const actions = within(reader).getByRole("group", { name: "Note actions" });
    expect(within(actions).getByRole("button", { name: "Archive" })).toBeInTheDocument();
    // P24.69: Confirm comes first among the note actions
    const names = (group: HTMLElement) =>
      Array.from(group.querySelectorAll("a, button")).map((el) => el.textContent);
    expect(names(actions)).toEqual(["Confirm", "Edit", "History", "Archive"]);
    await expectAccessible(document.body);
    cleanup();
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=campaign-naming");
    const confirmed = await screen.findByRole("article", { name: "Campaign naming" });
    expect(within(confirmed).getByText(/Revision r1/)).toHaveTextContent(/ · confirmed$/);
    expect(names(within(confirmed).getByRole("group", { name: "Note actions" }))).toEqual([
      "Edit",
      "History",
      "Archive",
    ]);
  });

  it("follows a [[wikilink]] to the linked note inside the app", async () => {
    const router = renderAt(new FakeMemory(), "/projects/p-1/memory?note=ads");
    const reader = await screen.findByRole("article", { name: "Ads" });
    const link = within(reader).getByRole("link", { name: "the naming note" });
    expect(link).toHaveAttribute("href", "/projects/p-1/memory?note=campaign-naming");
    expect(link).not.toHaveAttribute("target");
    fireEvent.click(link);
    expect(await screen.findByRole("article", { name: "Campaign naming" })).toBeInTheDocument();
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ note: "campaign-naming" });
    });
    // the index row of the open note is marked current
    const index = screen.getByRole("navigation", { name: "Memory notes" });
    expect(within(index).getByRole("link", { name: /^Campaign naming/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("says so when the note does not exist", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory?note=nope");
    expect(await screen.findByText("no such note")).toBeInTheDocument();
  });
});

function memoryEvent(
  id: number,
  summary: string,
  extra: Partial<ActivityPage["events"][number]> = {},
): ActivityPage["events"][number] {
  return {
    event_id: `memory:${String(id).padStart(12, "0")}`,
    at: "2026-12-21T14:02:00Z",
    kind: "memory",
    actor_kind: "agent",
    actor: "Claude Desktop",
    projects: [{ project_id: "p-1", name: "Snap Notes" }],
    summary,
    error: false,
    ...extra,
  };
}

describe("Memory tab: views (P24.05)", () => {
  it("splits the tab into Notes, Brief, Runlog and History, Notes first and current", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory");
    const views = await screen.findByRole("navigation", { name: "Memory views" });
    const links = within(views).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(["Notes", "Brief", "Runlog", "History"]);
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/projects/p-1/memory",
      "/projects/p-1/memory?view=brief",
      "/projects/p-1/memory?view=runlog",
      "/projects/p-1/memory?view=history",
    ]);
    expect(within(views).getByRole("link", { name: "Notes" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expectAccessible(document.body);
  });

  it("Brief shows what an agent gets at the start of a conversation", async () => {
    const fake = new FakeMemory();
    fake.overview.brief = "# Memory of Snap Notes\n\n- Выручка — 東京 first.\n";
    renderAt(fake, "/projects/p-1/memory?view=brief");
    const brief = await screen.findByRole("region", { name: "Brief" });
    expect(within(brief).getByText(/start of every conversation/)).toBeInTheDocument();
    expect(within(brief).getByText("Выручка — 東京 first.")).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Memory notes" })).toBeNull();
  });

  it("Runlog lists the runlog pages and opens the newest", async () => {
    const fake = new FakeMemory();
    fake.notes.runlog = view("runlog", {
      kind: "runlog",
      title: "Runlog",
      body: "# Runlog\n\n- 2026-12-21 Claude Desktop: checked the ads note.\n",
      author_kind: "system",
    });
    renderAt(fake, "/projects/p-1/memory?view=runlog");
    const pages = await screen.findByRole("list", { name: "Runlog pages" });
    expect(within(pages).getByRole("link", { name: /^Runlog/ })).toHaveAttribute(
      "href",
      "/projects/p-1/memory?view=runlog&note=runlog",
    );
    const reader = await screen.findByRole("article", { name: "Runlog" });
    expect(within(reader).getByText(/checked the ads note/)).toBeInTheDocument();
  });

  it("History lists the project's memory changes across notes with a link to each diff (X-10)", async () => {
    const fake = new FakeMemory();
    fake.changes = [
      memoryEvent(7, "edited ads (revision 3)"),
      memoryEvent(6, "created campaign-naming (revision 1)", {
        actor_kind: "admin",
        actor: "Admin",
        at: "2026-12-20T09:30:00Z",
      }),
      memoryEvent(5, "Memory update of ads held for review", {
        event_id: "memory_held:mp-1",
      }),
    ];
    renderAt(fake, "/projects/p-1/memory?view=history");
    const list = await screen.findByRole("list", { name: "Memory changes" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("Claude Desktop");
    expect(rows[0]).toHaveTextContent("edited ads (revision 3)");
    expect(rows[0]).toHaveTextContent("2026-12-21 14:02 UTC");
    expect(
      within(rows[0] as HTMLElement).getByRole("link", { name: "View diff of ads" }),
    ).toHaveAttribute("href", "/projects/p-1/memory?note=ads&history=true&revision=3");
    expect(
      within(rows[1] as HTMLElement).getByRole("link", { name: "View diff of campaign-naming" }),
    ).toHaveAttribute("href", "/projects/p-1/memory?note=campaign-naming&history=true&revision=1");
    // a held write is decided in Approvals, so it links there, not to a diff
    expect(within(rows[2] as HTMLElement).queryByRole("link", { name: /View diff/ })).toBeNull();
    expect(
      within(rows[2] as HTMLElement).getByRole("link", { name: "Review in Approvals" }),
    ).toHaveAttribute("href", "/actions");
    // one read, scoped to this project and to memory events
    const read = fake.activity[0];
    expect(read?.searchParams.get("project")).toBe("p-1");
    expect(read?.searchParams.get("kind")).toBe("memory");
  });

  it("History says so when nothing changed yet", async () => {
    renderAt(new FakeMemory(), "/projects/p-1/memory?view=history");
    expect(await screen.findByText("No memory changes in this project yet")).toBeInTheDocument();
  });
});

describe("renderMarkdown", () => {
  function html(markdown: string): HTMLElement {
    const { container } = render(<div>{renderMarkdown(markdown, { wikilink: (s) => s })}</div>);
    return container;
  }

  it("never makes raw HTML, javascript links or images into elements", () => {
    const root = html(
      '<iframe src="x"></iframe>\n\n[click](javascript:alert(1))\n\n![a](data:image/png;base64,AAAA)\n\n<a href="https://x">x</a>',
    );
    expect(root.querySelector("iframe, img, script")).toBeNull();
    expect(root.querySelector("a")).toBeNull();
    expect(root.textContent).toContain('<iframe src="x"></iframe>');
  });

  it("renders headings, lists, quotes, code and emphasis", () => {
    const root = html(
      "# Title\n\n1. first\n2. *second*\n\n> quoted `code`\n\n---\n\n- a\n- b\n\ntext with __bold__",
    );
    expect(root.querySelector("ol")?.children).toHaveLength(2);
    expect(root.querySelector("ol em")?.textContent).toBe("second");
    expect(root.querySelector("blockquote code")?.textContent).toBe("code");
    expect(root.querySelector("hr")).not.toBeNull();
    expect(root.querySelector("ul")?.children).toHaveLength(2);
    expect(root.querySelector("strong")?.textContent).toBe("bold");
  });
});
