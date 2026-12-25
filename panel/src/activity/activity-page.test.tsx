// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  type ActivityEvent,
  type ActivityPage,
  createApiClient,
  getCsrfToken,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

function event(overrides: Partial<ActivityEvent>): ActivityEvent {
  return {
    event_id: "sign_in:1",
    at: "2026-12-21T14:05:00Z",
    kind: "sign_in",
    actor_kind: "admin",
    actor: "Admin",
    token_id: null,
    projects: [],
    summary: "Admin signed in to the panel",
    detail: null,
    error: false,
    first_at: null,
    call_count: null,
    error_count: null,
    calls: [],
    ...overrides,
  };
}

const SESSION = event({
  event_id: "session:000000000001",
  at: "2026-12-21T14:00:00Z",
  first_at: "2026-12-21T13:48:00Z",
  kind: "agent",
  actor_kind: "agent",
  actor: "Агент 東京 ✓",
  token_id: "tok-1",
  projects: [{ project_id: "p-puzzle", name: "Пазл 東京" }],
  summary: "2 calls: sql_query",
  call_count: 2,
  error_count: 0,
  calls: [
    {
      at: "2026-12-21T14:00:00Z",
      tool: "sql_query",
      summary: "sql_query (project p-puzzle)",
      arguments: '{"sql": "<script>alert(1)</script>"}',
      error: null,
      duration_ms: 1234,
      row_count: 57,
    },
    {
      at: "2026-12-21T13:48:00Z",
      tool: "project_overview",
      summary: "project_overview (project p-puzzle)",
      arguments: "{}",
      error: null,
      duration_ms: 8,
      row_count: null,
    },
  ],
});

/** An in-memory stand-in for `GET /api/activity`: two pages, the second after the cursor. */
class FakeActivity {
  requests: URL[] = [];
  pages: ActivityPage[] = [
    { events: [event({}), SESSION], next_cursor: "c1" },
    {
      events: [
        event({
          event_id: "pull:1",
          at: "2026-12-20T09:58:00Z",
          kind: "pull",
          actor_kind: "mia",
          actor: "MIA",
          summary: "Sync of revenue from revenuecat failed",
          detail: "HTTP 401",
          error: true,
        }),
      ],
      next_cursor: null,
    },
  ];
  hold = false;

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/activity") {
      this.requests.push(url);
      if (this.hold) return new Promise<Response>(() => undefined);
      const page = url.searchParams.get("cursor") === "c1" ? this.pages[1] : this.pages[0];
      return json(url.searchParams.has("kind") ? { events: [], next_cursor: null } : page);
    }
    if (url.pathname === "/api/projects") {
      return json([{ project_id: "p-puzzle", name: "Пазл 東京", apps: [] }]);
    }
    if (url.pathname === "/api/setup") return json({ completed: true });
    if (url.pathname === "/api/connections") return json([]);
    if (url.pathname === "/api/actions") return json({ actions: [] });
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeActivity) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: "/activity" })} client={client} />);
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("activity page (P24.03)", () => {
  it("lists the stream newest first with sessions, untrusted text and older pages", async () => {
    const { container } = renderPanel(new FakeActivity());
    await screen.findByRole("heading", { level: 1, name: "Activity" });
    const list = await screen.findByRole("list", { name: "Activity" });
    const rows = within(list)
      .getAllByRole("listitem")
      .filter((li) => li.parentElement === list);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("2026-12-21 14:05 UTC");
    expect(rows[0]).toHaveTextContent("Sign-in");
    expect(rows[0]).toHaveTextContent("All projects");
    const session = rows[1] as HTMLElement;
    expect(session).toHaveTextContent("2026-12-21 13:48 UTC – 14:00 UTC");
    expect(session).toHaveTextContent("Агент 東京 ✓");
    expect(session).toHaveTextContent("Пазл 東京");
    // agent text is shown as text, intact, never as markup
    expect(within(session).getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(document.body).not.toHaveTextContent(/\bAM\b|\bPM\b/);
    // P24 review r1 (P24-R0-3): what the removed Recent calls tab showed, per request
    const requests = within(session).getByRole("list", { name: "Requests in this session" });
    const calls = within(requests).getAllByRole("listitem");
    expect(calls[0]).toHaveTextContent("1,234 ms · 57 rows");
    expect(calls[1]).toHaveTextContent("8 ms");
    expect(calls[1]).not.toHaveTextContent("rows");

    fireEvent.click(screen.getByRole("button", { name: "Show older events" }));
    await screen.findByText("Sync of revenue from revenuecat failed");
    expect(screen.getByText("HTTP 401")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show older events" })).toBeNull();
    await expectAccessible(container);
  });

  it("sends the filters and carries them on the export links", async () => {
    const server = new FakeActivity();
    renderPanel(server);
    await screen.findByRole("list", { name: "Activity" });
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-puzzle" } });
    fireEvent.change(screen.getByLabelText("Who"), { target: { value: "agent" } });
    fireEvent.change(screen.getByLabelText("From (UTC day)"), { target: { value: "2026-12-20" } });
    fireEvent.change(screen.getByLabelText("To (UTC day)"), { target: { value: "2026-12-21" } });
    await waitFor(() => {
      const last = server.requests.at(-1);
      expect(last?.searchParams.get("until")).toBe("2026-12-21T23:59:59Z");
    });
    const last = server.requests.at(-1) as URL;
    expect(last.searchParams.get("project")).toBe("p-puzzle");
    expect(last.searchParams.get("actor")).toBe("agent");
    expect(last.searchParams.get("since")).toBe("2026-12-20T00:00:00Z");
    const csv = screen.getByRole("link", { name: "Export CSV" }).getAttribute("href") ?? "";
    expect(csv).toBe(
      "/api/activity/export?project=p-puzzle&actor=agent&since=2026-12-20T00%3A00%3A00Z&until=2026-12-21T23%3A59%3A59Z&format=csv",
    );
    const jsonl =
      screen.getByRole("link", { name: "Export JSON lines" }).getAttribute("href") ?? "";
    expect(jsonl).toContain("project=p-puzzle&actor=agent");
    expect(jsonl.endsWith("format=jsonl")).toBe(true);

    fireEvent.change(screen.getByLabelText("Kind"), { target: { value: "memory" } });
    expect(await screen.findByText("Nothing matches these filters")).toBeInTheDocument();
  });

  it("shows a loading state, then the empty state of a new install", async () => {
    const server = new FakeActivity();
    server.hold = true;
    const view = renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Activity" });
    expect(await screen.findByRole("status")).toBeInTheDocument();
    view.unmount();

    const empty = new FakeActivity();
    empty.pages = [{ events: [], next_cursor: null }];
    renderPanel(empty);
    expect(await screen.findByText("Nothing happened yet")).toBeInTheDocument();
    expect(screen.getByText(/Ask your agent a question/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show older events" })).toBeNull();
  });
});

describe("who wrote the quoted text (P24.37)", () => {
  it("names the author of each untrusted text box", async () => {
    const server = new FakeActivity();
    server.pages = [
      {
        events: [
          event({
            event_id: "memory:1",
            kind: "memory",
            actor_kind: "agent",
            actor: "Claude Code",
            summary: "Memory note proposed",
            detail: "Launch week starts Monday",
          }),
          event({
            event_id: "action:1",
            kind: "action",
            actor_kind: "admin",
            actor: "Admin",
            summary: "Ad change rejected",
            detail: "Too early in the week",
          }),
          event({
            event_id: "pull:9",
            kind: "pull",
            actor_kind: "mia",
            actor: "MIA",
            summary: "Sync of revenue from revenuecat failed",
            detail: "HTTP 401",
            error: true,
          }),
          event({
            event_id: "memory:2",
            kind: "memory",
            actor_kind: "agent",
            actor: "<b>x</b>",
            summary: "Memory note proposed",
            detail: "Unicode 東京 note",
          }),
        ],
        next_cursor: null,
      },
    ];
    const { container } = renderPanel(server);
    await screen.findByText("Launch week starts Monday");
    expect(screen.getByText("Written by the agent Claude Code")).toBeInTheDocument();
    expect(screen.getByText("Written by you (Admin)")).toBeInTheDocument();
    expect(screen.getByText("Error the source returned")).toBeInTheDocument();
    expect(screen.getByText("Written by the agent <b>x</b>")).toBeInTheDocument();
    expect(container.querySelector("figcaption b")).toBeNull();
    expect(screen.queryByText("Text from an agent, a person or a source")).not.toBeInTheDocument();
  });
});

describe("the local agent (P24.80)", () => {
  it("shows the grant event as Local agent allowed by Admin with no token name box", async () => {
    const server = new FakeActivity();
    server.pages = [
      {
        events: [
          event({
            event_id: "token_created:grant_1",
            kind: "token",
            token_id: "local_agent",
            summary: "Local agent allowed",
            detail: null,
          }),
        ],
        next_cursor: null,
      },
    ];
    renderPanel(server);
    const row = (await screen.findByText("Local agent allowed")).closest("li");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("Admin");
    expect(screen.queryByText("Token name you typed")).not.toBeInTheDocument();
  });
});

describe("a repeated quote shows once (P24.66)", () => {
  function memoryEvent(n: number, overrides: Partial<ActivityEvent> = {}): ActivityEvent {
    return event({
      event_id: `memory:${String(n)}`,
      at: `2026-12-21T14:0${String(9 - n)}:00Z`,
      kind: "memory",
      actor_kind: "mia",
      actor: "MIA",
      summary: "Memory note added",
      detail: "demo seed",
      ...overrides,
    });
  }

  function serverWith(events: ActivityEvent[]): FakeActivity {
    const server = new FakeActivity();
    server.pages = [{ events, next_cursor: null }];
    return server;
  }

  function boxes(): HTMLElement[] {
    return Array.from(document.querySelectorAll<HTMLElement>("figure"));
  }

  it("folds three equal MIA memory events into one box on the first row", async () => {
    renderPanel(serverWith([memoryEvent(1), memoryEvent(2), memoryEvent(3)]));
    const list = await screen.findByRole("list", { name: "Activity" });
    const rows = within(list)
      .getAllByRole("listitem")
      .filter((li) => li.parentElement === list);
    expect(rows).toHaveLength(3);
    expect(boxes()).toHaveLength(1);
    expect(within(rows[0] as HTMLElement).getByText("demo seed")).toBeInTheDocument();
    expect(
      within(rows[0] as HTMLElement).getByText(
        "Recorded by MIA; it may quote the source or ad platform · same text on the next 2 events",
      ),
    ).toBeInTheDocument();
    expect(rows[1]?.querySelector("figure")).toBeNull();
    expect(rows[2]?.querySelector("figure")).toBeNull();
  });

  it("breaks the run on a different detail, actor or kind in between", async () => {
    for (const between of [
      { detail: "other text" },
      { actor: "MIA scheduler" },
      { kind: "pull" as const },
    ]) {
      const view = renderPanel(
        serverWith([memoryEvent(1), memoryEvent(2, between), memoryEvent(3)]),
      );
      await screen.findByRole("list", { name: "Activity" });
      expect(boxes()).toHaveLength(3);
      expect(screen.queryByText(/same text on the next/)).toBeNull();
      view.unmount();
    }
  });

  it("keeps two boxes for two agents writing the same text, and keeps markup literal", async () => {
    const agent = (n: number, actor: string) =>
      memoryEvent(n, { actor_kind: "agent", actor, detail: "<b>x</b>" });
    const { container } = renderPanel(
      serverWith([agent(1, "Claude Code"), agent(2, "Codex"), agent(3, "Codex")]),
    );
    await screen.findByRole("list", { name: "Activity" });
    expect(boxes()).toHaveLength(2);
    expect(
      screen.getByText("Written by the agent Codex · same text on the next 1 event"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("<b>x</b>")).toHaveLength(2);
    expect(container.querySelector("pre b")).toBeNull();
  });
});
