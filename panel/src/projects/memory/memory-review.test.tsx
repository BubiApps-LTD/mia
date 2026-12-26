// SPDX-License-Identifier: AGPL-3.0-only

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
    owner_verified_at: null,
    owner_review_by: null,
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

// when the fake's notes were created; a note deleted and created again under its slug has another time
const CREATED = "2026-05-01T09:00:00+00:00";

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
    created_at: CREATED,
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
  // every request to a note route in order ("GET competitors", "PUT competitors"), to see a read before a write
  log: string[] = [];
  // while set, a note read waits for it (to hold a newer revision off the screen)
  hold: Promise<void> | null = null;
  // a note read answers this error instead of the note
  readFailure: { status: number; body: unknown } | null = null;
  // the held-writes read answers this error instead of the queue
  proposalsFailure: { status: number; body: unknown } | null = null;
  // the next held-writes read answers this error once; the reads after it wait for `proposalsHold`
  proposalsFailOnce: { status: number; body: unknown } | null = null;
  proposalsHold: Promise<void> | null = null;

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
    if (path === "/api/projects/p-1/memory/proposals" && this.proposalsFailOnce !== null) {
      const once = this.proposalsFailOnce;
      this.proposalsFailOnce = null;
      return json(once.body, once.status);
    }
    if (path === "/api/projects/p-1/memory/proposals" && this.proposalsHold !== null)
      await this.proposalsHold;
    if (path === "/api/projects/p-1/memory/proposals" && this.proposalsFailure !== null)
      return json(this.proposalsFailure.body, this.proposalsFailure.status);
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
      this.log.push(`${request.method} ${slug}${note[2] ?? ""}`);
      if (request.method === "GET") {
        if (this.hold !== null) await this.hold;
        if (this.readFailure !== null) return json(this.readFailure.body, this.readFailure.status);
      }
      const found = this.notes[slug] ?? view(slug);
      if (request.method === "GET")
        return json({ provenance: "provenance: test", project_id: "p-1", notes: [found] });
      // the server refuses a Still true on another revision than the note's (P19.25)
      const sentBody = this.sent[this.sent.length - 1]?.body;
      const base =
        typeof sentBody === "object" && sentBody !== null && "base_revision" in sentBody
          ? sentBody.base_revision
          : undefined;
      const createdAt =
        typeof sentBody === "object" && sentBody !== null && "base_created_at" in sentBody
          ? sentBody.base_created_at
          : undefined;
      const guarded = request.method === "PUT" && note[2] === undefined;
      // the server refuses a write naming another note than the one under the slug (P19 review r1)
      const replaced =
        (guarded || note[2] === "/archive") &&
        slug in this.notes &&
        createdAt !== undefined &&
        createdAt !== found.created_at;
      if (replaced || (guarded && slug in this.notes && base !== found.revision)) {
        return json(
          {
            detail: {
              code: "memory_conflict",
              message: `memory_conflict: note '${slug}' is at r${String(found.revision)}, not r${String(base)}`,
            },
          },
          409,
        );
      }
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
  vi.useRealTimers();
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
    // P24.69: the default source in words (was 'Sources: conversation')
    expect(held).toHaveTextContent("Sources: the conversation with the agent");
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

  /** The note text the Facts to check card shows at a revision (P19.25). */
  async function shownAt(stale: HTMLElement, revision: number): Promise<HTMLElement> {
    return within(stale).findByRole("region", { name: `Note text at r${String(revision)}` });
  }

  /** The `base_revision` of every Still true the card sent, refused ones included. */
  function stillTrueBases(fake: FakeReview): unknown[] {
    return fake.sent
      .filter((s) => s.method === "PUT")
      .map((s) => (s.body as { base_revision: unknown }).base_revision);
  }

  function setStale(fake: FakeReview, revision: number, body: string, createdAt = CREATED) {
    fake.notes.competitors = view("competitors", {
      title: "Competitors",
      revision,
      body,
      created_at: createdAt,
    });
  }

  function setIndexRevision(fake: FakeReview, revision: number) {
    fake.overview = {
      ...fake.overview,
      notes: fake.overview.notes.map((n) => (n.slug === "competitors" ? { ...n, revision } : n)),
    };
  }

  async function leaveQueue(router: ReturnType<typeof renderAt>) {
    await act(async () => {
      await router.navigate({ to: "/projects/$projectId/memory", params: { projectId: "p-1" } });
    });
    await waitFor(() => {
      expect(screen.queryByRole("article", { name: /^Competitors/ })).toBeNull();
    });
  }

  async function openQueue(router: ReturnType<typeof renderAt>): Promise<HTMLElement> {
    await act(async () => {
      await router.navigate({
        to: "/projects/$projectId/memory",
        params: { projectId: "p-1" },
        search: { review: true },
      });
    });
    return card(/^Competitors/);
  }

  it("marks a stale note still true by saving the shown text unchanged as verified today", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    expect(within(stale).getByRole("button", { name: "Archive" })).toBeInTheDocument();
    const text = await shownAt(stale, 4);
    expect(within(text).getByText("Summary of competitors")).toBeInTheDocument();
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
          base_created_at: CREATED,
          reason: "still true",
          as_of: null,
          supersedes: null,
        },
      });
    });
  });

  describe("Still true never sends a revision whose text is not on screen (P19.25)", () => {
    it("(1) sends the shown revision r3 with no read before the write", async () => {
      const fake = new FakeReview();
      setIndexRevision(fake, 3);
      setStale(fake, 3, "# competitors\n\nRival A raised its prices.\n");
      renderAt(fake, "/projects/p-1/memory?review=true");
      const stale = await card(/^Competitors/);
      const text = await shownAt(stale, 3);
      expect(within(text).getByText(/Rival A raised its prices/)).toBeInTheDocument();
      const before = fake.log.length;
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      await waitFor(() => {
        expect(stillTrueBases(fake)).toEqual([3]);
      });
      // the click writes the text on screen: no GET of the note between the click and the PUT
      expect(fake.log.slice(before)[0]).toBe("PUT competitors");
      expect(fake.sent.find((s) => s.method === "PUT")?.body).toMatchObject({
        body: "# competitors\n\nRival A raised its prices.\n",
        base_revision: 3,
      });
    });

    it("(2) a conflict shows r5; after leaving, r6 from another session is shown and sent", async () => {
      const fake = new FakeReview();
      const router = renderAt(fake, "/projects/p-1/memory?review=true");
      let stale = await card(/^Competitors/);
      await shownAt(stale, 4);
      // another session saves r5 while the card shows r4
      setStale(fake, 5, "# competitors\n\nRival B dropped its free tier.\n");
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      expect(
        await within(stale).findByText("The note changed (now r5); read it again."),
      ).toBeInTheDocument();
      const text5 = await shownAt(stale, 5);
      expect(within(text5).getByText(/Rival B dropped its free tier/)).toBeInTheDocument();
      expect(stillTrueBases(fake)).toEqual([4]);
      // the owner leaves; another session writes r6 while the note stays stale
      await leaveQueue(router);
      setStale(fake, 6, "# competitors\n\nRival C left the market.\n");
      setIndexRevision(fake, 6);
      stale = await openQueue(router);
      const text6 = await shownAt(stale, 6);
      expect(within(text6).getByText(/Rival C left the market/)).toBeInTheDocument();
      expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      await waitFor(() => {
        expect(stillTrueBases(fake)).toEqual([4, 6]);
      });
      expect(fake.sent.filter((s) => s.method === "PUT")[1]?.body).toMatchObject({
        body: "# competitors\n\nRival C left the market.\n",
      });
    });

    it("(3) an index refetch to r4 keeps Still true off until r4's text is rendered (P19.27)", async () => {
      const fake = new FakeReview();
      setIndexRevision(fake, 3);
      setStale(fake, 3, "# competitors\n\nRival A raised its prices.\n");
      renderAt(fake, "/projects/p-1/memory?review=true");
      const stale = await card(/^Competitors/);
      await shownAt(stale, 3);
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
      // another session writes r4; its read is held while the index already names r4
      let release = () => {};
      fake.hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      setStale(fake, 4, "# competitors\n\nRival D opened in Japan.\n");
      setIndexRevision(fake, 4);
      // confirming another note refreshes the index the queue reads
      const other = await card(/^ASO keywords/);
      fireEvent.click(within(other).getByRole("button", { name: "Confirm" }));
      await waitFor(() => {
        expect(within(stale).getByText(/· r4 · updated/)).toBeInTheDocument();
      });
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeDisabled();
      expect(within(stale).queryByText(/Rival D opened in Japan/)).toBeNull();
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      expect(stillTrueBases(fake)).toEqual([]);
      fake.hold = null;
      act(() => {
        release();
      });
      const text4 = await shownAt(stale, 4);
      expect(within(text4).getByText(/Rival D opened in Japan/)).toBeInTheDocument();
      await waitFor(() => {
        expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
      });
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      await waitFor(() => {
        expect(stillTrueBases(fake)).toEqual([4]);
      });
    });

    it("(4) a failed read keeps Still true and Archive off and shows the error", async () => {
      const fake = new FakeReview();
      fake.readFailure = { status: 503, body: { detail: "The memory store is not available." } };
      renderAt(fake, "/projects/p-1/memory?review=true");
      const stale = await card(/^Competitors/);
      expect(
        await within(stale).findByText("The memory store is not available."),
      ).toBeInTheDocument();
      expect(within(stale).queryByRole("region", { name: /^Note text at/ })).toBeNull();
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeDisabled();
      expect(within(stale).getByRole("button", { name: "Archive" })).toBeDisabled();
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      expect(stillTrueBases(fake)).toEqual([]);
    });

    it("(6) a failed refetch keeps the text but turns Still true and Archive off and shows the error (P19.28)", async () => {
      const fake = new FakeReview();
      renderAt(fake, "/projects/p-1/memory?review=true");
      const stale = await card(/^Competitors/);
      await shownAt(stale, 4);
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
      expect(within(stale).getByRole("button", { name: "Archive" })).toBeEnabled();
      // the store fails; confirming another note refreshes the project's memory and reads the note again
      fake.readFailure = { status: 503, body: { detail: "The memory store is not available." } };
      const other = await card(/^ASO keywords/);
      fireEvent.click(within(other).getByRole("button", { name: "Confirm" }));
      expect(
        await within(stale).findByText("The memory store is not available."),
      ).toBeInTheDocument();
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeDisabled();
      expect(within(stale).getByRole("button", { name: "Archive" })).toBeDisabled();
      fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
      fireEvent.click(within(stale).getByRole("button", { name: "Archive" }));
      expect(stillTrueBases(fake)).toEqual([]);
      expect(fake.sent.some((s) => s.path.endsWith("/competitors/archive"))).toBe(false);
      // Retry reads the note again; a successful read turns both back on
      fake.readFailure = null;
      fireEvent.click(within(stale).getByRole("button", { name: "Retry" }));
      await waitFor(() => {
        expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
      });
      expect(within(stale).queryByText("The memory store is not available.")).toBeNull();
    });

    it("(5) renders a body with markup as text", async () => {
      const fake = new FakeReview();
      setStale(fake, 4, '# competitors\n\n<img src="x" onerror="alert(1)"> <b>Rival A</b>\n');
      renderAt(fake, "/projects/p-1/memory?review=true");
      const stale = await card(/^Competitors/);
      const text = await shownAt(stale, 4);
      expect(within(text).getByText(/<b>Rival A<\/b>/)).toBeInTheDocument();
      expect(text.querySelector("img, b, script")).toBeNull();
    });
  });

  it("says a long body continues inside its box, and only then (P24.69)", async () => {
    const MORE = "The note continues. Scroll inside the box to read the rest.";
    const stub = (scroll: number, client: number) => {
      Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
        configurable: true,
        get: () => scroll,
      });
      Object.defineProperty(HTMLElement.prototype, "clientHeight", {
        configurable: true,
        get: () => client,
      });
    };
    try {
      stub(800, 320);
      renderAt(new FakeReview(), "/projects/p-1/memory?review=true");
      let stale = await card(/^Competitors/);
      await within(stale).findByRole("region", { name: "Note text at r4" });
      const box = within(stale).getByLabelText("Body at r4");
      await waitFor(() => {
        expect(box).toHaveAccessibleDescription(MORE);
      });
      expect(within(stale).getByText(MORE)).toBeInTheDocument();
      cleanup();
      stub(320, 320);
      renderAt(new FakeReview(), "/projects/p-1/memory?review=true");
      stale = await card(/^Competitors/);
      await within(stale).findByRole("region", { name: "Note text at r4" });
      expect(within(stale).getByLabelText("Body at r4")).not.toHaveAccessibleDescription();
      expect(within(stale).queryByText(MORE)).toBeNull();
    } finally {
      delete (HTMLElement.prototype as { scrollHeight?: number }).scrollHeight;
      delete (HTMLElement.prototype as { clientHeight?: number }).clientHeight;
    }
  });

  it("archives the shown revision", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    await shownAt(stale, 4);
    fireEvent.click(within(stale).getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/competitors/archive",
        body: { base_revision: 4, base_created_at: CREATED, reason: "out of date" },
      });
    });
  });

  it("shows the server's newer text when the index is behind (P19 review r1)", async () => {
    const fake = new FakeReview();
    // the index names r4; another session saved r5 before the queue opened
    setStale(fake, 5, "# competitors\n\nRival B dropped its free tier.\n");
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    const text = await shownAt(stale, 5);
    expect(within(text).getByText(/Rival B dropped its free tier/)).toBeInTheDocument();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([5]);
    });
  });

  it("shows the changed body after a refused Still true before it applies to it (P19.21)", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    await shownAt(stale, 4);
    // another session saved r5 with the same title and a changed body
    setStale(fake, 5, "# competitors\n\nRival B dropped its free tier.\n");
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    const text = await shownAt(stale, 5);
    expect(within(text).getByText(/Rival B dropped its free tier/)).toBeInTheDocument();
    expect(
      within(stale).getByText("The note changed (now r5); read it again."),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(within(stale).getByRole("button", { name: "Still true" })).toBeEnabled();
    });
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([4, 5]);
    });
    expect(fake.sent.filter((s) => s.method === "PUT")[1]).toEqual({
      method: "PUT",
      path: "/api/projects/p-1/memory/notes/competitors",
      body: {
        kind: "topic",
        title: "Competitors",
        summary: "Summary of competitors",
        body: "# competitors\n\nRival B dropped its free tier.\n",
        base_revision: 5,
        base_created_at: CREATED,
        reason: "still true",
        as_of: null,
        supersedes: null,
      },
    });
  });

  it("shows the current text after the owner leaves the queue and returns (P19.23)", async () => {
    const fake = new FakeReview();
    const router = renderAt(fake, "/projects/p-1/memory?review=true");
    let stale = await card(/^Competitors/);
    await shownAt(stale, 4);
    setStale(fake, 5, "# competitors\n\nRival B dropped its free tier.\n");
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(
      await within(stale).findByText("The note changed (now r5); read it again."),
    ).toBeInTheDocument();
    setIndexRevision(fake, 5);
    await leaveQueue(router);
    stale = await openQueue(router);
    // the remounted card reads the note from the server; nothing is remembered between mounts
    const text = await shownAt(stale, 5);
    expect(within(text).getByText(/Rival B dropped its free tier/)).toBeInTheDocument();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([4, 5]);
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
    setStale(
      fake,
      replacement.revision,
      "# competitors\n\nA new list from the import.\n",
      "2026-06-02T10:00:00+00:00",
    );
    setIndexRevision(fake, replacement.revision);
    fireEvent.click(within(actions).getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(fake.sent.map((s) => s.path)).toContain(
        "/api/projects/p-1/memory/notes/competitors/archive",
      );
    });
    return openQueue(router);
  }

  async function detectNewerRevision(fake: FakeReview) {
    const router = renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    await shownAt(stale, 4);
    setStale(fake, 5, "# competitors\n\nRival B dropped its free tier.\n");
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    expect(
      await within(stale).findByText("The note changed (now r5); read it again."),
    ).toBeInTheDocument();
    setIndexRevision(fake, 5);
    return router;
  }

  it("does not carry a deleted note's revision to a new note under its slug (P19 review r1)", async () => {
    const fake = new FakeReview();
    const router = await detectNewerRevision(fake);
    const stale = await leaveAndReturnAfterDelete(fake, router, { revision: 1 });
    const text = await shownAt(stale, 1);
    expect(within(text).getByText(/A new list from the import/)).toBeInTheDocument();
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    expect(within(stale).queryByText(/The note changed/)).toBeNull();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([4, 1]);
    });
  });

  it("shows the server's text, never a deleted note's copy, after the queue remounts (P19 review r1)", async () => {
    const fake = new FakeReview();
    const router = await detectNewerRevision(fake);
    // the new note happens to reach the same revision number as the deleted one
    const stale = await leaveAndReturnAfterDelete(fake, router, { revision: 5 });
    const text = await shownAt(stale, 5);
    expect(within(text).getByText(/A new list from the import/)).toBeInTheDocument();
    expect(within(stale).queryByText(/Rival B dropped its free tier/)).toBeNull();
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([4, 5]);
    });
    expect(fake.sent.filter((s) => s.method === "PUT")[1]?.body).toMatchObject({
      body: "# competitors\n\nA new list from the import.\n",
      base_revision: 5,
    });
  });

  it("Still true and Archive never write a replacement created under the same slug at the same revision (P19 review r1)", async () => {
    const fake = new FakeReview();
    setIndexRevision(fake, 1);
    setStale(fake, 1, "# competitors\n\nRival A raised its prices.\n");
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    await shownAt(stale, 1);
    // another session archives and deletes the note and creates a different one under its slug: it starts
    // at r1 too, and the index still names r1
    const replacedAt = "2026-06-02T10:00:00+00:00";
    setStale(fake, 1, "# competitors\n\nA different note.\n", replacedAt);
    fireEvent.click(within(stale).getByRole("button", { name: "Still true" }));
    await waitFor(() => {
      expect(stillTrueBases(fake)).toEqual([1]);
    });
    // the write names the note the card showed, so the server refuses it; nothing was written
    expect(fake.sent.filter((s) => s.method === "PUT")[0]?.body).toMatchObject({
      body: "# competitors\n\nRival A raised its prices.\n",
      base_revision: 1,
      base_created_at: CREATED,
    });
    // the card reads again, shows the replacement's text and says the note changed
    expect(await within(stale).findByText(/A different note/)).toBeInTheDocument();
    expect(within(stale).queryByText(/Rival A raised its prices/)).toBeNull();
    expect(
      within(stale).getByText("The note changed (now r1); read it again."),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(within(stale).getByRole("button", { name: "Archive" })).toBeEnabled();
    });
    fireEvent.click(within(stale).getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/competitors/archive",
        body: { base_revision: 1, base_created_at: replacedAt, reason: "out of date" },
      });
    });
  });

  it("Archive on a card whose note was replaced under its slug is refused (P19 review r1)", async () => {
    const fake = new FakeReview();
    renderAt(fake, "/projects/p-1/memory?review=true");
    const stale = await card(/^Competitors/);
    await shownAt(stale, 4);
    setStale(fake, 4, "# competitors\n\nA different note.\n", "2026-06-02T10:00:00+00:00");
    fireEvent.click(within(stale).getByRole("button", { name: "Archive" }));
    await waitFor(() => {
      expect(fake.sent).toContainEqual({
        method: "POST",
        path: "/api/projects/p-1/memory/notes/competitors/archive",
        body: { base_revision: 4, base_created_at: CREATED, reason: "out of date" },
      });
    });
    expect(await within(stale).findByText(/A different note/)).toBeInTheDocument();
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
    // P24.69: one empty text for every diff (was "No changes.")
    expect(same).toHaveTextContent("No visible change.");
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
    expect(facts).toHaveTextContent("Facts checked: 2026-06-01 → 2026-12-22");
    expect(facts).toHaveTextContent("Review by: 2026-08-30 → 2027-03-22");
    expect(held).not.toHaveTextContent("No visible change.");
    await expectAccessible(document.body);
  });

  it("Edit and approve shows the dates the owner's own save sets, not the held update's (P19.26)", async () => {
    // an agent's verified update held on 2026-12-22; the owner edits and approves it on 2026-12-24, which
    // saves an owner revision verified that day with a deadline from that day
    const fake = new FakeReview();
    fake.proposals = [
      proposal("mem-7", {
        verified_at: "2026-12-22",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-22",
        current_review_by: "2026-08-30",
        owner_verified_at: "2026-12-24",
        owner_review_by: "2027-03-24",
        diff: "--- r2\n+++ held write\n@@ -6,2 +6,2 @@\n-verified_at: 2026-06-01\n-review_by: 2026-08-30\n+verified_at: 2026-12-22\n+review_by: 2027-03-22",
      }),
    ];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    // plain approval applies the held dates
    expect(within(held).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
      "Facts checked: 2026-06-01 → 2026-12-22",
    );
    fireEvent.click(within(held).getByRole("button", { name: "Edit and approve" }));
    const facts = within(held).getByRole("list", { name: "Fact changes" });
    expect(facts).toHaveTextContent("Facts checked: 2026-06-01 → 2026-12-24");
    expect(facts).toHaveTextContent("Review by: 2026-08-30 → 2027-03-24");
    expect(facts).not.toHaveTextContent("2026-12-22");
    expect(facts).not.toHaveTextContent("2027-03-22");
    // the held diff is what plain approval applies: it is not shown beside the owner's version
    expect(within(held).queryByLabelText("Changes against the note now")).not.toBeInTheDocument();
    fireEvent.click(within(held).getByRole("button", { name: "Cancel" }));
    expect(within(held).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
      "Facts checked: 2026-06-01 → 2026-12-22",
    );
    await expectAccessible(document.body);
  });

  it("Edit and approve shows today's dates on the day the owner saves (P19.29)", async () => {
    // the queue is read at 23:59 UTC on 2026-12-22; the owner saves after midnight, on 2026-12-23, when the
    // server stamps the owner revision verified 2026-12-23 with a deadline 90 days on
    vi.useFakeTimers({ now: new Date("2026-12-22T23:59:00Z"), shouldAdvanceTime: true });
    const fake = new FakeReview();
    const held = (verified: string, due: string) =>
      proposal("mem-7", {
        verified_at: "2026-12-20",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-20",
        current_review_by: "2026-08-30",
        owner_verified_at: verified,
        owner_review_by: due,
      });
    fake.proposals = [held("2026-12-22", "2027-03-22")];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const form = await card(/Change to Ads/);
    fireEvent.click(within(form).getByRole("button", { name: "Edit and approve" }));
    const before = within(form).getByRole("list", { name: "Fact changes" });
    expect(before).toHaveTextContent("Facts checked: 2026-06-01 → 2026-12-22");
    expect(before).toHaveTextContent("Review by: 2026-08-30 → 2027-03-22");
    fireEvent.change(within(form).getByRole("textbox", { name: "Title" }), {
      target: { value: "Ads, edited" },
    });
    // midnight UTC passes with the form open: from now on the server dates the owner's save 2026-12-23
    act(() => {
      vi.advanceTimersByTime(60 * 1000);
    });
    fake.proposals = [held("2026-12-23", "2027-03-23")];
    act(() => {
      vi.advanceTimersByTime(60 * 1000);
    });
    await waitFor(() => {
      expect(within(form).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
        "Facts checked: 2026-06-01 → 2026-12-23",
      );
    });
    const facts = within(form).getByRole("list", { name: "Fact changes" });
    expect(facts).toHaveTextContent("Review by: 2026-08-30 → 2027-03-23");
    expect(facts).not.toHaveTextContent("2026-12-22");
    expect(facts).not.toHaveTextContent("2027-03-22");
    // the owner's edit is kept across the new read
    expect(within(form).getByRole("textbox", { name: "Title" })).toHaveValue("Ads, edited");
  });

  it("a failed read after midnight turns approval off, shows the error and reads again soon (P19.31)", async () => {
    // the queue is read at 23:59 UTC on 2026-12-22; after midnight the read and its retry fail, so the
    // shown owner dates are yesterday's while the server would stamp 2026-12-23
    vi.useFakeTimers({ now: new Date("2026-12-22T23:59:00Z"), shouldAdvanceTime: true });
    const fake = new FakeReview();
    const held = (verified: string, due: string) =>
      proposal("mem-7", {
        verified_at: "2026-12-20",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-20",
        current_review_by: "2026-08-30",
        owner_verified_at: verified,
        owner_review_by: due,
      });
    fake.proposals = [held("2026-12-22", "2027-03-22")];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const form = await card(/Change to Ads/);
    fireEvent.click(within(form).getByRole("button", { name: "Edit and approve" }));
    expect(within(form).getByRole("button", { name: "Approve my version" })).toBeEnabled();
    fake.proposalsFailure = { status: 503, body: { detail: "The memory store is not available." } };
    fake.proposals = [held("2026-12-23", "2027-03-23")];
    act(() => {
      vi.advanceTimersByTime(2 * 60 * 1000);
    });
    expect(await screen.findByText("The memory store is not available.")).toBeInTheDocument();
    const save = within(form).getByRole("button", { name: "Approve my version" });
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(fake.sent.some((s) => s.path.endsWith("/proposals/mem-7/approve"))).toBe(false);
    // the store comes back: the next read is minutes away, not a night, and brings today's dates
    fake.proposalsFailure = null;
    act(() => {
      vi.advanceTimersByTime(60 * 1000);
    });
    await waitFor(() => {
      expect(within(form).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
        "Facts checked: 2026-06-01 → 2026-12-23",
      );
    });
    expect(within(form).getByRole("button", { name: "Approve my version" })).toBeEnabled();
    expect(screen.queryByText("The memory store is not available.")).toBeNull();
    await expectAccessible(document.body);
  });

  it("approval stays off while the failed post-midnight read retries (P19.32)", async () => {
    // the queue is read at 23:59 UTC on 2026-12-22; the read after midnight answers 503 and its retry
    // is still on the way: the query keeps yesterday's queue and a success state meanwhile
    vi.useFakeTimers({ now: new Date("2026-12-22T23:59:00Z"), shouldAdvanceTime: true });
    const fake = new FakeReview();
    const held = (verified: string, due: string) =>
      proposal("mem-7", {
        verified_at: "2026-12-20",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-20",
        current_review_by: "2026-08-30",
        owner_verified_at: verified,
        owner_review_by: due,
      });
    fake.proposals = [held("2026-12-22", "2027-03-22")];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const form = await card(/Change to Ads/);
    fireEvent.click(within(form).getByRole("button", { name: "Edit and approve" }));
    expect(within(form).getByRole("button", { name: "Approve my version" })).toBeEnabled();
    let release = () => {};
    fake.proposalsHold = new Promise<void>((resolve) => {
      release = resolve;
    });
    fake.proposalsFailOnce = {
      status: 503,
      body: { detail: "The memory store is not available." },
    };
    fake.proposals = [held("2026-12-23", "2027-03-23")];
    act(() => {
      vi.advanceTimersByTime(2 * 60 * 1000);
    });
    expect(await screen.findByText("The memory store is not available.")).toBeInTheDocument();
    const save = within(form).getByRole("button", { name: "Approve my version" });
    expect(save).toBeDisabled();
    expect(within(form).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
      "Facts checked: 2026-06-01 → 2026-12-22",
    );
    fireEvent.click(save);
    expect(fake.sent.some((s) => s.path.endsWith("/proposals/mem-7/approve"))).toBe(false);
    // the retry answers with today's queue: approval comes back with today's dates
    fake.proposalsHold = null;
    release();
    await waitFor(() => {
      expect(within(form).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
        "Facts checked: 2026-06-01 → 2026-12-23",
      );
    });
    expect(within(form).getByRole("button", { name: "Approve my version" })).toBeEnabled();
    expect(screen.queryByText("The memory store is not available.")).toBeNull();
  });

  it("Retry during the automatic retry keeps approval off until a read succeeds (P19 review r1)", async () => {
    // as P19.32, but the owner presses Retry while the automatic retry is on the way: the refetch cancels
    // it and starts a new read with no failure counted, the query still holds yesterday's queue in a
    // success state, and approval must stay off until that new read answers
    vi.useFakeTimers({ now: new Date("2026-12-22T23:59:00Z"), shouldAdvanceTime: true });
    const fake = new FakeReview();
    const held = (verified: string, due: string) =>
      proposal("mem-7", {
        verified_at: "2026-12-20",
        current_verified_at: "2026-06-01",
        review_by: "2027-03-20",
        current_review_by: "2026-08-30",
        owner_verified_at: verified,
        owner_review_by: due,
      });
    fake.proposals = [held("2026-12-22", "2027-03-22")];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const form = await card(/Change to Ads/);
    fireEvent.click(within(form).getByRole("button", { name: "Edit and approve" }));
    let release = () => {};
    fake.proposalsHold = new Promise<void>((resolve) => {
      release = resolve;
    });
    fake.proposalsFailOnce = {
      status: 503,
      body: { detail: "The memory store is not available." },
    };
    fake.proposals = [held("2026-12-23", "2027-03-23")];
    act(() => {
      vi.advanceTimersByTime(2 * 60 * 1000);
    });
    expect(await screen.findByText("The memory store is not available.")).toBeInTheDocument();
    // let the automatic retry start, then press Retry while it waits for the server
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    const save = within(form).getByRole("button", { name: "Approve my version" });
    expect(save).toBeDisabled();
    expect(screen.getByText("The memory store is not available.")).toBeInTheDocument();
    fireEvent.click(save);
    expect(fake.sent.some((s) => s.path.endsWith("/proposals/mem-7/approve"))).toBe(false);
    fireEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(within(form).getByRole("button", { name: "Approve" })).toBeDisabled();
    fireEvent.click(within(form).getByRole("button", { name: "Edit and approve" }));
    // the new read answers with today's queue: approval comes back with today's dates
    fake.proposalsHold = null;
    release();
    await waitFor(() => {
      expect(within(form).getByRole("list", { name: "Fact changes" })).toHaveTextContent(
        "Facts checked: 2026-06-01 → 2026-12-23",
      );
    });
    expect(within(form).getByRole("button", { name: "Approve my version" })).toBeEnabled();
    expect(screen.queryByText("The memory store is not available.")).toBeNull();
  });

  it("a failed refetch turns plain approval off until Retry reads the queue (P19.31)", async () => {
    const fake = new FakeReview();
    fake.proposals = [proposal("mem-1")];
    renderAt(fake, "/projects/p-1/memory?review=true");
    const held = await card(/Change to Ads/);
    expect(within(held).getByRole("button", { name: "Approve" })).toBeEnabled();
    fake.proposalsFailure = { status: 503, body: { detail: "The memory store is not available." } };
    // confirming a note refreshes the whole memory, the held-writes read included
    const other = await card(/^ASO keywords/);
    fireEvent.click(within(other).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("The memory store is not available.")).toBeInTheDocument();
    expect(within(held).getByRole("button", { name: "Approve" })).toBeDisabled();
    fake.proposalsFailure = null;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(within(held).getByRole("button", { name: "Approve" })).toBeEnabled();
    });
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
