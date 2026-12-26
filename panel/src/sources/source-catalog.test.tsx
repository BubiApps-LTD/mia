// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { ConnectionSummary, OutboundSource } from "@/api/client";
import { cardHealth, connectionHealth } from "@/connections/state";
import { SourceCatalog, SourceCatalogDialog } from "@/sources/source-catalog";
import { expectAccessible } from "@/test/axe";
import { adsCard, connection, FakeSources, renderWithApi, revenueCard } from "@/test/sources";
import { PUBLISHING_OK } from "@/test/warehouse";

// P13.07: one catalog for the wizard's Sources step, the project's Sources tab and Connections.

const NOW = new Date("2026-11-05T12:00:00Z");

function renderCatalog(fake: FakeSources) {
  renderWithApi(fake, <SourceCatalog projectId={fake.projectId} />);
}

function catalogFake(): FakeSources {
  const fake = new FakeSources();
  fake.cards = [revenueCard(), adsCard()];
  return fake;
}

function tileNames(): string[] {
  const list = screen.getByRole("list", { name: "Sources" });
  return within(list)
    .getAllByRole("listitem")
    .map((li) => li.querySelector("[data-source]")?.getAttribute("data-source") ?? "");
}

describe("source catalog", () => {
  it("wraps long tile names instead of cutting them and tells the two Firebase sources apart (V-17)", async () => {
    const fake = new FakeSources();
    fake.cards = [
      {
        ...adsCard(),
        source: "ga4",
        display_name: "GA4 (Firebase Analytics)",
        category: "analytics",
      },
      {
        ...adsCard(),
        source: "bigquery_bridge",
        display_name: "Firebase raw events (BigQuery)",
        category: "analytics",
      },
    ];
    renderCatalog(fake);
    const ga4 = await screen.findByRole("button", { name: /GA4 \(Firebase Analytics\)/ });
    expect(ga4).toHaveTextContent("Events and audiences via the GA4 API");
    // R-15, P24.67: the hint is one clamped line; `block` would override line-clamp's -webkit-box display
    // and let it take two lines, which pushed the catalog past one screen at 1280x720
    const hint = within(ga4).getByText("Events and audiences via the GA4 API");
    expect(hint.className).toContain("line-clamp-1");
    expect(hint.className.split(" ")).not.toContain("block");
    const bq = screen.getByRole("button", { name: /Firebase raw events \(BigQuery\)/ });
    expect(bq).toHaveTextContent("Needs the BigQuery export");
    const name = within(bq).getByText("Firebase raw events (BigQuery)");
    expect(name.className).not.toContain("truncate");
    expect(name.className).toContain("line-clamp-2");
    // V-40: a tile is a card with a 1 px border and a hover lift; 2 px is for form controls only
    expect(bq.className).not.toContain("border-2");
    expect(bq.className).toContain("hover:shadow-md");
  });

  it("says on its tile that a source does not sync in this version (P14.08)", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), syncs: false }, revenueCard()];
    renderCatalog(fake);
    const ads = await screen.findByRole("button", { name: /Example Ads/ });
    expect(ads).toHaveTextContent("Not syncing in this version");
    expect(ads).not.toHaveTextContent("~2 min");
    const revenue = screen.getByRole("button", { name: /RevenueCat/ });
    expect(revenue).not.toHaveTextContent("Not syncing");
    expect(revenue).toHaveTextContent("~2 min");
  });

  // P24.66 (INDIE-19): the minutes on a tile are the setup time, and a long line wraps instead of being cut
  it("says what a tile's minutes measure and wraps the line", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), setup_minutes: 15 }, revenueCard()];
    renderCatalog(fake);
    const ads = await screen.findByRole("button", { name: /Example Ads/ });
    expect(ads).toHaveTextContent("Shared · ~15 min to set up");
    const line = within(ads).getByText(
      (_, node) =>
        node?.textContent === "Shared · ~15 min to set up" &&
        node.tagName === "SPAN" &&
        node.children.length === 1,
    );
    expect(line.className).not.toContain("truncate");
    expect(line.parentElement?.className).not.toContain("whitespace-nowrap");
    // P24.67: on a tile narrower than 15rem (four columns at 1280x720) the level word is for screen
    // readers only and the Share/Lock icon with the legend above names it, so the minutes keep one line
    // and the catalog keeps one screen; a wider tile shows "Shared · " too
    expect(ads.className).toContain("@container");
    const level = within(line).getByText("Shared ·");
    expect(level.className).toContain("@max-[15rem]:sr-only");
  });

  // P24.64: a narrow tile wraps "Not syncing in this version" instead of cutting it
  it("never cuts Not syncing in this version on a tile", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), syncs: false }, revenueCard()];
    renderCatalog(fake);
    const ads = await screen.findByRole("button", { name: /Example Ads/ });
    const line = ads.querySelector<HTMLElement>("[data-not-syncing]");
    expect(line).toHaveTextContent("Not syncing in this version");
    expect(line?.className).not.toContain("truncate");
    expect(line?.parentElement?.className).not.toContain("whitespace-nowrap");
  });

  it("lists a source that cannot sync apart, under Coming, and says why (P24.05, X-33)", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), syncs: false }, revenueCard()];
    renderCatalog(fake);
    await screen.findByRole("button", { name: /RevenueCat/ });
    expect(tileNames()).not.toContain("example_ads");
    const coming = screen.getByRole("region", { name: "Coming in a later version" });
    expect(coming).toHaveTextContent(
      "MIA has no scheduled pull for these sources yet, so their keys cannot be saved.",
    );
    const list = within(coming).getByRole("list");
    expect(within(list).getByRole("button", { name: /Example Ads/ })).toHaveTextContent(
      "Not syncing in this version",
    );
  });

  it("has no Coming section when every source syncs (the label follows the connector only)", async () => {
    renderCatalog(catalogFake());
    await screen.findByRole("button", { name: /RevenueCat/ });
    expect(screen.queryByRole("region", { name: "Coming in a later version" })).toBeNull();
    expect(screen.queryByText("Not syncing in this version")).toBeNull();
  });

  it("shows search, category chips with counts, the legend, tiles and the built-in ECB tile", async () => {
    renderCatalog(catalogFake());
    const search = await screen.findByRole("searchbox", { name: "Search sources" });
    // P13.28 (R-15): one label, no count that differs between the setup and project catalogs
    expect(search).toHaveAttribute("placeholder", "Search sources, e.g. RevenueCat or ads");
    // equal tile heights in a row (R-15): each tile fills its stretched grid cell (measured as drawn
    // in e2e/sources.spec.ts)
    const grid = screen.getByRole("list", { name: "Sources" });
    for (const tile of within(grid).getAllByRole("listitem")) {
      expect((tile.firstElementChild as HTMLElement).className).toContain("h-full");
    }
    const chips = within(screen.getByRole("group", { name: "Categories" })).getAllByRole("button");
    // P13.20 (V-29): the glossary's words, and "Code" for the GitHub tile; P13.32: a category with no
    // source on this screen has no chip
    expect(chips.map((c) => c.textContent)).toEqual(["All4", "Revenue1", "Ads1", "Code1"]);
    expect(chips[0]).toHaveAttribute("aria-pressed", "true");
    // P24.67 (ADR-0057): a pressed filter chip is neutral, never the primary fill
    expect(chips[0]?.className).toContain("bg-secondary");
    expect(chips[0]?.className).not.toMatch(/bg-primary/);
    expect(
      screen.getByText("Shared: connect once, assign to the projects you choose"),
    ).toBeInTheDocument();
    expect(screen.getByText("Project-only: a key for this project alone")).toBeInTheDocument();
    expect(tileNames()).toEqual(["revenuecat", "example_ads", "ecb_fx", "github"]);
    const rc = screen.getByRole("button", { name: /^Connect RevenueCat/ });
    expect(rc).toHaveTextContent("Project-only · ~2 min to set up");
    expect(screen.getByRole("button", { name: /^Connect Example Ads/ })).toHaveTextContent(
      "Shared · ~2 min to set up",
    );
    // ECB is built in: a tile without a dialog
    expect(screen.getByText("ECB exchange rates")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /ECB/ })).toBeNull();
    // P23.03: one line under the tiles while the source-marks flag shows logos
    expect(
      screen.getByText("Logos are trademarks of their owners and show compatibility only."),
    ).toBeInTheDocument();
  });

  it("filters by search and category and offers to search all categories", async () => {
    renderCatalog(catalogFake());
    const search = await screen.findByRole("searchbox", { name: "Search sources" });
    fireEvent.change(search, { target: { value: "revenue" } });
    expect(tileNames()).toEqual(["revenuecat"]);
    fireEvent.change(search, { target: { value: "exchange" } });
    expect(tileNames()).toEqual(["ecb_fx"]);
    fireEvent.change(search, { target: { value: "ads" } });
    expect(tileNames()).toEqual(["example_ads"]);
    fireEvent.click(screen.getByRole("button", { name: "Revenue1" }));
    expect(screen.getByRole("status")).toHaveTextContent("No sources match “ads” in Revenue.");
    fireEvent.click(screen.getByRole("button", { name: "Search all categories" }));
    expect(tileNames()).toEqual(["example_ads"]);
  });

  it("shows GitHub under Code as a link to the project's Repositories tab (P13.20)", async () => {
    renderCatalog(catalogFake());
    await screen.findByRole("list", { name: "Sources" });
    fireEvent.click(screen.getByRole("button", { name: "Code1" }));
    expect(tileNames()).toEqual(["github"]);
    expect(screen.getByRole("link", { name: /GitHub/ })).toHaveAttribute(
      "href",
      "/projects/p-snap/repos",
    );
  });

  it("leaves out the sources listed above it and the connected count (P13.20)", async () => {
    const fake = catalogFake();
    renderWithApi(fake, <SourceCatalog projectId="p-snap" exclude={["revenuecat"]} />);
    await screen.findByRole("list", { name: "Sources" });
    expect(tileNames()).toEqual(["example_ads", "ecb_fx", "github"]);
    // P13.32: its only source is listed above, so the Revenue chip is gone, not "Revenue 0"
    expect(screen.queryByRole("button", { name: /^Revenue/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Ads1" })).toBeInTheDocument();
    expect(screen.queryByText(/connected to this project/)).toBeNull();
  });

  it("keeps a provider's dialog open when its source moves to the list above (P13.24)", async () => {
    // assigning a shared source in its dialog lists it above the catalog, which then leaves its tile out
    function Tab() {
      const [exclude, setExclude] = useState<string[]>([]);
      return (
        <>
          <button
            type="button"
            onClick={() => {
              setExclude(["example_ads"]);
            }}
          >
            list it above
          </button>
          <SourceCatalog projectId="p-snap" exclude={exclude} />
        </>
      );
    }
    renderWithApi(catalogFake(), <Tab />);
    fireEvent.click(await screen.findByRole("button", { name: /^Connect Example Ads/ }));
    expect(screen.getByRole("dialog", { name: "Connect Example Ads" })).toBeInTheDocument();
    fireEvent.click(screen.getByText("list it above"));
    // the tile is gone (the open modal hides the grid from the accessibility tree)
    expect(document.querySelector("li [data-source=example_ads]")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Connect Example Ads" })).toBeInTheDocument();
  });

  it("leaves GitHub and the Code chip out of the wizard, whose next step is GitHub", async () => {
    renderWithApi(catalogFake(), <SourceCatalog projectId="p-snap" inWizard />);
    await screen.findByRole("list", { name: "Sources" });
    expect(tileNames()).toEqual(["revenuecat", "example_ads", "ecb_fx"]);
    expect(screen.queryByRole("button", { name: /^Code/ })).toBeNull();
    expect(screen.getByRole("button", { name: "All3" })).toBeInTheDocument();
  });

  it('focuses the search with "/" unless the owner is typing', async () => {
    renderCatalog(catalogFake());
    const search = await screen.findByRole("searchbox", { name: "Search sources" });
    fireEvent.keyDown(document.body, { key: "/" });
    expect(search).toHaveFocus();
    fireEvent.change(search, { target: { value: "x" } });
    fireEvent.keyDown(search, { key: "/" });
    expect(search).toHaveFocus();
  });

  it("puts connected sources first with their state", async () => {
    const fake = catalogFake();
    const soon = new Date(Date.now() + 3 * 86_400_000).toISOString();
    fake.cards = [revenueCard(), adsCard([connection({ expires_at: soon })])];
    renderCatalog(fake);
    await screen.findByRole("list", { name: "Sources" });
    expect(tileNames()[0]).toBe("example_ads");
    const tile = screen.getByRole("button", { name: /^Manage Example Ads/ });
    expect(tile).toHaveTextContent(/Key verified, Expires in \d+ days?/);
    expect(screen.getByText(/1 connected/)).toHaveTextContent("1 connected");
  });

  it("asks a project-only source's project when opened from Connections", async () => {
    const fake = catalogFake();
    fake.projectId = null;
    renderWithApi(fake, <SourceCatalogDialog projectId={null} />);
    fireEvent.click(await screen.findByRole("button", { name: "Connect a source" }));
    const catalog = await screen.findByRole("dialog", { name: "Connect a source" });
    // V-42: plain copy, no keyboard hint
    expect(catalog).toHaveAccessibleDescription("Pick a source. Each one takes a few minutes.");
    fireEvent.click(await within(catalog).findByRole("button", { name: /^Connect RevenueCat/ }));
    const dialog = await screen.findByRole("dialog", { name: "Connect RevenueCat" });
    const project = within(dialog).getByLabelText("Project");
    expect(await within(project).findByRole("option", { name: "Snap Notes" })).toBeInTheDocument();
    // Esc closes the provider dialog first, then the catalog
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Connect RevenueCat" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Connect a source" })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("has no critical or serious axe findings", async () => {
    renderCatalog(catalogFake());
    await screen.findByRole("list", { name: "Sources" });
    await expectAccessible();
  });
});

describe("tile state", () => {
  it("says the key state from the saved connections only, never Connected (P13.25)", () => {
    expect(cardHealth(adsCard(), undefined, NOW)).toBeNull();
    expect(cardHealth(adsCard([connection({ credential_set: false })]), undefined, NOW)).toBeNull();
    expect(cardHealth(adsCard([connection()]), undefined, NOW)).toEqual({
      kind: "verified",
      text: "Key verified",
    });
    expect(
      cardHealth(adsCard([connection({ expires_at: "2026-11-08T12:00:00Z" })]), undefined, NOW),
    ).toEqual({ kind: "expiring", text: "Expires in 3 days" });
    expect(
      cardHealth(adsCard([connection({ expires_at: "2026-11-06T00:00:00Z" })]), undefined, NOW),
    ).toEqual({ kind: "expiring", text: "Expires in 1 day" });
    expect(
      cardHealth(adsCard([connection({ expires_at: "2027-03-01T00:00:00Z" })]), undefined, NOW),
    ).toEqual({ kind: "verified", text: "Key verified" });
    expect(
      cardHealth(adsCard([connection({ expires_at: "2026-11-01T00:00:00Z" })]), undefined, NOW),
    ).toEqual({ kind: "attention", text: "Expired" });
    expect(cardHealth(adsCard([connection({ status: "auth_error" })]), undefined, NOW)).toEqual({
      kind: "attention",
      text: "Needs attention",
    });
    // R-02: an untested key or a saved OAuth client without its sign-in is never "Connected"
    expect(cardHealth(adsCard([connection({ status: "untested" })]), undefined, NOW)).toEqual({
      kind: "untested",
      text: "Key not tested",
    });
    expect(
      cardHealth(
        adsCard([connection({ status: "untested", needs_sign_in: true })]),
        undefined,
        NOW,
      ),
    ).toEqual({ kind: "needs_sign_in", text: "Needs sign-in" });
  });

  it("drives the built-in ECB tile from its connection summary (P14.06)", async () => {
    const fake = catalogFake();
    const ecb = {
      ...connectionSummary("builtin-ecb-fx"),
      source: "ecb_fx",
      display_name: "ECB exchange rates",
      credential_set: false,
    };
    fake.summaries = [{ ...ecb, sync: { ...ecb.sync, feeds_attention: 1 } }];
    renderCatalog(fake);
    const list = await screen.findByRole("list", { name: "Sources" });
    const tile = list.querySelector<HTMLElement>('[data-source="ecb_fx"]');
    expect(tile).not.toBeNull();
    await within(tile as HTMLElement).findByText("Needs attention");
    expect(tile).not.toHaveTextContent("no setup");
    // the Connections list says the same: never "No credential" for the built-in source
    const data = { ...ecb, sync: { ...ecb.sync, has_data: true } };
    expect(connectionHealth(data, NOW)).toEqual({ kind: "data", text: "Data available" });
  });

  it("says why the ECB tile is off and never claims always on (P24.55)", async () => {
    const ecbRow = (reason: OutboundSource["off_reason"]): OutboundSource => ({
      source: "ecb_fx",
      display_name: "ECB exchange rates (built-in)",
      hosts: ["data-api.ecb.europa.eu"],
      connections: 0,
      last_pull_finished_at: null,
      on: false,
      off_reason: reason ?? null,
      refused: [],
      host_reasons: {},
    });
    const demo = catalogFake();
    demo.outbound = [ecbRow("demo")];
    // P24.85: the demo has its built-in connection (not demo data) but its pull is off
    demo.summaries = [
      {
        ...connectionSummary("builtin-ecb-fx"),
        source: "ecb_fx",
        credential_set: false,
        demo: false,
      },
    ];
    const view = renderWithApi(demo, <SourceCatalog projectId={demo.projectId} />);
    const tile = () =>
      screen
        .getByRole("list", { name: "Sources" })
        .querySelector<HTMLElement>('[data-source="ecb_fx"]');
    await within(await screen.findByRole("list", { name: "Sources" })).findByText(
      "Built in · off while only demo data is here: the demo uses its own sample rates",
    );
    expect(tile()).not.toHaveTextContent("always on");
    view.unmount();

    const waiting = catalogFake();
    waiting.outbound = [ecbRow("no_source_yet")];
    const second = renderWithApi(waiting, <SourceCatalog projectId={waiting.projectId} />);
    await within(await screen.findByRole("list", { name: "Sources" })).findByText(
      "Built in · starts when you connect your first source",
    );
    second.unmount();

    const fresh = catalogFake();
    fresh.outbound = [ecbRow("not_added")];
    renderCatalog(fresh);
    await within(await screen.findByRole("list", { name: "Sources" })).findByText(
      "Built in · starts with MIA's scheduler",
    );
    expect(tile()).not.toHaveTextContent("always on");
  });

  it("says Built in while the outbound rows load", async () => {
    const fake = catalogFake();
    fake.hold("GET /api/settings");
    renderCatalog(fake);
    const list = await screen.findByRole("list", { name: "Sources" });
    const tile = list.querySelector<HTMLElement>('[data-source="ecb_fx"]') as HTMLElement;
    expect(within(tile).getByText("Built in")).toBeInTheDocument();
    expect(tile).not.toHaveTextContent("always on");
  });

  it("says a demo Meta Ads tile is demo data only, in two clamped lines (P24.55)", async () => {
    const fake = new FakeSources();
    fake.cards = [
      {
        ...adsCard([connection({ connection_id: "conn-meta_ads", credential_set: false })]),
        source: "meta_ads",
        display_name: "Meta Ads",
        syncs: false,
      },
    ];
    fake.summaries = [
      {
        ...connectionSummary("conn-meta_ads"),
        source: "meta_ads",
        credential_set: false,
        demo: true,
        demo_data: true,
        available_in_this_version: false,
      },
    ];
    renderCatalog(fake);
    const tile = await screen.findByRole("button", { name: /Meta Ads/ });
    const text = await within(tile).findByText("Demo data only: not available in this version");
    expect(text.className).toContain("line-clamp-2");
    expect(tile).not.toHaveTextContent(/Demo data$/);
  });

  it("reads the data state from the connection summaries when they are loaded", () => {
    const summary = {
      ...connectionSummary("conn-new"),
      sync: { ...connectionSummary("conn-new").sync, activity: "running" as const },
    };
    expect(cardHealth(adsCard([connection()]), [summary], NOW)).toEqual({
      kind: "syncing",
      text: "Syncing",
    });
    const data = {
      ...summary,
      sync: { ...summary.sync, activity: "idle" as const, has_data: true },
    };
    expect(cardHealth(adsCard([connection()]), [data], NOW)).toEqual({
      kind: "data",
      text: "Data available",
    });
  });
});

function connectionSummary(id: string): ConnectionSummary {
  return {
    connection_id: id,
    source: "example_ads",
    display_name: "Studio ads",
    level: "account",
    owner_project_id: null,
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    demo_data: false,
    writes_available: false,
    writes_enabled: false,
    available_in_this_version: true,
    projects: [],
    streams_on: 1,
    streams_total: 1,
    sync_every: "3h",
    history_paused: false,
    history_depth_max: 0,
    last_sync_at: null,
    sync: {
      activity: "idle",
      has_data: false,
      feeds_total: 1,
      feeds_done: 0,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      awaiting_publish: false,
      next_run_at: null,
      covered_through: null,
      can_sync_now: true,
    },
    warehouse: PUBLISHING_OK,
  };
}
