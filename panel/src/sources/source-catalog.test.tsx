// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { tileState } from "@/sources/shared";
import { SourceCatalog, SourceCatalogDialog } from "@/sources/source-catalog";
import { expectAccessible } from "@/test/axe";
import { adsCard, connection, FakeSources, renderWithApi, revenueCard } from "@/test/sources";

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
  it("shows search, category chips with counts, the legend, tiles and the built-in ECB tile", async () => {
    renderCatalog(catalogFake());
    const search = await screen.findByRole("searchbox", { name: "Search sources" });
    expect(search).toHaveAttribute("placeholder", "Search 3 sources, e.g. RevenueCat or ads");
    const chips = within(screen.getByRole("group", { name: "Categories" })).getAllByRole("button");
    expect(chips.map((c) => c.textContent)).toEqual([
      "All3",
      "Revenue1",
      "Store0",
      "Ads1",
      "Analytics0",
      "Ad revenue0",
      "MMP0",
    ]);
    expect(chips[0]).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByText("Shared: connect once, assign to the projects you choose"),
    ).toBeInTheDocument();
    expect(screen.getByText("Project-only: a key for this project alone")).toBeInTheDocument();
    expect(tileNames()).toEqual(["revenuecat", "example_ads", "ecb_fx"]);
    const rc = screen.getByRole("button", { name: /^Connect RevenueCat/ });
    expect(rc).toHaveTextContent("Project-only · ~2 min");
    expect(screen.getByRole("button", { name: /^Connect Example Ads/ })).toHaveTextContent(
      "Shared · ~2 min",
    );
    // ECB is built in: a tile without a dialog
    expect(screen.getByText("ECB exchange rates")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /ECB/ })).toBeNull();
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
    fake.cards = [revenueCard(), adsCard([connection({ expires_at: "2026-11-08T12:00:00Z" })])];
    renderCatalog(fake);
    await screen.findByRole("list", { name: "Sources" });
    expect(tileNames()[0]).toBe("example_ads");
    const tile = screen.getByRole("button", { name: /^Manage Example Ads/ });
    expect(tile).toHaveTextContent(/Connected, Expires in \d+ days?/);
    expect(screen.getByText(/1 connected/)).toHaveTextContent("1 connected");
  });

  it("asks a project-only source's project when opened from Connections", async () => {
    const fake = catalogFake();
    fake.projectId = null;
    renderWithApi(fake, <SourceCatalogDialog projectId={null} />);
    fireEvent.click(await screen.findByRole("button", { name: "Connect a source" }));
    const catalog = await screen.findByRole("dialog", { name: "Connect a source" });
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
  it("says connected, expiring, expired or needs attention, from the saved connections only", () => {
    expect(tileState(adsCard(), NOW)).toBeNull();
    expect(tileState(adsCard([connection({ credential_set: false })]), NOW)).toBeNull();
    expect(tileState(adsCard([connection()]), NOW)).toEqual({ tone: "success", text: "Connected" });
    expect(tileState(adsCard([connection({ expires_at: "2026-11-08T12:00:00Z" })]), NOW)).toEqual({
      tone: "warning",
      text: "Expires in 3 days",
    });
    expect(tileState(adsCard([connection({ expires_at: "2026-11-06T00:00:00Z" })]), NOW)).toEqual({
      tone: "warning",
      text: "Expires in 1 day",
    });
    expect(tileState(adsCard([connection({ expires_at: "2027-03-01T00:00:00Z" })]), NOW)).toEqual({
      tone: "success",
      text: "Connected",
    });
    expect(tileState(adsCard([connection({ expires_at: "2026-11-01T00:00:00Z" })]), NOW)).toEqual({
      tone: "destructive",
      text: "Expired",
    });
    expect(tileState(adsCard([connection({ status: "auth_error" })]), NOW)).toEqual({
      tone: "destructive",
      text: "Needs attention",
    });
  });
});
