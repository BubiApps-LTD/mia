// SPDX-License-Identifier: AGPL-3.0-only

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type MemoryIndexNote,
  type MemoryNoteView,
  type MemoryOverview,
  type MemoryProposalView,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.04 (docs/panel/panel.md#memory-tab): the review queue. The owner confirms what agents wrote, decides
// held writes (Approve, Edit and approve, Reject with a reason) and keeps stale facts fresh, from one
// Review filter of the Memory tab with a count on the tab and one line on the project Overview.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

function row(slug: string, extra: Partial<MemoryIndexNote> = {}): MemoryIndexNote {
  return {
    slug,
    kind: "topic",
    status: "active",
    title: slug.charAt(0).toUpperCase() + slug.slice(1).replace(/-/g, " "),
    summary: `What the ${slug} note holds for this project`,
    updated: "2026-12-10",
    flags: [],
    body_bytes: 100,
    author_kind: "agent",
    client_name: "Claude Code",
    revision: 1,
    confirmed_revision: null,
    ...extra,
  };
}

function proposal(id: string, extra: Partial<MemoryProposalView> = {}): MemoryProposalView {
  return {
    proposal_id: id,
    slug: "ads",
    action: "update",
    kind: "ads",
    title: "Ads",
    summary: "Ad networks and how campaigns are named",
    body: "# Ads\n\n- Apple Ads for search on iOS and iPadOS.\n",
    status: "active",
    base_revision: 2,
    reverted_from: null,
    current_revision: 2,
    conflict: false,
    as_of: null,
    supersedes: null,
    current_as_of: null,
    current_supersedes: null,
    verified_at: null,
    review_by: null,
    current_verified_at: null,
    current_review_by: null,
    diff: "--- r2\n+++ held write\n@@ -3 +3 @@\n-- Apple Ads for search on iOS.\n+- Apple Ads for search on iOS and iPadOS.",
    author_kind: "agent",
    actor: "tok-notes",
    client_name: "Claude Code",
    reason: "the owner added iPadOS",
    sources: ["conversation"],
    created_at: "2026-12-20T10:00:00Z",
    proposal_status: "pending",
    decided_at: null,
    decision_note: null,
    ...extra,
  };
}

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
    verified_at: "2026-06-01T00:00:00Z",
    review_by: "2026-09-01",
    revision: 4,
    confirmed_revision: 4,
    confirmed: true,
    updated_at: "2026-06-01T09:00:00Z",
    author_kind: "owner",
    client_name: null,
    stale: true,
    flags: ["stale"],
    linked_from: null,
    ...extra,
  };
}

interface Sent {
  method: string;
  path: string;
  body: unknown;
}

class FakeReview {
  overview: MemoryOverview = {
    provenance: "provenance: test",
    project_id: "p-1",
    brief: "# Memory of Snap Notes",
    notes: [
      row("ads", {
        kind: "ads",
        title: "Ads",
        revision: 2,
        confirmed_revision: 2,
        author_kind: "owner",
        client_name: null,
        flags: ["pending review"],
      }),
      row("aso-keywords", { title: "ASO keywords", revision: 1, flags: ["unconfirmed"] }),
      row("campaign-naming", {
        title: "Campaign naming",
        revision: 5,
        confirmed_revision: 3,
        client_name: "Cursor",
        flags: ["changed since confirmed"],
      }),
      row("competitors", {
        title: "Competitors",
        revision: 4,
        confirmed_revision: 4,
        author_kind: "owner",
        client_name: null,
        flags: ["stale"],
      }),
    ],
    archived: [],
    usage: {
      notes: 4,
      note_limit: 30,
      bytes_used: 400,
      bytes_limit: 80_000,
      pending_review: 1,
      to_review: 5,
    },
  };
  proposals: MemoryProposalView[] = [
    proposal("mem-1"),
    proposal("mem-2", {
      action: "archive",
      status: "archived",
      base_revision: 1,
      conflict: true,
      reason: "the ads note looks old",
      diff: "--- r2\n+++ held write\n@@ -1 +1 @@\n-status: active\n+status: archived",
    }),
  ];
  notes: Record<string, MemoryNoteView> = {
    competitors: view("competitors", { title: "Competitors", kind: "topic" }),
  };
  sent: Sent[] = [];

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
    if (path === "/api/connections") return json([]);
    if (path === "/api/projects/p-1/memory") return json(this.overview);
    if (path === "/api/projects/p-1/memory/proposals")
      return json({ provenance: "provenance: test", project_id: "p-1", proposals: this.proposals });
    if (request.method !== "GET") {
      const text = await request.text();
      this.sent.push({
        method: request.method,
        path,
        body: text === "" ? null : (JSON.parse(text) as unknown),
      });
    }
    const decision = /^\/api\/projects\/p-1\/memory\/proposals\/([^/]+)\/(approve|reject)$/.exec(
      path,
    );
    if (decision !== null) {
      const id = decision[1] ?? "";
      const found = this.proposals.find((p) => p.proposal_id === id);
      if (found === undefined) return json({ detail: { code: "memory_not_found" } }, 404);
      if (decision[2] === "approve" && found.conflict) {
        return json(
          {
            detail: {
              code: "memory_conflict",
              message: "memory_conflict: note 'ads' is at r2, not r1",
            },
          },
          409,
        );
      }
      this.proposals = this.proposals.filter((p) => p.proposal_id !== id);
      return json({
        provenance: "provenance: test",
        project_id: "p-1",
        proposal: {
          ...found,
          proposal_status: decision[2] === "approve" ? "approved" : "rejected",
        },
        note: null,
      });
    }
    const note = /^\/api\/projects\/p-1\/memory\/notes\/([^/]+)(\/[a-z]+)?$/.exec(path);
    if (note !== null) {
      const slug = note[1] ?? "";
      const found = this.notes[slug] ?? view(slug);
      if (request.method === "GET")
        return json({ provenance: "provenance: test", project_id: "p-1", notes: [found] });
      return json({
        provenance: "provenance: test",
        project_id: "p-1",
        action: "update",
        note: found,
      });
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

function renderAt(fake: FakeReview, path: string) {
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={fake.client()} />);
  return router;
}

async function card(name: RegExp): Promise<HTMLElement> {
  return screen.findByRole("article", { name });
}

beforeEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
});

describe("Memory review queue", () => {
  it("counts what needs review on the Memory tab and opens the Review filter", async () => {
    const router = renderAt(new FakeReview(), "/projects/p-1/memory");
    const sections = await screen.findByRole("navigation", { name: "Project sections" });
    const tab = await within(sections).findByRole("link", { name: "Memory, 5 to review" });
    expect(tab).toHaveTextContent("Memory5");
    const filter = await screen.findByRole("link", { name: "Review (5)" });
    fireEvent.click(filter);
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ review: true });
    });
    expect(await screen.findByRole("heading", { name: "Held agent writes" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Not confirmed yet" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Facts to check" })).toBeInTheDocument();
    await expectAccessible(document.body);
  });

  it("shows a held write with its diff, author and reason and approves it", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    expect(held).toHaveTextContent("by Claude Code");
    expect(held).toHaveTextContent("the owner added iPadOS");
    const diff = within(held).getByLabelText("Changes against the note now");
    expect(diff).toHaveTextContent("+- Apple Ads for search on iOS and iPadOS.");
    fireEvent.click(within(held).getByRole("button", { name: "Approve" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/proposals/mem-1/approve",
        body: {},
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole("article", { name: /Change to Ads/ })).not.toBeInTheDocument();
    });
  });

  it("edits a held write before approving it", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    fireEvent.click(within(held).getByRole("button", { name: "Edit and approve" }));
    const body = within(held).getByRole("textbox", { name: "Body" });
    expect(body).toHaveValue("# Ads\n\n- Apple Ads for search on iOS and iPadOS.\n");
    fireEvent.change(body, { target: { value: "# Ads\n\n- Apple Ads on iOS only.\n" } });
    fireEvent.click(within(held).getByRole("button", { name: "Approve my version" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/proposals/mem-1/approve",
        body: {
          note: {
            title: "Ads",
            summary: "Ad networks and how campaigns are named",
            body: "# Ads\n\n- Apple Ads on iOS only.\n",
          },
        },
      });
    });
    // P19.19: the form leaves the fact fields out, so the approval keeps the held `as_of` and `supersedes`
    // (a field sent as null would clear it)
    const sent = fake.sent.find((s) => s.path.endsWith("/proposals/mem-1/approve"));
    const note = (sent?.body as { note: Record<string, unknown> }).note;
    expect(Object.keys(note).sort()).toEqual(["body", "summary", "title"]);
  });

  it("rejects a held write only with a reason", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Archive of Ads/);
    // a held archive is approved or rejected as it is
    expect(within(held).queryByRole("button", { name: "Edit and approve" })).toBeNull();
    fireEvent.click(within(held).getByRole("button", { name: "Reject" }));
    fireEvent.click(within(held).getByRole("button", { name: "Reject this write" }));
    expect(await within(held).findByText("Say why you reject it.")).toBeInTheDocument();
    expect(fake.sent).toEqual([]);
    fireEvent.change(within(held).getByRole("textbox", { name: "Why reject it?" }), {
      target: { value: "the ads note stays" },
    });
    fireEvent.click(within(held).getByRole("button", { name: "Reject this write" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/proposals/mem-2/reject",
        body: { reason: "the ads note stays" },
      });
    });
  });

  it("warns when the note moved and shows the refused approval", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Archive of Ads/);
    expect(held).toHaveTextContent(
      "The note changed since this was written (now r2). Approving it will be refused",
    );
    fireEvent.click(within(held).getByRole("button", { name: "Approve" }));
    expect(await within(held).findByRole("alert")).toHaveTextContent("memory_conflict");
  });

  it("confirms an unconfirmed note and reverts a changed one to its confirmed revision", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const aso = await card(/^ASO keywords/);
    expect(aso).toHaveTextContent("Unconfirmed");
    fireEvent.click(within(aso).getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/aso-keywords/confirm",
        body: { base_revision: 1 },
      });
    });
    const naming = await card(/^Campaign naming/);
    expect(within(naming).getByRole("link", { name: "Show changes" })).toHaveAttribute(
      "href",
      "/projects/p-1/memory?note=campaign-naming&history=true",
    );
    expect(within(naming).getByRole("link", { name: "Edit" })).toHaveAttribute(
      "href",
      "/projects/p-1/memory?note=campaign-naming&edit=true",
    );
    fireEvent.click(within(naming).getByRole("button", { name: "Revert to r3" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/campaign-naming/revert",
        body: {
          revision: 3,
          base_revision: 5,
          reason: "back to the confirmed version r3",
        },
      });
    });
  });

  it("marks a stale note still true by saving it unchanged as verified today", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    expect(within(stale).getByRole("button", { name: "Archive" })).toBeInTheDocument();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "PUT",
        path: "/api/projects/p-1/memory/notes/competitors",
        body: {
          kind: "topic",
          title: "Competitors",
          summary: "Summary of competitors",
          body: "# competitors\n\nPlain text.\n",
          base_revision: 4,
          reason: "still true",
          as_of: null,
          supersedes: null,
        },
      });
    });
  });

  it("refuses Still true when the note changed since the owner read it (P19 review r1)", async () => {
    const fake = new FakeReview();
    // the queue shows r4; another session saved r5 before the owner clicked Still true
    fake.notes.competitors = view("competitors", { title: "Competitors", revision: 5 });
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(await within(stale).findByText(/changed since you read it/)).toBeInTheDocument();
    expect(fake.sent.filter((s) => s.method === "PUT")).toEqual([]);
  });

  it("keeps Still true off a changed revision until the owner opened it (P19.21)", async () => {
    const fake = new FakeReview();
    // the queue shows r4; another session saved r5 with the same title and a changed body
    fake.notes.competitors = view("competitors", {
      title: "Competitors",
      revision: 5,
      body: "# competitors\n\nRival B dropped its free tier.\n",
    });
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) => (n.slug === "competitors" ? { ...n, revision: 5 } : n)),
    };
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(await within(stale).findByText(/changed since you read it/)).toBeInTheDocument();
    // the refreshed card (now r5) does not verify text the owner has not opened
    await waitFor(() => {
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeDisabled();
    });
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    fireEvent.click(within(stale).getByRole("button", { name: "Show r5" }));
    expect(within(stale).getByText(/Rival B dropped its free tier/)).toBeInTheDocument();
    expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "PUT",
        path: "/api/projects/p-1/memory/notes/competitors",
        body: {
          kind: "topic",
          title: "Competitors",
          summary: "Summary of competitors",
          body: "# competitors\n\nRival B dropped its free tier.\n",
          base_revision: 5,
          reason: "still true",
          as_of: null,
          supersedes: null,
        },
      });
    });
    expect(fake.sent.filter((s) => s.method === "PUT")).toHaveLength(1);
  });

  it("keeps the reread requirement when the owner leaves the queue and returns (P19.23)", async () => {
    const fake = new FakeReview();
    // the queue shows r4; another session saved r5 with the same title and a changed body
    fake.notes.competitors = view("competitors", {
      title: "Competitors",
      revision: 5,
      body: "# competitors\n\nRival B dropped its free tier.\n",
    });
    const router = renderAt(fake, "/projects/p-1/memory?review=true");
    let stale = await card(/^Competitors/);
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) => (n.slug === "competitors" ? { ...n, revision: 5 } : n)),
    };
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(await within(stale).findByText(/changed since you read it/)).toBeInTheDocument();
    // the owner leaves the queue and comes back: the card remounts from the refreshed index (r5)
    await act(async () => {
      await router.navigate({ to: "/projects/$projectId/memory", params: { projectId: "p-1" } });
    });
    await waitFor(() => {
      expect(screen.queryByRole("article", { name: /^Competitors/ })).toBeNull();
    });
    await act(async () => {
      await router.navigate({
        to: "/projects/$projectId/memory",
        params: { projectId: "p-1" },
        search: { review: true },
      });
    });
    stale = await card(/^Competitors/);
    expect(within(stale).getByRole("button", { name: "Still true" })).toBeDisabled();
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(fake.sent.filter((s) => s.method === "PUT")).toEqual([]);
    fireEvent.click(within(stale).getByRole("button", { name: "Show r5" }));
    // the remounted card reads r5 from the server instead of a copy kept across mounts (P19 review r1)
    expect(await within(stale).findByText(/Rival B dropped its free tier/)).toBeInTheDocument();
    expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(fake.sent.filter((s) => s.method === "PUT")).toHaveLength(1);
    });
    expect(fake.sent.find((s) => s.method === "PUT")?.body).toMatchObject({
      body: "# competitors\n\nRival B dropped its free tier.\n",
      base_revision: 5,
    });
  });

  async function leaveAndReturnAfterDelete(
    fake: FakeReview,
    router: ReturnType<typeof renderAt>,
    replacement: { revision: number },
  ) {
    await act(async () => {
      await router.navigate({
        to: "/projects/$projectId/memory",
        params: { projectId: "p-1" },
        search: { note: "competitors" },
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole("article", { name: /^Competitors/ })).toBeNull();
    });
    // the owner archives the note from its reader, deletes it permanently and imports a different stale
    // note under the same slug; the archive refreshes the index the queue reads
    const actions = await screen.findByRole("group", { name: "Note actions" });
    fake.notes.competitors = view("competitors", {
      title: "Competitors",
      revision: replacement.revision,
      body: "# competitors\n\nA new list from the import.\n",
    });
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) =>
        n.slug === "competitors" ? { ...n, revision: replacement.revision } : n,
      ),
    };
    fireEvent.click(within(actions).getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(fake.sent.map((s) => s.path)).toContain(
        "/api/projects/p-1/memory/notes/competitors/archive",
      );
    });
    await act(async () => {
      await router.navigate({
        to: "/projects/$projectId/memory",
        params: { projectId: "p-1" },
        search: { review: true },
      });
    });
    return card(/^Competitors/);
  }

  async function detectNewerRevision(fake: FakeReview) {
    fake.notes.competitors = view("competitors", {
      title: "Competitors",
      revision: 5,
      body: "# competitors\n\nRival B dropped its free tier.\n",
    });
    const router = renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) => (n.slug === "competitors" ? { ...n, revision: 5 } : n)),
    };
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(await within(stale).findByText(/changed since you read it/)).toBeInTheDocument();
    return router;
  }

  it("does not carry a deleted note's revision to a new note under its slug (P19 review r1)", async () => {
    const fake = new FakeReview();
    const router = await detectNewerRevision(fake);
    const stale = await leaveAndReturnAfterDelete(fake, router, { revision: 1 });
    // the card may mount from the cached index first; once the index shows r1 the flag is gone
    await waitFor(() => {
      expect(within(stale).queryByRole("button", { name: "Show r5" })).toBeNull();
    });
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
  });

  it("shows the server's text, never a deleted note's saved copy, after the queue remounts (P19 review r1)", async () => {
    const fake = new FakeReview();
    const router = await detectNewerRevision(fake);
    // the new note happens to reach the same revision number as the deleted one
    const stale = await leaveAndReturnAfterDelete(fake, router, { revision: 5 });
    fireEvent.click(within(stale).getByRole("button", { name: "Show r5" }));
    expect(await within(stale).findByText(/A new list from the import/)).toBeInTheDocument();
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(fake.sent.filter((s) => s.method === "PUT")).toHaveLength(1);
    });
    expect(fake.sent.find((s) => s.method === "PUT")?.body).toMatchObject({
      body: "# competitors\n\nA new list from the import.\n",
      base_revision: 5,
    });
  });

  it("opens the queue for a first held write in an empty memory (P19 review r1)", async () => {
    const fake = new FakeReview();
    fake.overview = {
      ...fake.overview,
      notes: [],
      archived: [],
      usage: { ...fake.overview.usage, notes: 0, pending_review: 1, to_review: 1 },
    };
    fake.proposals = [
      proposal("mem-9", {
        slug: "decisions",
        action: "create",
        kind: "decisions",
        title: "Decisions",
        base_revision: null,
        current_revision: null,
      }),
    ];
    renderAt(fake, "/projects/p-1/memory");
    expect(await screen.findByRole("link", { name: "Review (1)" })).toBeInTheDocument();
    cleanup();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/New note Decisions/);
    expect(screen.queryByRole("heading", { name: "No notes yet" })).not.toBeInTheDocument();
    fireEvent.click(within(held).getByRole("button", { name: "Approve" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/proposals/mem-9/approve",
        body: {},
      });
    });
  });

  it("shows a held change of only the fact date or the supersedes link (P19.20)", async () => {
    const fake = new FakeReview();
    fake.proposals = [
      proposal("mem-5", {
        as_of: "2026-12-05",
        current_as_of: "2026-12-01",
        supersedes: null,
        current_supersedes: "campaign-naming",
        diff: "--- r2\n+++ held write\n@@ -4,2 +4,2 @@\n-as_of: 2026-12-01\n-supersedes: campaign-naming\n+as_of: 2026-12-05\n+supersedes: none",
      }),
      proposal("mem-6", {
        title: "Same",
        as_of: "2026-12-01",
        current_as_of: "2026-12-01",
        diff: "",
      }),
    ];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    const facts = within(held).getByRole("list", { name: "Fact changes" });
    expect(facts).toHaveTextContent("Fact date: 2026-12-01 → 2026-12-05");
    expect(facts).toHaveTextContent("Supersedes: campaign-naming → none");
    expect(within(held).getByLabelText("Changes against the note now")).toHaveTextContent(
      "+as_of: 2026-12-05",
    );
    const same = await card(/Change to Same/);
    expect(within(same).queryByRole("list", { name: "Fact changes" })).not.toBeInTheDocument();
    expect(same).toHaveTextContent("No changes.");
    await expectAccessible(document.body);
  });

  it("shows the verification date and review deadline a held update applies (P19.24)", async () => {
    const fake = new FakeReview();
    fake.proposals = [
      proposal("mem-7", {
        verified_at: "2026-12-22",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-22",
        current_review_by: "2026-08-30",
        diff: "--- r2\n+++ held write\n@@ -6,2 +6,2 @@\n-verified_at: 2026-06-01\n-review_by: 2026-08-30\n+verified_at: 2026-12-22\n+review_by: 2027-03-22",
      }),
    ];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    const facts = within(held).getByRole("list", { name: "Fact changes" });
    expect(facts).toHaveTextContent("Verified: 2026-06-01 → 2026-12-22");
    expect(facts).toHaveTextContent("Review by: 2026-08-30 → 2027-03-22");
    expect(held).not.toHaveTextContent("No changes.");
    await expectAccessible(document.body);
  });

  it("confirms an unconfirmed note from the reader", async () => {
    const fake = new FakeReview();
    fake.notes["aso-keywords"] = view("aso-keywords", {
      title: "ASO keywords",
      revision: 1,
      confirmed_revision: null,
      confirmed: false,
      stale: false,
      flags: ["unconfirmed"],
    });
    renderAt(fake, "/projects/p-1/memory?note=aso-keywords");
    const reader = await screen.findByRole("article", { name: "ASO keywords" });
    const actions = within(reader).getByRole("group", { name: "Note actions" });
    fireEvent.click(within(actions).getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/aso-keywords/confirm",
        body: { base_revision: 1 },
      });
    });
  });

  it("says when nothing waits for review", async () => {
    const fake = new FakeReview();
    fake.proposals = [];
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) => ({ ...n, flags: [] })),
      usage: { ...fake.overview.usage, pending_review: 0, to_review: 0 },
    };
    renderAt(fake, "/projects/p-1/memory?review=true");
    expect(await screen.findByText("Nothing to review.")).toBeInTheDocument();
    const sections = screen.getByRole("navigation", { name: "Project sections" });
    expect(within(sections).getByRole("link", { name: "Memory" })).toBeInTheDocument();
  });

  it("puts one line on the project Overview when something waits", async () => {
    renderAt(new FakeReview(), "/projects/p-1/overview");
    const line = await screen.findByRole("link", { name: "Memory: 5 to review" });
    expect(line).toHaveAttribute("href", "/projects/p-1/memory?review=true");
  });
});
