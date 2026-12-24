// SPDX-License-Identifier: AGPL-3.0-only

import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type Page, test } from "@playwright/test";

import { blockingFindings } from "./axe";
import { primaryMarksOutsideActions } from "./primary-fill";
import { demoAccountName } from "./readme-fixture";

// P24.07: the single-use pages an agent sends the human to (credential entry, the per-action review, the
// confirm page and the admin setup page) on a phone, at 390 x 844 and 320 x 640, in both themes. Every
// state of every page has no sideways scroll (scrollWidth <= clientWidth), shows the drawn lockup named
// "M.I.A" and the way back to the panel, and passes axe. The panel API is answered by page.route, so the
// spec runs on the static build. Each state is captured into the git-ignored panel/captures/p2407 folder
// (or MIA_CAPTURE_DIR) for G-VISUAL. P24.11 (X-31): the agent-first `/setup` step at the same widths.

const PANEL = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env["MIA_CAPTURE_DIR"] || join(PANEL, "captures", "p2407");
// P24.11: the G-VISUAL "after" captures of `/setup` (the "before" set is the pre-P24.11 build of the same
// fixture, kept beside it in captures/p2411/before).
const SETUP_OUT = process.env["MIA_SETUP_CAPTURE_DIR"] || join(PANEL, "captures", "p2411", "after");

const LINK = "link-0123456789abcdef0123";
const LATER = "2999-12-21T09:15:00Z";
const NAME = "Реклама 東京 Network";

type Answer = { status?: number; json: unknown };
type Routes = Record<string, Answer | Answer[]>;

const SIGNED_IN = {
  setup_required: false,
  authenticated: true,
  totp_enabled: true,
  csrf_token: "t",
};
const SIGNED_OUT = { ...SIGNED_IN, authenticated: false };
const SETUP_OPEN = {
  setup_required: true,
  authenticated: false,
  totp_enabled: false,
  csrf_token: "t",
};
const GONE: Answer = { status: 404, json: { detail: "this link is unknown, used or expired" } };

const CONNECT_FORM = {
  connection_id: "conn-ads",
  display_name: `${NAME} main account for the Tokyo launch`,
  source: "revenuecat",
  source_name: NAME,
  project_id: "prj-a",
  project_name: "Проект 東京",
  requester: "Claude Code on the build machine",
  credential_set: false,
  expires_at: LATER,
  fields: [
    {
      name: "secret_key",
      title: "Secret API key (v2)",
      description: "Starts with sk_. Project settings, API keys, Secret keys.",
      required: true,
      multiline: false,
      secret: true,
      options: null,
    },
  ],
};

const CONFIRM_FORM = {
  operation: "lake_compact_drop",
  title: "Drop invisible lake versions for good",
  summary: "Drop the old versions of every table in the lake, keeping only the newest generation.",
  payload: { drop_invisible_versions: true, tables: ["core.fact_ad_spend_daily", "core.dim_app"] },
  untrusted: ["summary", "payload"],
  digest: "a".repeat(64),
  expires_at: LATER,
  requester: "ops agent",
};

/** P24.54: the sentence a demo connection's change carries on the review page. */
const DEMO_SANDBOX = "Demo sandbox: nothing is sent to Meta Ads.";

// P24.54: the change is on the demo Meta connection (`mia demo`'s conn-meta_ads, named as identity.py names it)
const ACTION = {
  action_id: "act_budget",
  seq: 1,
  source: "meta_ads",
  connection_id: "conn-meta_ads",
  connection_name: demoAccountName("meta_ads"),
  demo_sandbox: true,
  entity: "adset/120208841234567890",
  entity_kind: "adset",
  campaign_id: "120208841234500000",
  action_type: "set_daily_budget",
  params: { amount: "45.00", currency: "USD" },
  status: "pending_approval",
  updated_at: "2026-12-21T09:00:00Z",
  // P24.25: the shapes the Meta budget plan writes (connectors/meta_ads/writes.py): a plain decimal diff,
  // the currency among the touched fields read before the change
  diff: [{ field: "daily_budget", before: "30.00", after: "45.00" }],
  before: { daily_budget: "30.00", daily_budget_minor: "3000", currency: "USD" },
  inverse: { action_type: "set_daily_budget", params: { amount: "30.00", currency: "USD" } },
  warnings: ["The ad set re-enters the learning phase after a budget change above 20 percent."],
  live_read_at: "2026-12-21T09:00:00Z",
  guardrails: [
    { rule: "budget_increase_per_action", value: "50.0%", limit: "100%", result: "pass" },
  ],
  reauthentication_required: true,
  approve_all_eligible: false,
  undo_available: false,
  platform_notes: [],
  manual_link: null,
};

/** The fixture campaign's synced name: the review page names the change by it (P24.26, P24.52). */
const CAMPAIGN_NAME = "Willow Fern android sea";

/** `GET /api/actions/settings` as the review page reads it: the synced campaigns of the change's account. */
const WRITE_SETTINGS = {
  master_switch: true,
  reauthentication:
    "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.",
  platforms: [
    {
      platform: "meta_ads",
      accounts: [
        {
          connection_id: "conn-meta_ads",
          campaigns: [{ campaign_id: "120208841234500000", name: CAMPAIGN_NAME }],
        },
      ],
    },
  ],
};

const REVIEW_FORM = {
  project_id: "prj-a",
  project_name: "Проект 東京",
  proposal_id: "prop_1",
  action: ACTION,
  rationale:
    "The ad set spends its whole budget by 14:00 UTC each day with stable cost per install.",
  evidence: [
    {
      sql: "select day, spend from core.fact_ad_spend_daily",
      tables: ["core.fact_ad_spend_daily"],
    },
  ],
  events: [],
  notice: "Undo is a new proposal.",
  reauthentication_required: true,
  untrusted: ["rationale", "evidence", "requester", "proposed_by"],
  expires_at: LATER,
  requester: "Claude Code",
  proposed_by: "Claude Code",
  created_at: "2026-12-21T08:55:00Z",
  read_tables: ["core.fact_ad_spend_daily", "core.dim_campaign"],
  read_table_pulls: [
    {
      table: "core.fact_ad_spend_daily",
      title: null,
      last_pull: "2026-12-21T03:00:00Z",
      state: "pulled",
    },
    { table: "core.dim_campaign", title: null, last_pull: "2026-12-21T03:00:00Z", state: "pulled" },
  ],
};

const reviewOutcome = (
  outcome: string,
  status: string,
  detail: string | null,
  readBack: unknown = null,
): Answer => ({
  json: {
    action_id: "act_budget",
    outcome,
    status,
    detail,
    read_back: readBack,
    outcome_kind: null,
  },
});

interface Scenario {
  name: string;
  path: string;
  auth: unknown;
  routes: Routes;
  /** Brings the page to the state; the page is loaded first. */
  act?: (page: Page) => Promise<void>;
  /** The visible heading that proves the state is reached. */
  heading: RegExp;
  /** A modal sheet covers the exit link: check the lockup and overflow, not the exit. */
  modal?: boolean;
  /** A further check of the reached state. */
  check?: (page: Page) => Promise<void>;
}

// P24.65: the token reveal page, the fifth single-use page, in the same frame
const REVEAL_TOKEN = "mia_" + "t".repeat(43);
const REVEAL_FORM = {
  name: `${NAME} laptop agent`,
  scopes: ["read", "configure"],
  projects: null,
  project_choices: [
    { project_id: "prj-a", name: "Проект 東京" },
    { project_id: "prj-b", name: "Bravo" },
  ],
  tables: null,
  user_level_tables: true,
  setup_token: false,
  untrusted: ["name"],
  expires_at: LATER,
  expires_in_days: 90,
};
const REVEAL_ISSUED = {
  info: {
    token_id: "tok_1",
    name: REVEAL_FORM.name,
    scopes: ["read", "configure"],
    projects: null,
    tables: null,
    user_level_tables: true,
    created_at: "2026-12-21T09:00:00Z",
    revoked_at: null,
    active: true,
  },
  token: REVEAL_TOKEN,
  endpoint: "https://mia.example/mcp",
  public_url: "https://mia.example",
  snippets: {
    claude_code: `claude mcp add --transport http mia https://mia.example/mcp --header "Authorization: Bearer ${REVEAL_TOKEN}"`,
  },
};

const connect = `/connect/${LINK}`;
const reveal = `/reveal/${LINK}`;
const confirm = `/confirm/${LINK}`;
const review = `/review/${LINK}`;
const adminSetup = `/admin-setup/${LINK}`;

async function typeKey(page: Page, value: string, button: string): Promise<void> {
  await page.getByLabel(/Secret API key/).fill(value);
  await page.getByRole("button", { name: button }).click();
}

async function reauth(page: Page, button: string | RegExp): Promise<void> {
  // P24.51: with two-factor sign-in on, the password and the authenticator code
  await page.getByLabel("Password", { exact: true }).fill("the panel password");
  await page.getByLabel("Authenticator code", { exact: true }).fill("123456");
  await page.getByRole("button", { name: button }).click();
}

const SCENARIOS: Scenario[] = [
  {
    name: "connect-sign-in",
    path: connect,
    auth: SIGNED_OUT,
    routes: {},
    heading: /Sign in to enter the key/,
  },
  {
    name: "connect-not-set-up",
    path: connect,
    auth: SETUP_OPEN,
    routes: {},
    heading: /MIA is not set up yet/,
  },
  {
    name: "connect-form",
    path: connect,
    auth: SIGNED_IN,
    routes: { [`GET /api/connect/${LINK}`]: { json: CONNECT_FORM } },
    heading: /Enter the .* key/,
  },
  {
    name: "connect-wrong-key",
    path: connect,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/connect/${LINK}`]: { json: CONNECT_FORM },
      [`POST /api/connect/${LINK}`]: {
        status: 422,
        json: { detail: "secret_key: expected a key that starts with sk_" },
      },
    },
    act: (page) => typeKey(page, "not a key", "Save and test"),
    heading: /Enter the .* key/,
  },
  {
    name: "connect-test-failed-retry",
    path: connect,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/connect/${LINK}`]: { json: CONNECT_FORM },
      [`POST /api/connect/${LINK}`]: {
        json: {
          outcome: "saved_test_failed",
          status: "auth_error",
          reason: "auth: the source refused the key (401 Unauthorized)",
          fix_url: "https://www.revenuecat.com/docs/projects/authentication",
        },
      },
    },
    act: (page) => typeKey(page, "sk_wrong", "Save and test"),
    heading: /Saved, but the test failed/,
  },
  {
    name: "connect-done",
    path: connect,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/connect/${LINK}`]: { json: CONNECT_FORM },
      [`POST /api/connect/${LINK}`]: {
        json: { outcome: "saved_and_tested", status: "active", reason: null, fix_url: null },
      },
    },
    act: (page) => typeKey(page, "sk_good", "Save and test"),
    heading: /Saved and tested/,
  },
  {
    name: "connect-already-used",
    path: connect,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/connect/${LINK}`]: [{ json: CONNECT_FORM }, GONE],
      [`POST /api/connect/${LINK}`]: {
        json: { outcome: "saved_and_tested", status: "active", reason: null, fix_url: null },
      },
    },
    act: async (page) => {
      await typeKey(page, "sk_good", "Save and test");
      await expect(page.getByRole("heading", { name: "Saved and tested" })).toBeVisible();
      await page.reload();
    },
    heading: /already used/,
  },
  {
    name: "connect-expired",
    path: connect,
    auth: SIGNED_IN,
    routes: { [`GET /api/connect/${LINK}`]: GONE },
    heading: /expired/,
  },
  {
    name: "confirm-form",
    path: confirm,
    auth: SIGNED_IN,
    routes: { [`GET /api/confirm/${LINK}`]: { json: CONFIRM_FORM } },
    heading: /Confirm: /,
  },
  {
    name: "confirm-wrong-code",
    path: confirm,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/confirm/${LINK}`]: { json: CONFIRM_FORM },
      [`POST /api/confirm/${LINK}`]: {
        status: 403,
        json: { detail: "the password or code is wrong" },
      },
    },
    act: (page) => reauth(page, "Yes, run it"),
    heading: /Confirm: /,
  },
  {
    name: "confirm-failed",
    path: confirm,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/confirm/${LINK}`]: { json: CONFIRM_FORM },
      [`POST /api/confirm/${LINK}`]: {
        json: {
          outcome: "failed",
          reason: "OSError: no space left on device while writing the lake",
        },
      },
    },
    act: (page) => reauth(page, "Yes, run it"),
    heading: /The job failed/,
  },
  {
    name: "confirm-done",
    path: confirm,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/confirm/${LINK}`]: { json: CONFIRM_FORM },
      [`POST /api/confirm/${LINK}`]: { json: { outcome: "done", reason: null } },
    },
    act: (page) => reauth(page, "Yes, run it"),
    heading: /^Done$/,
  },
  {
    name: "confirm-expired",
    path: confirm,
    auth: SIGNED_IN,
    routes: { [`GET /api/confirm/${LINK}`]: GONE },
    heading: /expired/,
  },
  {
    name: "review-sign-in",
    path: review,
    auth: SIGNED_OUT,
    routes: {},
    heading: /Sign in to review the change/,
  },
  {
    name: "review-form",
    path: review,
    auth: SIGNED_IN,
    routes: { [`GET /api/review/${LINK}`]: { json: REVIEW_FORM } },
    heading: /Review a suggested change/,
    // P24.52: the change is named by its synced campaign
    check: async (page) => {
      await expect(page.getByLabel("Account and campaign")).toContainText(CAMPAIGN_NAME);
      await expect(page.getByLabel("Account and campaign")).toContainText(DEMO_SANDBOX);
    },
  },
  {
    name: "review-wrong-code",
    path: review,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/review/${LINK}`]: { json: REVIEW_FORM },
      [`POST /api/review/${LINK}`]: {
        status: 403,
        json: { detail: "the password or code is wrong" },
      },
    },
    act: (page) => reauth(page, /^Approve/),
    heading: /Review a suggested change/,
  },
  {
    name: "review-reject-dialog",
    path: review,
    auth: SIGNED_IN,
    routes: { [`GET /api/review/${LINK}`]: { json: REVIEW_FORM } },
    act: async (page) => {
      await page.getByRole("button", { name: "Reject", exact: true }).click();
    },
    heading: /Reject this change/,
    modal: true,
    // P24.65 (XF-06): below 640 px the reject sheet covers the full width
    check: async (page) => {
      const box = await page.getByRole("dialog", { name: "Reject this change" }).boundingBox();
      expect(box?.width).toBe(page.viewportSize()?.width);
    },
  },
  {
    name: "review-applied",
    path: review,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/review/${LINK}`]: { json: REVIEW_FORM },
      [`POST /api/review/${LINK}`]: reviewOutcome("approved_and_applied", "applied", null),
    },
    act: (page) => reauth(page, /^Approve/),
    heading: /Approved and applied/,
    check: async (page) => {
      await expect(
        page.getByText("MIA read it back from the demo sandbox and it matches."),
      ).toBeVisible();
      await expect(page.getByLabel("The decided change")).toContainText(DEMO_SANDBOX);
    },
  },
  {
    name: "review-apply-failed",
    path: review,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/review/${LINK}`]: { json: REVIEW_FORM },
      [`POST /api/review/${LINK}`]: reviewOutcome(
        "failed",
        "failed",
        "the platform refused it: the budget is below the minimum for this currency",
      ),
    },
    act: (page) => reauth(page, /^Approve/),
    heading: /Apply failed/,
  },
  {
    name: "review-read-back-mismatch",
    path: review,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/review/${LINK}`]: { json: REVIEW_FORM },
      [`POST /api/review/${LINK}`]: reviewOutcome(
        "failed",
        "failed",
        "read-back at 2026-12-21T09:01:00Z: not applied (daily_budget)",
        {
          read_at: "2026-12-21T09:01:00Z",
          check: "read_back",
          fields: [
            {
              field: "daily_budget",
              expected: "45.00",
              live: "42.00",
              held: false,
              outcome: "not_applied",
            },
          ],
        },
      ),
    },
    act: (page) => reauth(page, /^Approve/),
    heading: /Apply failed/,
  },
  {
    name: "review-rejected",
    path: review,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/review/${LINK}`]: { json: REVIEW_FORM },
      [`POST /api/review/${LINK}`]: reviewOutcome("rejected", "rejected", null),
    },
    act: async (page) => {
      await page.getByRole("button", { name: "Reject", exact: true }).click();
      await page.getByRole("radio", { name: "Not now" }).check();
      await page.getByRole("button", { name: "Reject this change" }).click();
    },
    heading: /^Rejected$/,
  },
  {
    name: "review-expired",
    path: review,
    auth: SIGNED_IN,
    routes: { [`GET /api/review/${LINK}`]: GONE },
    heading: /expired/,
  },
  {
    name: "reveal-sign-in",
    path: reveal,
    auth: SIGNED_OUT,
    routes: {},
    heading: /Sign in to create the token/,
  },
  {
    name: "reveal-form",
    path: reveal,
    auth: SIGNED_IN,
    routes: { [`GET /api/reveal/${LINK}`]: { json: REVEAL_FORM } },
    heading: /Create agent token/,
  },
  {
    name: "reveal-shown-once",
    path: reveal,
    auth: SIGNED_IN,
    routes: {
      [`GET /api/reveal/${LINK}`]: { json: REVEAL_FORM },
      [`POST /api/reveal/${LINK}`]: { json: REVEAL_ISSUED },
    },
    act: async (page) => {
      await page.getByRole("button", { name: "Create and show the token" }).click();
    },
    heading: /Copy this token now/,
  },
  {
    name: "reveal-expired",
    path: reveal,
    auth: SIGNED_IN,
    routes: { [`GET /api/reveal/${LINK}`]: GONE },
    heading: /expired/,
  },
  {
    name: "admin-setup-password",
    path: adminSetup,
    auth: SETUP_OPEN,
    routes: {
      [`GET /api/admin-setup/${LINK}`]: { json: { password_set: false, expires_at: LATER } },
    },
    heading: /Set up MIA's admin account/,
  },
  {
    name: "admin-setup-expired",
    path: adminSetup,
    auth: SETUP_OPEN,
    routes: { [`GET /api/admin-setup/${LINK}`]: GONE },
    heading: /expired/,
  },
];

/** Answers the panel API from the scenario; a list answers in order and then repeats its last entry. */
async function fakeApi(page: Page, scenario: Scenario): Promise<void> {
  const queues = new Map<string, Answer[]>(
    Object.entries(scenario.routes).map(([key, value]) => [
      key,
      Array.isArray(value) ? [...value] : [value],
    ]),
  );
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let answer: Answer;
    if (path === "/api/auth/status") {
      answer = { json: scenario.auth };
    } else if (path === "/api/actions/settings" && !queues.has(`GET ${path}`)) {
      answer = { json: WRITE_SETTINGS };
    } else {
      const queue = queues.get(`${request.method()} ${path}`);
      answer =
        queue === undefined
          ? { status: 404, json: { detail: `not in the e2e fixture: ${path}` } }
          : queue.length > 1
            ? (queue.shift() as Answer)
            : queue[0];
    }
    await route.fulfill({
      status: answer.status ?? 200,
      contentType: "application/json",
      body: JSON.stringify(answer.json),
    });
  });
}

/** P24.63: every copy box shows its whole text; none scrolls sideways or clips (scrollWidth <= clientWidth). */
async function clippedSnippets(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const doc = (
      globalThis as unknown as {
        document: {
          querySelectorAll: (s: string) => Iterable<{
            scrollWidth: number;
            clientWidth: number;
            getAttribute: (n: string) => string | null;
          }>;
        };
      }
    ).document;
    return [...doc.querySelectorAll("pre[data-copy-snippet]")]
      .filter((box) => box.scrollWidth > box.clientWidth)
      .map((box) => box.getAttribute("aria-label") ?? "");
  });
}

const VIEWPORTS = [
  { width: 390, height: 844 },
  { width: 320, height: 640 },
] as const;

for (const viewport of VIEWPORTS) {
  for (const theme of ["light", "dark"] as const) {
    test.describe(`human pages at ${String(viewport.width)} px (${theme})`, () => {
      test.use({ viewport });

      for (const scenario of SCENARIOS) {
        test(scenario.name, async ({ page }) => {
          await page.addInitScript((value) => {
            (
              globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
            ).localStorage.setItem("mia.theme", value);
          }, theme);
          await fakeApi(page, scenario);
          await page.goto(scenario.path);
          if (scenario.act !== undefined) {
            await page.locator("[data-human-page]").first().waitFor();
            await scenario.act(page);
          }
          await expect(page.getByRole("heading", { name: scenario.heading }).first()).toBeVisible();
          if (scenario.check !== undefined) await scenario.check(page);

          const widths = await page.evaluate(() => {
            const doc = (
              globalThis as unknown as {
                document: { scrollingElement: { scrollWidth: number; clientWidth: number } };
              }
            ).document;
            return {
              scroll: doc.scrollingElement.scrollWidth,
              client: doc.scrollingElement.clientWidth,
            };
          });
          expect(widths.scroll, `no sideways scroll on ${scenario.name}`).toBeLessThanOrEqual(
            widths.client,
          );
          expect(await clippedSnippets(page), `clipped copy boxes on ${scenario.name}`).toEqual([]);
          if (scenario.modal !== true) {
            await expect(page.getByRole("img", { name: "M.I.A" })).toBeVisible();
            await expect(page.getByRole("link", { name: "Back to the panel" })).toBeVisible();
            // P24.65 (XF-09): one nameplate, no second square mark from the outer frame
            await expect(page.locator('img[src*="/brand/"]')).toHaveCount(1);
          }
          expect(await blockingFindings(page), `axe on ${scenario.name}`).toEqual([]);

          const folder = join(OUT, `${String(viewport.width)}x${String(viewport.height)}`);
          mkdirSync(folder, { recursive: true });
          await page.screenshot({
            path: join(folder, `${scenario.name}-${theme}.png`),
            fullPage: true,
          });
        });
      }
    });
  }
}

// P24.11 (X-31): the admin setup page set the password and closed the key backup, so `/setup` opens on the
// agent-first step: connect lines, the ask, the agent's progress list, the demo and a collapsed by-hand part.
const AGENT_FIRST: Scenario = {
  name: "setup-agent-first",
  path: "/setup",
  auth: { ...SIGNED_IN, totp_enabled: false },
  routes: {
    "GET /api/system": { json: { name: "MIA", version: "0.0.0-e2e" } },
    "GET /api/setup": {
      json: {
        completed: false,
        completed_at: null,
        starter_questions: [],
        mode: null,
        project_id: null,
        demo: { status: "idle", error: null, window_start: null, window_end: null },
        master_key: {
          key_id: "mk_e2e",
          generated: true,
          served_at: "2026-12-22T12:00:00Z",
          downloadable: false,
          downloaded_at: "2026-12-22T12:01:00Z",
        },
      },
    },
    "GET /api/mcp": {
      json: {
        endpoint: "http://127.0.0.1:8790/mcp",
        public_url: null,
        tokens: [],
        projects: [],
        presets: [
          {
            id: "setup",
            label: "Set up MIA with my agent",
            scopes: ["read", "sync", "memory", "configure", "secrets"],
          },
        ],
        default_preset: "setup",
      },
    },
  },
  heading: /Let your agent set up MIA/,
};

/** Each `/setup` state is written to captures/p2411/after/<width>x<height>/ for G-VISUAL. */
function setupCapture(viewport: { width: number; height: number }, name: string): string {
  const folder = join(SETUP_OUT, `${String(viewport.width)}x${String(viewport.height)}`);
  mkdirSync(folder, { recursive: true });
  return join(folder, `${name}.png`);
}

for (const viewport of VIEWPORTS) {
  for (const theme of ["light", "dark"] as const) {
    test(`/setup keeps only the human steps at ${String(viewport.width)} px (${theme})`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      await page.addInitScript((value) => {
        (
          globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
        ).localStorage.setItem("mia.theme", value);
      }, theme);
      await fakeApi(page, AGENT_FIRST);
      await page.goto(AGENT_FIRST.path);
      await expect(
        page.getByRole("heading", { level: 1, name: AGENT_FIRST.heading }),
      ).toBeVisible();
      const progress = page.getByRole("navigation", { name: "Setup progress" });
      await expect(progress.getByText("Admin password")).toHaveCount(0);
      await expect(progress.getByText("Encryption key")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Copy Claude Code command" })).toBeVisible();
      await expect(page.getByRole("list", { name: "What your agent does" })).toBeVisible();
      // P24.64 (XF-05): the stepper is one row on a phone, so the heading and the first command are in the
      // first screen
      const heading = await page
        .getByRole("heading", { level: 1, name: AGENT_FIRST.heading })
        .boundingBox();
      expect(heading?.y ?? Infinity, "step heading top in the first screen").toBeLessThan(320);
      const firstCopy = await page
        .getByRole("button", { name: "Copy Claude Code command" })
        .boundingBox();
      expect(
        (firstCopy?.y ?? Infinity) + (firstCopy?.height ?? 0),
        "first command's copy button above the fold",
      ).toBeLessThanOrEqual(viewport.height);
      const noSideways = async () =>
        page.evaluate(() => {
          const root = (
            globalThis as unknown as {
              document: { scrollingElement: { scrollWidth: number; clientWidth: number } };
            }
          ).document.scrollingElement;
          return root.scrollWidth - root.clientWidth;
        });
      expect(await noSideways(), "horizontal overflow in CSS pixels").toBeLessThanOrEqual(0);
      expect(await clippedSnippets(page), "clipped copy boxes on /setup").toEqual([]);
      // the way out: "Finish later" leaves the wizard for the panel
      await expect(page.getByRole("button", { name: "Finish later" })).toBeVisible();
      const collapsed = setupCapture(viewport, `setup-agent-first-${theme}`);
      await page.screenshot({ path: collapsed, fullPage: true });
      await page.getByText("Set up by hand", { exact: true }).click();
      await expect(page.getByRole("button", { name: "Set up my apps" })).toBeVisible();
      expect(
        await noSideways(),
        "horizontal overflow with Set up by hand open",
      ).toBeLessThanOrEqual(0);
      expect(await clippedSnippets(page), "clipped copy boxes with Set up by hand open").toEqual(
        [],
      );
      expect(await blockingFindings(page), "axe on /setup").toEqual([]);
      const byHand = setupCapture(viewport, `setup-by-hand-open-${theme}`);
      await page.screenshot({ path: byHand, fullPage: true });
      for (const shot of [collapsed, byHand]) {
        expect(existsSync(shot), `G-VISUAL capture ${shot}`).toBe(true);
      }
    });
  }
}

// P24.67 (ADR-0057): on /setup at the agent step with the steps before it done, the completed markers are
// a success wash and the current one a foreground ring; brass fills only the primary actions (dark).
test("/setup marks completed steps without the primary fill (dark, P24.67)", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    (
      globalThis as unknown as { localStorage: { setItem: (k: string, v: string) => void } }
    ).localStorage.setItem("mia.theme", "dark");
  });
  await fakeApi(page, AGENT_FIRST);
  await page.goto(AGENT_FIRST.path);
  await expect(page.getByRole("heading", { level: 1, name: AGENT_FIRST.heading })).toBeVisible();
  const progress = page.getByRole("navigation", { name: "Setup progress" });
  await expect(progress.locator("[data-step-marker] svg").first()).toBeVisible();
  expect(await primaryMarksOutsideActions(page), "primary marks on /setup").toEqual([]);
});
