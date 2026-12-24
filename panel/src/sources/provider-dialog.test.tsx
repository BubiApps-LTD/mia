// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SEARCH_LABEL } from "@/components/list-search";
import { SYNC_EVERY_RANGE_ERROR } from "@/connections/sync-every";
import { credentialLabel } from "@/sources/field-label";
import { CONNECTED_CLOSE_MS, NOT_SYNCING, UNCONFIRMED_SAVE } from "@/sources/provider-dialog";
import { SourceCatalog } from "@/sources/source-catalog";
import { expectAccessible } from "@/test/axe";
import {
  adsCard,
  connection,
  FakeSources,
  GUIDE,
  renderWithApi,
  revenueCard,
} from "@/test/sources";

// P13.07: a catalog tile opens that provider's dialog (Connect → Assign → Done, or Manage). The P2.06
// card behaviour carries over: the guide, the notice, the generated form, the test, discovery and
// marking a part for the project.

function renderCatalog(fake: FakeSources) {
  renderWithApi(fake, <SourceCatalog projectId={fake.projectId} />);
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

async function openTile(name: RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog");
}

describe("provider dialog", () => {
  it("labels a docs-verified source and leaves an account-verified one unlabelled", async () => {
    // P12.15, ADR-0033: a connector no real account has checked says so on its card
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), verification: "docs" }];
    renderCatalog(fake);
    const dialog = await openTile(/^Connect Example Ads/);
    expect(within(dialog).getByText("Docs-verified:").parentElement).toHaveTextContent(
      /checked against the official API documentation, not yet on a real account/,
    );
    await expectAccessible(dialog);
  });

  it("says a source that does not sync yet cannot be connected and saves nothing (P14.08)", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), syncs: false }];
    renderCatalog(fake);
    const dialog = await openTile(/^Connect Example Ads/);
    expect(within(dialog).getByRole("status")).toHaveTextContent(
      `${NOT_SYNCING}. MIA cannot pull Example Ads data on a schedule yet, so it cannot be connected.`,
    );
    const save = within(dialog).getByRole("button", { name: "Test and save" });
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("API token"), { target: { value: "tok-1" } });
    fireEvent.submit(within(dialog).getByRole("form"));
    expect(fake.requests.filter((r) => r.route.startsWith("POST"))).toEqual([]);
    await expectAccessible(dialog);
  });

  it("shows no verification label for a source checked on a real account", async () => {
    renderCatalog(new FakeSources());
    const dialog = await openTile(/^Connect Example Ads/);
    expect(within(dialog).queryByText("Docs-verified:")).toBeNull();
  });

  it("shows the notice, only the required fields, and folds the guide and the optional fields", async () => {
    renderCatalog(new FakeSources());
    const dialog = await openTile(/^Connect Example Ads/);
    expect(within(dialog).getByRole("heading", { name: "Connect Example Ads" })).toBeVisible();
    expect(within(dialog).getAllByRole("form")).toHaveLength(1); // exactly one provider form
    expect(within(dialog).getByText(/accepts company accounts only/)).toBeInTheDocument();
    expect(within(dialog).getByRole("list", { name: "Steps" })).toHaveTextContent(
      "1Connect→2Assign→3Done",
    );
    expect(within(dialog).getByLabelText("API token")).toHaveAttribute("type", "password");
    const region = within(dialog).getByLabelText("Region");
    expect(region.tagName).toBe("SELECT");
    expect(
      within(region)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Choose…", "eu", "us"]);
    expect(region).toHaveAccessibleDescription("Where the account lives.");
    // the optional field and the connection name wait under "More options"
    expect(within(dialog).queryByLabelText("Key file (optional)")).toBeNull();
    expect(within(dialog).queryByLabelText("Connection name")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "More options" }));
    expect(within(dialog).getByLabelText("Key file (optional)").tagName).toBe("TEXTAREA");
    expect(within(dialog).getByLabelText("Connection name")).toHaveValue("Example Ads");
    // "How to get the key" is collapsed, with the effort next to it
    const how = within(dialog).getByRole("button", { name: /How to get the key/ });
    expect(how).toHaveAttribute("aria-expanded", "false");
    expect(how).toHaveTextContent("About 2 min to set up");
    fireEvent.click(how);
    expect(within(dialog).getByRole("link", { name: /Open Example Ads/ })).toHaveAttribute(
      "href",
      "https://console.example.com/",
    );
    expect(within(dialog).getByText(/Create an API token/)).toBeInTheDocument();
    // P13.14: each official guide is named by its destination, never "Official setup guide 1"
    expect(within(dialog).getByRole("link", { name: "Example docs: API tokens" })).toHaveAttribute(
      "href",
      GUIDE,
    );
    expect(within(dialog).queryByRole("link", { name: /setup guide/i })).toBeNull();
  });

  it("keeps the export bucket out of the key guide, under its own advanced group (V-18, P13.23)", async () => {
    const fake = new FakeSources();
    fake.cards = [revenueCard()];
    renderCatalog(fake);
    const dialog = await openTile(/^Connect RevenueCat/);
    expect(within(dialog).queryByLabelText("Folder inside the bucket (optional)")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "More options" }));
    const group = within(dialog).getByRole("group", { name: "Advanced: export bucket" });
    expect(within(group).getByLabelText("Folder inside the bucket (optional)")).toBeInTheDocument();
    // one link per guide step, named after the vendor, not "Open … setup" on every step
    fireEvent.click(within(dialog).getByRole("button", { name: /How to get the key/ }));
    expect(within(dialog).getAllByRole("link", { name: /^Open RevenueCat/ })).toHaveLength(1);
  });

  it("asks for the required fields before saving", async () => {
    const fake = new FakeSources();
    renderCatalog(fake);
    await openTile(/^Connect Example Ads/);
    click("Test and save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter API token, Region.");
    expect(fake.posts()).toEqual([]);
  });

  // P11.17 review (blocker, U-08): the key was saved before its test, so a failed key left a saved
  // secret in the form. Now the key is tested first and saved only when it works.
  it("tests the key before saving, saves nothing of a failed key, then assigns a part", async () => {
    const fake = new FakeSources();
    fake.tests.push({ ok: true, message: "Reached 2 ad accounts.", error: null, status: "active" });
    renderCatalog(fake);
    await openTile(/^Connect Example Ads/);
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "tok-secret" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Test and save");

    const failure = await screen.findByRole("alert");
    expect(failure).toHaveTextContent("lacks the permission ads_read");
    expect(within(failure).getByRole("link", { name: "How to fix this" })).toHaveAttribute(
      "href",
      GUIDE,
    );
    // one call tests the typed key; nothing is created or saved first
    expect(fake.posts()).toEqual([
      {
        route: "POST /api/sources/example_ads/connect",
        body: { display_name: "Example Ads", values: { token: "tok-secret", region: "eu" } },
      },
    ]); // an account-level connection belongs to no project
    expect(fake.cards[0]?.connections).toEqual([]);
    // P11.17: the failed key was never saved, so it stays in its field, ready to correct
    expect(screen.getByLabelText("API token")).toHaveValue("tok-secret");
    expect(
      screen.getByText("Nothing was saved; correct the key and test again."),
    ).toBeInTheDocument();

    // the retry is a new test of the corrected key; it never makes a second connection
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "tok-fixed" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Test and save");
    await screen.findByText(/Assign what belongs to this project/);
    expect(fake.posts().map((r) => r.route)).toEqual([
      "POST /api/sources/example_ads/connect",
      "POST /api/sources/example_ads/connect",
    ]);
    expect(fake.cards[0]?.connections.map((c) => c.connection_id)).toEqual(["conn-new"]);
    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent("Assign");
    expect(screen.getByText(/^Key works/)).toBeInTheDocument();

    // P13.20 (V-04): Continue waits until a part is assigned to the project
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Continue" })).toHaveAccessibleDescription(
      "Assign at least one account or app to continue.",
    );
    click("Find apps and campaigns");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      "Snap Notes adsAd account · act_1Add to Snap Notes",
      "Run Club adsAd account · act_2Run Club",
    ]);
    // the visible text starts the name (WCAG 2.5.3, axe label-content-name-mismatch; P13.24)
    click("Add to Snap Notes: Snap Notes ads");
    expect(await within(table).findByText("This project")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    expect(
      fake.requests.find((r) => r.route === "POST /api/projects/p-snap/bindings")?.body,
    ).toEqual({ connection_id: "conn-new", selector_type: "ad_account", selector_value: "act_1" });
    click("Continue");
    expect(await screen.findByText(/Example Ads is connected/)).toBeInTheDocument();
    click("Done");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("sends a project-only source with its owner project and skips the Assign step (P13.20)", async () => {
    const fake = new FakeSources();
    fake.cards = [revenueCard()];
    fake.tests = [{ ok: true, message: "Reached 1 project.", error: null, status: "active" }];
    renderCatalog(fake);
    await openTile(/^Connect RevenueCat/);
    // it belongs to this project, so the steps are Connect → Done
    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent("1Connect→2Done");
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_1" } });
    click("Test and save");
    // P11.17: the passed test shows inline with the source's mark, then the dialog closes by itself
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Connected · key works");
    expect(status.querySelector("[data-mark-tone]")).not.toBeNull();
    expect(screen.queryByText(/Assign what belongs to this project/)).toBeNull();
    await waitFor(
      () => {
        expect(screen.queryByRole("dialog")).toBeNull();
      },
      { timeout: CONNECTED_CLOSE_MS + 2000 },
    );
    // the catalog behind it already lists the source with its readiness
    expect(await screen.findByRole("button", { name: /^Manage RevenueCat/ })).toHaveTextContent(
      "Key verified",
    );
    expect(fake.requests.some((r) => r.route.endsWith("/discover"))).toBe(false);
    expect(fake.posts()).toEqual([
      {
        route: "POST /api/sources/revenuecat/connect",
        body: { display_name: "RevenueCat", values: { api_key: "sk_1" }, project_id: "p-snap" },
      },
    ]);
  });

  // P11.17 (pilot friction): the owner could not tell whether "Test and save" had worked and pasted the
  // key three times. The button says what runs, the form is off meanwhile and a second submit is ignored.
  it("shows Testing the key… then Saving… with the form off, and ignores a second submit", async () => {
    const fake = new FakeSources();
    fake.cards = [revenueCard()];
    fake.tests = [{ ok: true, message: "Reached 1 project.", error: null, status: "active" }];
    renderCatalog(fake);
    const dialog = await openTile(/^Connect RevenueCat/);
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_1" } });
    const releaseTest = fake.hold("POST /api/sources/revenuecat/connect");
    click("Test and save");
    const button = await within(dialog).findByRole("button", { name: "Testing the key…" });
    expect(button).toBeDisabled();
    expect(screen.getByLabelText("Secret API key")).toBeDisabled();
    expect(within(dialog).getByRole("form")).toHaveAttribute("aria-busy", "true");
    // a second click or Enter while it runs sends nothing more
    fireEvent.submit(within(dialog).getByRole("form"));
    fireEvent.submit(within(dialog).getByRole("form"));
    await waitFor(() => {
      expect(fake.requests.some((r) => r.route === "POST /api/sources/revenuecat/connect")).toBe(
        true,
      );
    });
    // the sources list refreshes before the dialog says it is done: "Saving…" until it is back
    const releaseSources = fake.hold("GET /api/sources");
    releaseTest();
    expect(await within(dialog).findByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(screen.getByLabelText("Secret API key")).toHaveValue(""); // U-08: dropped once it works
    releaseSources();
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    expect(fake.posts().map((r) => r.route)).toEqual(["POST /api/sources/revenuecat/connect"]);
    // no toast for the save: the dialog shows the result in place
    expect(screen.queryByText("Connection saved")).toBeNull();
  });

  it("keeps the typed key and turns the form back on when the API refuses it (4xx)", async () => {
    const fake = new FakeSources();
    fake.cards = [revenueCard()];
    fake.failures.set("POST /api/sources/revenuecat/connect", {
      status: 422,
      detail: "Secret API key must start with sk_",
    });
    renderCatalog(fake);
    const dialog = await openTile(/^Connect RevenueCat/);
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "pk_1" } });
    click("Test and save");
    // a 4xx refuses the request before anything is saved: the key stays, ready to correct
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Secret API key must start with sk_",
    );
    expect(screen.getByLabelText("Secret API key")).toHaveValue("pk_1");
    expect(screen.getByLabelText("Secret API key")).toBeEnabled();
    expect(within(dialog).getByRole("button", { name: "Test and save" })).toBeEnabled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  // P11.49: the pilot owner connected the same GA4 account twice; the API now answers 409 with the
  // existing connection, and the dialog offers "Replace key" on it or "Add anyway"
  it("offers Replace key on the existing connection or Add anyway when the account is connected", async () => {
    const fake = new FakeSources();
    fake.tests = [{ ok: true, message: "Reached 2 ad accounts.", error: null, status: "active" }];
    const route = "POST /api/sources/example_ads/connect";
    fake.failures.set(route, {
      status: 409,
      detail: {
        message: "Already connected as Studio ads",
        connection_id: "conn-old",
        display_name: "Studio ads",
      },
    });
    renderCatalog(fake);
    const dialog = await openTile(/^Connect Example Ads/);
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "tok-same" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Test and save");
    const notice = await within(dialog).findByRole("alert");
    expect(notice).toHaveTextContent("Already connected as Studio ads");
    expect(within(notice).getByRole("button", { name: "Replace key" })).toBeEnabled();
    expect(within(notice).getByRole("button", { name: "Add anyway" })).toBeEnabled();
    // nothing was saved, so the typed key stays for the owner's choice
    expect(screen.getByLabelText("API token")).toHaveValue("tok-same");
    await expectAccessible(dialog);

    // "Add anyway" sends the same key as a new connection that may duplicate the existing one
    fireEvent.click(within(notice).getByRole("button", { name: "Add anyway" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Already connected");
    // "Replace key" sends it over the existing connection instead
    fake.failures.delete(route);
    fireEvent.click(within(dialog).getByRole("button", { name: "Replace key" }));
    await screen.findByText(/Assign what belongs to this project/);
    expect(fake.posts()).toEqual([
      {
        route,
        body: { display_name: "Example Ads", values: { token: "tok-same", region: "eu" } },
      },
      {
        route,
        body: {
          display_name: "Example Ads",
          values: { token: "tok-same", region: "eu" },
          allow_duplicate: true,
        },
      },
      { route, body: { connection_id: "conn-old", values: { token: "tok-same", region: "eu" } } },
    ]);
  });

  // P11.17-P11.18 review r2 (blocker, U-08): the vault saved a replaced key, then the status write failed
  // and the API answered 500; the dialog kept the saved key in the form because it cleared values only
  // after a success. Any answer but a definite refusal may follow a saved key, so the key leaves the form.
  it("drops a key the server may have saved (a 5xx) and says so without the key", async () => {
    const fake = new FakeSources();
    fake.cards = [
      revenueCard([
        connection({
          connection_id: "conn-rc",
          display_name: "RevenueCat",
          level: "project",
          owner_project_id: "p-snap",
          status: "auth_error",
        }),
      ]),
    ];
    fake.failures.set("POST /api/sources/revenuecat/connect", { status: 500 });
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Replace key" }));
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_2" } });
    click("Test and save");
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Replace key" }),
    );
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent(UNCONFIRMED_SAVE);
    expect(screen.getByLabelText("Secret API key")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain("sk_2");
    expect(screen.getByLabelText("Secret API key")).toBeEnabled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // the lists refresh, so a key that was saved after all shows on its source
    await waitFor(() => {
      expect(fake.requests.filter((r) => r.route === "GET /api/sources")).toHaveLength(2);
    });
  });

  it("drops the typed key when its test and save gets no answer at all", async () => {
    const fake = new FakeSources();
    fake.failures.set("POST /api/sources/example_ads/connect", "network");
    renderCatalog(fake);
    const dialog = await openTile(/^Connect Example Ads/);
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "tok-unanswered" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Test and save");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(UNCONFIRMED_SAVE);
    expect(screen.getByLabelText("API token")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain("tok-unanswered");
    expect(within(dialog).getByRole("button", { name: "Test and save" })).toBeEnabled();
  });

  it("drops the typed client of an OAuth source when its save may have happened (a 5xx)", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), auth_type: "oauth2_user" }];
    fake.failures.set("POST /api/sources/example_ads/connections", { status: 502 });
    renderCatalog(fake);
    const dialog = await openTile(/^Connect Example Ads/);
    fireEvent.change(screen.getByLabelText("API token"), {
      target: { value: "client-unanswered" },
    });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Save and continue");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(UNCONFIRMED_SAVE);
    expect(screen.getByLabelText("API token")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain("client-unanswered");
    expect(screen.queryByRole("button", { name: /^Sign in with/ })).toBeNull();
  });

  it("replaces the key of the project's project-only connection after a confirm (P11.17)", async () => {
    const fake = new FakeSources();
    fake.cards = [
      revenueCard([
        connection({
          connection_id: "conn-rc",
          display_name: "RevenueCat",
          level: "project",
          owner_project_id: "p-snap",
          status: "auth_error",
        }),
      ]),
    ];
    fake.tests = [{ ok: true, message: "Reached 1 project.", error: null, status: "active" }];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Replace key" }));
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_2" } });
    // it keeps its name: the connection stays the same one
    fireEvent.click(screen.getByRole("button", { name: "More options" }));
    expect(screen.queryByLabelText("Connection name")).toBeNull();
    click("Test and save");
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("Replace the RevenueCat key?");
    expect(confirm).toHaveTextContent("Saving replaces it; the project keeps one RevenueCat");
    expect(fake.posts()).toEqual([]); // nothing is sent before the confirm
    fireEvent.click(within(confirm).getByRole("button", { name: "Replace key" }));
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    expect(fake.posts()).toEqual([
      {
        route: "POST /api/sources/revenuecat/connect",
        body: { values: { api_key: "sk_2" }, connection_id: "conn-rc", project_id: "p-snap" },
      },
    ]);
    await waitFor(
      () => {
        expect(screen.queryByRole("dialog")).toBeNull();
      },
      { timeout: CONNECTED_CLOSE_MS + 2000 },
    );
  });

  it("asks before saving over a project's connection from Connections, and Cancel sends nothing", async () => {
    const fake = new FakeSources();
    fake.projectId = null;
    fake.cards = [
      revenueCard([
        connection({
          connection_id: "conn-rc",
          display_name: "RevenueCat",
          level: "project",
          owner_project_id: "p-snap",
        }),
      ]),
    ];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Connect another" }));
    await screen.findByRole("option", { name: "Snap Notes" });
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-snap" } });
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_3" } });
    click("Test and save");
    const confirm = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(fake.posts()).toEqual([]);
    expect(screen.getByLabelText("Secret API key")).toHaveValue("sk_3");
  });

  // P11.17 review (major): with two RevenueCat connections in a project (left by the earlier repeated
  // saves), "Replace key" on the second one replaced the first one's key.
  it("replaces the key of the connection Manage shows, not the project's first one", async () => {
    const fake = new FakeSources();
    const owned = { level: "project" as const, owner_project_id: "p-snap" };
    fake.cards = [
      revenueCard([
        connection({ ...owned, connection_id: "conn-rc", display_name: "RevenueCat" }),
        connection({ ...owned, connection_id: "conn-rc-2", display_name: "RevenueCat 2" }),
      ]),
    ];
    fake.tests = [{ ok: true, message: "Reached 1 project.", error: null, status: "active" }];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    fireEvent.change(within(dialog).getByLabelText("Connection"), {
      target: { value: "conn-rc-2" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Replace key" }));
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_2" } });
    click("Test and save");
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("RevenueCat 2 already has a key for this project.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Replace key" }));
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    expect(fake.posts()).toEqual([
      {
        route: "POST /api/sources/revenuecat/connect",
        body: { values: { api_key: "sk_2" }, connection_id: "conn-rc-2", project_id: "p-snap" },
      },
    ]);
  });

  // P11.17 review (major, U-09): after a failed replacement the dialog kept project A's connection, so a
  // key typed for project B skipped B's confirm and was saved into A's connection.
  it("never sends a key for another project to the first project's connection", async () => {
    const fake = new FakeSources();
    fake.projectId = null;
    fake.projects = [
      { project_id: "p-snap", name: "Snap Notes", apps: [] },
      { project_id: "p-run", name: "Run Club", apps: [] },
    ];
    fake.cards = [
      revenueCard([
        connection({
          connection_id: "conn-rc",
          display_name: "RevenueCat",
          level: "project",
          owner_project_id: "p-snap",
        }),
      ]),
    ];
    fake.tests = [
      {
        ok: false,
        message: null,
        error: { kind: "PermissionMissing", reason: "The key lacks a permission.", fix_url: null },
        status: "auth_error",
      },
      { ok: true, message: "Reached 1 project.", error: null, status: "active" },
    ];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Connect another" }));
    await screen.findByRole("option", { name: "Run Club" });
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-snap" } });
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_a" } });
    click("Test and save");
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Replace key" }),
    );
    expect(await screen.findByText("The key lacks a permission.")).toBeInTheDocument();
    // project B has no connection yet: no replace confirm, and its key makes B's own connection
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-run" } });
    fireEvent.change(screen.getByLabelText("Secret API key"), { target: { value: "sk_b" } });
    click("Test and save");
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(fake.posts()).toEqual([
      {
        route: "POST /api/sources/revenuecat/connect",
        body: { values: { api_key: "sk_a" }, connection_id: "conn-rc", project_id: "p-snap" },
      },
      {
        route: "POST /api/sources/revenuecat/connect",
        body: { values: { api_key: "sk_b" }, display_name: "RevenueCat", project_id: "p-run" },
      },
    ]);
  });

  // Regression (P13 review r1): a shared OAuth source went to Assign, where discovery needs the token the
  // sign-in brings, but Sign in was only on the unreachable Done step.
  it("sends a shared OAuth source to the sign-in before anything is assigned", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard(), auth_type: "oauth2_user" }];
    renderCatalog(fake);
    await openTile(/^Connect Example Ads/);
    // the sign-in comes first; assigning follows on the connection page it returns to
    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent("1Connect→2Done");
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "client-id" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Save and continue");
    expect(await screen.findByRole("button", { name: /^Sign in with/ })).toBeInTheDocument();
    expect(screen.getByText(/Sign in to finish/)).toBeInTheDocument();
    expect(screen.queryByText(/Assign what belongs to this project/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
    expect(fake.requests.some((r) => r.route.endsWith("/discover"))).toBe(false);
  });

  it("tests and assigns a Google Ads service account key directly, or switches to OAuth client", async () => {
    const fake = new FakeSources();
    fake.cards = [
      {
        ...adsCard(),
        source: "google_ads",
        display_name: "Google Ads",
        auth_type: "oauth2_user",
        credential_fields: [
          {
            name: "customer_id",
            title: "Google Ads customer ID",
            description: null,
            required: true,
            multiline: false,
            secret: false,
            options: null,
          },
          {
            name: "service_account_json",
            title: "Service account JSON key",
            description: null,
            required: false,
            multiline: true,
            secret: true,
            options: null,
          },
          {
            name: "client_id",
            title: "OAuth client ID",
            description: null,
            required: false,
            multiline: false,
            secret: false,
            options: null,
          },
          {
            name: "client_secret",
            title: "OAuth client secret",
            description: null,
            required: false,
            multiline: false,
            secret: true,
            options: null,
          },
        ],
      },
    ];
    fake.tests = [
      { ok: true, message: "Account Ads (1234567890) is readable.", error: null, status: "active" },
    ];
    renderCatalog(fake);
    await openTile(/^Connect Google Ads/);
    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent("1Connect→2Assign→3Done");
    fireEvent.change(screen.getByLabelText("Google Ads customer ID"), {
      target: { value: "123-456-7890" },
    });
    fireEvent.change(screen.getByLabelText("Service account JSON key"), {
      target: { value: '{"type":"service_account"}' },
    });
    click("Test and save");
    expect(await screen.findByText(/Assign what belongs to this project/)).toBeInTheDocument();
    expect(fake.posts()[0]).toEqual({
      route: "POST /api/sources/google_ads/connect",
      body: {
        display_name: "Google Ads",
        values: { customer_id: "123-456-7890", service_account_json: '{"type":"service_account"}' },
      },
    });
  });

  it("opens a connected source in Manage mode, never a second Connect", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.tests = [{ ok: true, message: "Reached 2 ad accounts.", error: null, status: "active" }];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Example Ads/);
    expect(within(dialog).getByRole("heading", { name: "Manage Example Ads" })).toBeVisible();
    expect(within(dialog).queryByRole("form")).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Test and save" })).toBeNull();
    expect(within(dialog).getByText("Studio ads")).toBeInTheDocument();
    // human labels (P13.19, V-22): a status pill and the key's expiry, never "active" or "No expiry"
    const status = within(dialog).getByText("Status").nextElementSibling;
    expect(status?.querySelector("[data-key-state]")).toHaveTextContent("Key verified");
    expect(within(dialog).getByText("Key").nextElementSibling).toHaveTextContent("Never expires");
    expect(dialog).not.toHaveTextContent(/\bactive\b/);
    expect(within(dialog).getByRole("link", { name: "Open connection" })).toHaveAttribute(
      "href",
      "/connections/conn-new",
    );
    click("Test connection");
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Connection works. Reached 2 ad accounts.",
    );
    // a shared source can add another account on purpose; that is the only way to a new Connect
    click("Connect another");
    expect(screen.getByRole("form", { name: "Connect Example Ads" })).toBeInTheDocument();
  });

  // P11.57: Manage shows the connection's "Sync every" and saves it within 1 to 24 hours
  it("sets Sync every from Manage and refuses a value outside 1 to 24 hours", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.syncEvery = "3h";
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Example Ads/);
    const form = await within(dialog).findByRole("form", { name: "Sync every" });
    const field = within(form).getByLabelText("Sync every (hours)");
    expect(field).toHaveValue(3);
    fireEvent.change(field, { target: { value: "48" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save interval" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(SYNC_EVERY_RANGE_ERROR);
    expect(fake.posts()).toEqual([]);
    fireEvent.change(field, { target: { value: "12" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save interval" }));
    await waitFor(() => {
      expect(fake.syncEvery).toBe("12h");
    });
    expect(fake.posts()).toEqual([
      { route: "PATCH /api/connections/conn-new", body: { sync_every: "12h" } },
    ]);
    expect(within(form).queryByRole("alert")).toBeNull();
    await expectAccessible(dialog);
  });

  it("names Google Ads accounts with a muted ID line and closes Manage with Done (P13.26, R-10)", async () => {
    const fake = new FakeSources();
    fake.cards = [{ ...adsCard([connection()]), source: "google_ads", display_name: "Google Ads" }];
    fake.parts = [
      {
        selector_type: "ad_account",
        selector_value: "1234567890",
        label: "Snap Notes Ads (1234567890, USD)",
        name: "Snap Notes Ads",
        detail: "USD",
        project_id: null,
        project_name: null,
      },
    ];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Google Ads/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Find apps and campaigns" }));
    const table = await within(dialog).findByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Name", "Project"]); // no "Part" or ID column
    const [row] = within(table).getAllByRole("row").slice(1);
    expect(row?.querySelector("[data-part-detail]")).toHaveTextContent("123-456-7890 · USD");
    expect(row).toHaveTextContent(/^Snap Notes Ads123-456-7890 · USDAdd to Snap Notes$/);
    expect(dialog).not.toHaveTextContent(/\bPart\b|Assign to this project/);
    // one primary in the footer: Done closes the dialog; Open connection stays secondary
    const done = within(dialog).getByRole("button", { name: "Done" });
    expect(done.className).toMatch(/bg-primary/);
    fireEvent.click(done);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks for the sign-in and keeps Test off with its reason before an OAuth sign-in (P13.31)", async () => {
    const fake = new FakeSources();
    fake.cards = [
      {
        ...adsCard([connection({ needs_sign_in: true, status: "untested" })]),
        source: "google_ads",
        display_name: "Google Ads",
      },
    ];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Google Ads/);
    expect(within(dialog).getByText("Sign-in").nextElementSibling).toHaveTextContent("Needed");
    expect(within(dialog).queryByText("Key")).toBeNull();
    expect(dialog).not.toHaveTextContent("Never expires");
    const test = within(dialog).getByRole("button", { name: "Test connection" });
    expect(test).toBeDisabled();
    expect(test).toHaveAccessibleDescription(
      "Sign in with Google first: Test checks the signed-in account.",
    );
    expect(fake.requests.some((r) => r.route.endsWith("/test"))).toBe(false);
    await expectAccessible();
  });

  it("assigns a part by its ID from a shared source's Manage view (P13.20)", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Example Ads/);
    expect(within(dialog).queryByLabelText("ID")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Advanced: assign by ID" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign to this project" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Enter the ID the source uses.",
    );
    fireEvent.change(within(dialog).getByLabelText("ID"), { target: { value: " act_7 " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign to this project" }));
    expect(
      await within(dialog).findByText("Ad account act_7 is assigned to this project."),
    ).toBeInTheDocument();
    expect(
      fake.requests.find((r) => r.route === "POST /api/projects/p-snap/bindings")?.body,
    ).toEqual({ connection_id: "conn-new", selector_type: "ad_account", selector_value: "act_7" });
  });

  it("offers no second key for a project-only source of the project", async () => {
    const fake = new FakeSources();
    fake.cards = [revenueCard([connection({ level: "project", owner_project_id: "p-snap" })])];
    renderCatalog(fake);
    const dialog = await openTile(/^Manage RevenueCat/);
    expect(within(dialog).queryByRole("button", { name: "Connect another" })).toBeNull();
    // everything its key reads is the project's: no assign by ID either
    expect(within(dialog).queryByRole("button", { name: "Advanced: assign by ID" })).toBeNull();
  });

  it("closes with Esc and with ×, without a second Back to sources exit (V-22)", async () => {
    renderCatalog(new FakeSources());
    const dialog = await openTile(/^Connect Example Ads/);
    expect(within(dialog).queryByRole("button", { name: "Back to sources" })).toBeNull();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    const again = await openTile(/^Connect Example Ads/);
    fireEvent.click(within(again).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

// P11.28: long discovery lists (Google Play, Google Ads, GA4) get a search box and pages in the dialog.
describe("searching and paging found apps and campaigns (P11.28)", () => {
  function manyParts(count: number) {
    return Array.from({ length: count }, (_, i) => {
      const n = String(i + 1).padStart(2, "0");
      return {
        selector_type: "ad_account",
        selector_value: `act_${n}`,
        label: i === 13 ? "Run Club Promo" : `Campaign ${n}`,
        name: i === 13 ? "Run Club Promo" : `Campaign ${n}`,
        detail: i === 13 ? "EUR" : "USD",
        project_id: null,
        project_name: null,
      };
    });
  }

  async function openFound(fake: FakeSources) {
    renderCatalog(fake);
    const dialog = await openTile(/^Manage Example Ads/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Find apps and campaigns" }));
    await within(dialog).findByRole("table");
    return dialog;
  }

  function names(dialog: HTMLElement): string[] {
    return within(within(dialog).getByRole("table"))
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.querySelector("td span")?.textContent ?? "");
  }

  function search(dialog: HTMLElement, value: string) {
    fireEvent.change(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL }), {
      target: { value },
    });
  }

  it("always shows the search, even for a short list", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    const dialog = await openFound(fake);
    expect(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL })).toBeInTheDocument();
    expect(within(dialog).getByRole("navigation")).toHaveTextContent("Showing 1–2 of 2");
    expect(within(dialog).queryByRole("button", { name: "Next" })).toBeNull();
  });

  it("filters by name and ID case-insensitively and says when nothing matches", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.parts = manyParts(23);
    const dialog = await openFound(fake);
    search(dialog, "run CLUB");
    expect(names(dialog)).toEqual(["Run Club Promo"]);
    search(dialog, "ACT_07");
    expect(names(dialog)).toEqual(["Campaign 07"]);
    search(dialog, "eur");
    expect(names(dialog)).toEqual(["Run Club Promo"]);
    search(dialog, "nothing like this");
    expect(within(dialog).queryByRole("table")).toBeNull();
    expect(within(dialog).getByText("No matches for “nothing like this”.")).toBeInTheDocument();
  });

  it("pages ten rows at a time and goes back to page 1 on a new search or a new discovery", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.parts = manyParts(23);
    const dialog = await openFound(fake);
    const pager = within(dialog).getByRole("navigation");
    expect(pager).toHaveTextContent("Showing 1–10 of 23");
    expect(names(dialog)[0]).toBe("Campaign 01");
    expect(within(pager).getByRole("button", { name: "Previous" })).toBeDisabled();
    fireEvent.click(within(pager).getByRole("button", { name: "Next" }));
    fireEvent.click(within(pager).getByRole("button", { name: "Next" }));
    expect(pager).toHaveTextContent("Showing 21–23 of 23");
    expect(names(dialog)).toEqual(["Campaign 21", "Campaign 22", "Campaign 23"]);
    expect(within(pager).getByRole("button", { name: "Next" })).toBeDisabled();

    // a new query starts on page 1
    search(dialog, "campaign");
    expect(within(dialog).getByRole("navigation")).toHaveTextContent("Showing 1–10 of 22");
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    expect(within(dialog).getByRole("navigation")).toHaveTextContent("Showing 11–20 of 22");

    // rerunning discovery starts on page 1 again, the search stays
    fireEvent.click(within(dialog).getByRole("button", { name: "Find apps and campaigns" }));
    await waitFor(() => {
      expect(within(dialog).getByRole("navigation")).toHaveTextContent("Showing 1–10 of 22");
    });
    expect(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL })).toHaveValue("campaign");
  });

  it("keeps the search and the page when a part is assigned", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.parts = manyParts(23);
    const dialog = await openFound(fake);
    search(dialog, "campaign");
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Add to Snap Notes: Campaign 12" }));
    const table = within(dialog).getByRole("table");
    expect(await within(table).findByText("This project")).toBeInTheDocument();
    expect(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL })).toHaveValue("campaign");
    expect(within(dialog).getByRole("navigation")).toHaveTextContent("Showing 11–20 of 22");
    expect(names(dialog)[0]).toBe("Campaign 11");
  });

  it("has no critical or serious axe findings with the search and pages", async () => {
    const fake = new FakeSources();
    fake.cards = [adsCard([connection()])];
    fake.parts = manyParts(23);
    await openFound(fake);
    await expectAccessible();
  });
});

// E-05 / U-26 regression: a manifest title that already said "(optional)" rendered twice.
describe("optional field labels", () => {
  it("marks an optional field once and a required one never", () => {
    expect(credentialLabel({ title: "Folder inside the bucket", required: false })).toBe(
      "Folder inside the bucket (optional)",
    );
    expect(credentialLabel({ title: "Secret API key (optional)", required: false })).toBe(
      "Secret API key (optional)",
    );
    expect(credentialLabel({ title: "API token", required: true })).toBe("API token");
  });

  it("never renders (optional) twice in a provider dialog", async () => {
    const fake = new FakeSources();
    const card = revenueCard();
    card.credential_fields = card.credential_fields.map((f) =>
      f.required ? f : { ...f, title: `${f.title} (optional)` },
    );
    fake.cards = [card];
    renderCatalog(fake);
    const dialog = await openTile(/^Connect RevenueCat/);
    fireEvent.click(within(dialog).getByRole("button", { name: "More options" }));
    expect(within(dialog).getByLabelText("Folder inside the bucket (optional)")).toBeVisible();
    expect(dialog.textContent).not.toMatch(/\(optional\)\s*\(optional\)/);
  });
});

describe("provider dialog accessibility", () => {
  it("has no critical or serious axe findings", async () => {
    renderCatalog(new FakeSources());
    await openTile(/^Connect Example Ads/);
    fireEvent.click(screen.getByRole("button", { name: "More options" }));
    await expectAccessible();
  });
});
