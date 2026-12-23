// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type MemoryIndexNote,
  type MemoryNoteView,
  type MemoryOverview,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.02: the Memory tab's note editor (docs/panel/panel.md#memory-tab): live byte counters at the same
// limits the server refuses at, server refusals next to the field they name, the conflict flow that never
// loses the typed text, `[[` autocomplete of the project's slugs and a draft that survives a reload.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

function row(slug: string, kind: string): MemoryIndexNote {
  return {
    slug,
    kind,
    status: "active",
    title: slug,
    summary: `What the ${slug} note holds for this project`,
    updated: "2026-12-10",
    flags: [],
    body_bytes: 100,
    author_kind: "owner",
    client_name: null,
    revision: 1,
    confirmed_revision: 1,
  };
}

function view(slug: string, extra: Partial<MemoryNoteView> = {}): MemoryNoteView {
  return {
    slug,
    kind: "topic",
    status: "active",
    title: "Campaign naming",
    summary: "How the campaigns of this app are named",
    body: "# Campaign naming\n\nNames follow `<network>-<country>`.\n",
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

interface Put {
  slug: string;
  body: Record<string, unknown>;
}

class FakeMemory {
  overview: MemoryOverview = {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "# Memory of Snap Notes",
    notes: [
      row("overview", "overview"),
      row("ads", "ads"),
      row("campaign-naming", "topic"),
      row("campaign-budgets", "topic"),
      row("runlog", "runlog"),
    ],
    archived: [],
    usage: {
      notes: 5,
      note_limit: 30,
      bytes_used: 500,
      bytes_limit: 80_000,
      pending_review: 0,
      to_review: 0,
    },
  };
  notes: Record<string, MemoryNoteView> = {
    "campaign-naming": view("campaign-naming"),
    ads: view("ads", { kind: "ads", title: "Ads", summary: "Networks and campaign structure" }),
  };
  puts: Put[] = [];
  /** Answers for the next PUTs, in order; an empty queue saves. */
  answers: { status: number; body: unknown }[] = [];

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
    const path = new URL(request.url).pathname;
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
    const note = /^\/api\/projects\/p-1\/memory\/notes\/([^/]+)$/.exec(path);
    if (note !== null) {
      const slug = note[1] ?? "";
      if (request.method === "PUT") {
        const body = (await request.json()) as Record<string, unknown>;
        this.puts.push({ slug, body });
        const answer = this.answers.shift();
        if (answer !== undefined) return json(answer.body, answer.status);
        const before = this.notes[slug];
        const saved = view(slug, {
          kind: String(body.kind),
          title: String(body.title),
          summary: String(body.summary),
          body: String(body.body),
          revision: (before?.revision ?? 0) + 1,
        });
        this.notes[slug] = saved;
        return json({
          provenance: "provenance: test",
          project_id: "p-1",
          action: before === undefined ? "create" : "update",
          note: saved,
        });
      }
      const found = this.notes[slug];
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

async function openEditor(fake: FakeMemory, slug = "campaign-naming") {
  const router = renderAt(fake, `/projects/p-1/memory?note=${slug}&edit=true`);
  const form = await screen.findByRole("form", { name: /^Edit / });
  return { router, form };
}

function type(field: HTMLElement, value: string) {
  fireEvent.change(field, { target: { value } });
}

beforeEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(() => {
  cleanup();
});

describe("Memory editor: counters", () => {
  it("counts title, summary and body in UTF-8 bytes against the server's limits", async () => {
    const { form } = await openEditor(new FakeMemory());
    const summary = within(form).getByRole("textbox", { name: "Summary" });
    type(summary, "a".repeat(100));
    expect(within(form).getByTestId("summary-count")).toHaveTextContent("100 / 100 B");
    expect(summary).toHaveAttribute("aria-invalid", "false");
    type(summary, "a".repeat(99) + "\u00e9"); // e-acute is two bytes in UTF-8: 101 B
    expect(within(form).getByTestId("summary-count")).toHaveTextContent("101 / 100 B");
    expect(summary).toHaveAttribute("aria-invalid", "true");
    type(summary, "too short");
    expect(within(form).getByTestId("summary-count")).toHaveTextContent("9 / 100 B");
    expect(summary).toHaveAttribute("aria-invalid", "true"); // under the 20 B minimum

    const title = within(form).getByRole("textbox", { name: "Title" });
    type(title, "t".repeat(80));
    expect(within(form).getByTestId("title-count")).toHaveTextContent("80 / 80 B");
    expect(title).toHaveAttribute("aria-invalid", "false");
    type(title, "t".repeat(81));
    expect(title).toHaveAttribute("aria-invalid", "true");

    // a topic note's body is at most 4,000 B; the hub "overview" would be 2,000 B
    const body = within(form).getByRole("textbox", { name: "Body" });
    // forty lines of 100 B (99 letters and the newline), so no line is over the 500 B line limit
    const full = `${"x".repeat(99)}\n`.repeat(40);
    type(body, full);
    expect(within(form).getByTestId("body-count")).toHaveTextContent("4,000 / 4,000 B");
    expect(body).toHaveAttribute("aria-invalid", "false");
    type(body, `${full}x`);
    expect(within(form).getByTestId("body-count")).toHaveTextContent("4,001 / 4,000 B");
    expect(body).toHaveAttribute("aria-invalid", "true");
  });

  it("marks body lines over 500 B by their line number", async () => {
    const { form } = await openEditor(new FakeMemory());
    const body = within(form).getByRole("textbox", { name: "Body" });
    type(body, `# Naming\n${"y".repeat(500)}\n${"z".repeat(501)}\nshort`);
    const long = within(form).getByRole("list", { name: "Lines over 500 B" });
    expect(
      within(long)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Line 3: 501 B"]);
    expect(body).toHaveAttribute("aria-invalid", "true");
  });

  it("uses the 2,000 B body limit of the overview hub", async () => {
    const fake = new FakeMemory();
    fake.notes.overview = view("overview", { kind: "overview", title: "Overview" });
    const { form } = await openEditor(fake, "overview");
    type(within(form).getByRole("textbox", { name: "Body" }), "o".repeat(2_001));
    expect(within(form).getByTestId("body-count")).toHaveTextContent("2,001 / 2,000 B");
  });
});

describe("Memory editor: saving", () => {
  it("saves with base_revision, then shows the note in the reader", async () => {
    const fake = new FakeMemory();
    const { router, form } = await openEditor(fake);
    type(within(form).getByRole("textbox", { name: "Body" }), "# Campaign naming\n\nNew rule.\n");
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("article", { name: "Campaign naming" })).toBeInTheDocument();
    expect(fake.puts).toHaveLength(1);
    expect(fake.puts[0]?.body).toMatchObject({
      kind: "topic",
      base_revision: 1,
      body: "# Campaign naming\n\nNew rule.\n",
    });
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ note: "campaign-naming" });
    });
    expect(window.sessionStorage.length).toBe(0); // the draft is gone once saved
  });

  it("keeps the note's as_of date and supersedes link when only the title changes", async () => {
    // P19 review r1 (P19-R0-3): the full replacement omitted both fields and the API stored them as null
    const fake = new FakeMemory();
    fake.notes["campaign-naming"] = view("campaign-naming", {
      as_of: "2026-11-30",
      supersedes: "old-naming",
    });
    const { form } = await openEditor(fake);
    type(within(form).getByRole("textbox", { name: "Title" }), "Campaign naming rules");
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(fake.puts).toHaveLength(1);
    });
    expect(fake.puts[0]?.body).toMatchObject({
      title: "Campaign naming rules",
      as_of: "2026-11-30",
      supersedes: "old-naming",
    });
  });

  it("shows a server refusal next to the field it names", async () => {
    const fake = new FakeMemory();
    fake.answers.push({
      status: 422,
      body: {
        detail: {
          code: "memory_screen",
          message:
            "memory_screen: refused, credential in summary line 1. credential: a credential shape; describe where it lives instead.",
        },
      },
    });
    const { form } = await openEditor(fake);
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    const summary = within(form).getByRole("textbox", { name: "Summary" });
    await waitFor(() => {
      expect(summary).toHaveAccessibleDescription(/credential in summary line 1/);
    });
    expect(within(form).getByRole("textbox", { name: "Body" })).not.toHaveAccessibleDescription(
      /credential/,
    );

    fake.answers.push({
      status: 422,
      body: {
        detail: {
          code: "memory_budget",
          message:
            "memory_budget: the body of 'campaign-naming' would be 4,100 B (~1,367 tokens); the limit for a 'topic' note is 4,000 B",
        },
      },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    const body = within(form).getByRole("textbox", { name: "Body" });
    await waitFor(() => {
      expect(body).toHaveAccessibleDescription(/the body of 'campaign-naming' would be 4,100 B/);
    });
    expect(summary).not.toHaveAccessibleDescription(/credential/); // the old refusal is gone
  });
});

describe("Memory editor: conflict", () => {
  function conflicted(fake: FakeMemory) {
    fake.answers.push({
      status: 409,
      body: {
        detail: {
          code: "memory_conflict",
          message:
            "memory_conflict: note 'campaign-naming' is at revision 2 (by agent), not at revision 1; read it again and write on top of revision 2",
        },
      },
    });
    // meanwhile an agent wrote revision 2
    fake.notes["campaign-naming"] = view("campaign-naming", {
      body: "# Campaign naming\n\nAn agent's line.\n",
      revision: 2,
      author_kind: "agent",
      client_name: "Claude Code",
    });
  }

  it("shows yours, current and the diff, keeps the typed text and saves it on top with Keep mine", async () => {
    const fake = new FakeMemory();
    const { form } = await openEditor(fake);
    conflicted(fake);
    const mine = "# Campaign naming\n\nMy typed line.\n";
    type(within(form).getByRole("textbox", { name: "Body" }), mine);
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));

    const conflict = await screen.findByRole("region", {
      name: "The note changed while you edited it",
    });
    expect(conflict).toHaveTextContent("Current: revision r2 by Claude Code");
    expect(within(conflict).getByLabelText("Yours")).toHaveTextContent("My typed line.");
    expect(within(conflict).getByLabelText("Current")).toHaveTextContent("An agent's line.");
    const diff = within(conflict).getByLabelText("Changes from current to yours");
    expect(diff).toHaveTextContent("- An agent's line.");
    expect(diff).toHaveTextContent("+ My typed line.");
    // the typed text is still in the editor
    expect(within(form).getByRole("textbox", { name: "Body" })).toHaveValue(mine);
    await expectAccessible(document.body);

    fireEvent.click(within(conflict).getByRole("button", { name: "Keep mine" }));
    expect(await screen.findByRole("article", { name: "Campaign naming" })).toBeInTheDocument();
    expect(fake.puts).toHaveLength(2);
    expect(fake.puts[1]?.body).toMatchObject({ base_revision: 2, body: mine });
  });

  it("shows only the changed lines with context and keeps yours and current in a closed disclosure (P24.05, X-12)", async () => {
    const fake = new FakeMemory();
    const { form } = await openEditor(fake);
    const filler = Array.from({ length: 12 }, (_, i) => `Shared line ${String(i + 1)}.`);
    const theirs = ["# Campaign naming", "", ...filler, "An agent's line.", ""].join("\n");
    conflicted(fake);
    fake.notes["campaign-naming"] = view("campaign-naming", {
      body: theirs,
      revision: 2,
      author_kind: "agent",
      client_name: "Claude Code",
    });
    const mine = ["# Campaign naming", "", ...filler, "Мой текст 東京.", ""].join("\n");
    type(within(form).getByRole("textbox", { name: "Body" }), mine);
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    const conflict = await screen.findByRole("region", {
      name: "The note changed while you edited it",
    });
    const diff = within(conflict).getByLabelText("Changes from current to yours");
    expect(diff).toHaveTextContent("- An agent's line.");
    expect(diff).toHaveTextContent("+ Мой текст 東京.");
    // two lines of context around the change, the rest folded into one count
    expect(diff).toHaveTextContent("Shared line 12.");
    expect(diff).toHaveTextContent("Shared line 11.");
    expect(diff).not.toHaveTextContent("Shared line 10.");
    expect(diff).not.toHaveTextContent("Shared line 1.");
    expect(diff).toHaveTextContent("15 unchanged lines"); // title, summary, heading, blanks and lines 1-10
    // the two full texts sit in one disclosure, closed until asked for
    const disclosure = within(conflict).getByText("Show yours and current side by side");
    const details = disclosure.closest("details");
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute("open");
    expect(details).toContainElement(within(conflict).getByLabelText("Yours"));
    expect(details).toContainElement(within(conflict).getByLabelText("Current"));
  });

  it("Take theirs loads the current revision into the editor", async () => {
    const fake = new FakeMemory();
    const { form } = await openEditor(fake);
    conflicted(fake);
    type(within(form).getByRole("textbox", { name: "Body" }), "mine\n");
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    const conflict = await screen.findByRole("region", {
      name: "The note changed while you edited it",
    });
    fireEvent.click(within(conflict).getByRole("button", { name: "Take theirs" }));
    await waitFor(() => {
      expect(within(form).getByRole("textbox", { name: "Body" })).toHaveValue(
        "# Campaign naming\n\nAn agent's line.\n",
      );
    });
    expect(
      screen.queryByRole("region", { name: "The note changed while you edited it" }),
    ).toBeNull();
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await screen.findByRole("article", { name: "Campaign naming" });
    expect(fake.puts[1]?.body).toMatchObject({ base_revision: 2 });
  });
});

describe("Memory editor: writing", () => {
  it("offers the project's slugs after [[ and completes the link", async () => {
    const { form } = await openEditor(new FakeMemory());
    const body = within(form).getByRole("textbox", { name: "Body" });
    type(body, "See [[camp");
    const options = within(form).getByRole("listbox", { name: "Link a note" });
    // the note being edited is not offered; the matches start with the typed letters
    expect(
      within(options)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["campaign-budgets"]);
    type(body, "See [[");
    expect(
      within(form)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["overview", "ads", "campaign-budgets", "runlog"]);
    fireEvent.keyDown(body, { key: "ArrowDown" });
    expect(within(form).getByRole("option", { name: "ads" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.keyDown(body, { key: "Enter" });
    expect(body).toHaveValue("See [[ads]]");
    expect(within(form).queryByRole("listbox", { name: "Link a note" })).toBeNull();
    type(body, "See [[ads]] and [[ov");
    fireEvent.click(within(form).getByRole("option", { name: "overview" }));
    expect(body).toHaveValue("See [[ads]] and [[overview]]");
    type(body, "See [[zzz");
    expect(within(form).queryByRole("listbox", { name: "Link a note" })).toBeNull();
  });

  it("keeps unsaved text across a reload and can discard it", async () => {
    const fake = new FakeMemory();
    const first = await openEditor(fake);
    type(within(first.form).getByRole("textbox", { name: "Body" }), "unsaved words\n");
    cleanup(); // the reload
    const { form } = await openEditor(fake);
    expect(within(form).getByRole("textbox", { name: "Body" })).toHaveValue("unsaved words\n");
    expect(screen.getByText("Unsaved text from earlier was restored.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard draft" }));
    expect(within(form).getByRole("textbox", { name: "Body" })).toHaveValue(
      "# Campaign naming\n\nNames follow `<network>-<country>`.\n",
    );
    expect(window.sessionStorage.length).toBe(0);
  });

  it("still edits when sessionStorage throws", async () => {
    const fake = new FakeMemory();
    const original = Object.getOwnPropertyDescriptor(window, "sessionStorage");
    Object.defineProperty(window, "sessionStorage", {
      configurable: true,
      get() {
        throw new Error("blocked");
      },
    });
    try {
      const { form } = await openEditor(fake);
      type(within(form).getByRole("textbox", { name: "Body" }), "still works\n");
      expect(within(form).getByRole("textbox", { name: "Body" })).toHaveValue("still works\n");
    } finally {
      if (original !== undefined) Object.defineProperty(window, "sessionStorage", original);
    }
  });

  it("previews the Markdown, inserts the kind's template and wraps the selection from the toolbar", async () => {
    const { form } = await openEditor(new FakeMemory());
    const body = within(form).getByRole<HTMLTextAreaElement>("textbox", { name: "Body" });
    type(body, "");
    fireEvent.click(within(form).getByRole("button", { name: "Insert the topic template" }));
    expect(body).toHaveValue("# Topic\n\n## Facts\n\n## Sources\n");
    type(body, "make this bold");
    body.setSelectionRange(10, 14);
    fireEvent.click(within(form).getByRole("button", { name: "Bold" }));
    expect(body).toHaveValue("make this **bold**");
    fireEvent.mouseDown(within(form).getByRole("tab", { name: "Preview" }));
    const preview = await within(form).findByRole("tabpanel", { name: "Preview" });
    expect(within(preview).getByText("bold").tagName).toBe("STRONG");
  });

  it("is reached from the reader's Edit action and shows Verified today checked", async () => {
    const fake = new FakeMemory();
    const router = renderAt(fake, "/projects/p-1/memory?note=campaign-naming");
    const reader = await screen.findByRole("article", { name: "Campaign naming" });
    fireEvent.click(within(reader).getByRole("link", { name: "Edit" }));
    const form = await screen.findByRole("form", { name: "Edit Campaign naming" });
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ note: "campaign-naming", edit: true });
    });
    const verified = within(form).getByRole("checkbox", { name: "Verified today" });
    expect(verified).toBeChecked();
    expect(verified).toHaveAccessibleDescription(/marks the note verified today/);
    await expectAccessible(document.body);
    fireEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByRole("article", { name: "Campaign naming" })).toBeInTheDocument();
  });

  it("creates a topic note with a slug and no base_revision", async () => {
    const fake = new FakeMemory();
    renderAt(fake, "/projects/p-1/memory");
    fireEvent.click(await screen.findByRole("link", { name: "New note" }));
    const form = await screen.findByRole("form", { name: "New note" });
    // existing hubs are not offered again
    const kind = within(form).getByRole("combobox", { name: "Kind" });
    const kinds = within(kind)
      .getAllByRole("option")
      .map((o) => (o as HTMLOptionElement).value);
    expect(kinds).toEqual([
      "topic",
      "product",
      "revenue",
      "data-notes",
      "decisions",
      "glossary",
      "conventions",
    ]);
    type(within(form).getByRole("textbox", { name: "Slug" }), "aso-keywords");
    type(within(form).getByRole("textbox", { name: "Title" }), "ASO keywords");
    type(
      within(form).getByRole("textbox", { name: "Summary" }),
      "Which keywords the store page targets",
    );
    type(within(form).getByRole("textbox", { name: "Body" }), "# ASO keywords\n");
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("article", { name: "ASO keywords" })).toBeInTheDocument();
    expect(fake.puts[0]).toMatchObject({
      slug: "aso-keywords",
      body: { kind: "topic", base_revision: null, title: "ASO keywords" },
    });
  });
});
