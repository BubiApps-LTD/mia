// SPDX-License-Identifier: AGPL-3.0-only

import type { Page, Route } from "@playwright/test";

import { type Fake, mirror, nameKey } from "./readiness";

// P20.01: the providers' side of the capture walks (e2e/capture.spec.ts, e2e/capture-offline.spec.ts),
// shared so the walk and its offline check fake exactly the same routes. Nothing reaches a provider
// (U-05): "Test and save" (`POST /api/sources/<source>/connect`, whose handler runs the connector's real
// connection test) is answered here from the backend's no-test routes, the connection test and discovery
// are answered here, every other provider-bound panel route is aborted (the tripwire), and any request
// to a host other than this machine is aborted too. Each blocked request is recorded, and
// `expectOffline` fails the walk with it.

/** The faked provider side, plus what the tripwire and the egress guard blocked. */
export interface OfflineFake extends Fake {
  /** `this step would call a provider: <METHOD> <path>`, one per blocked panel route */
  blocked: string[];
  /** `<METHOD> <url>` of each request to a host other than this machine (U-05) */
  egress: string[];
  /** `<METHOD> <path>` of each backend route the fake sent a faked call to, in order */
  forwarded: string[];
}

export interface Discovered {
  ok: boolean;
  parts: Record<string, unknown>[];
  error: null;
}

/**
 * The provider-bound panel routes: each one makes the backend call the source's API. The fake answers
 * some; any one it did not answer is aborted.
 */
export const TRIPWIRE: readonly { method: string; path: RegExp }[] = [
  { method: "POST", path: /^\/api\/sources\/[^/]+\/connect$/ },
  { method: "POST", path: /^\/api\/connections\/[^/]+\/(test|discover|live)$/ },
  { method: "POST", path: /^\/api\/connections\/[^/]+\/oauth\/start$/ },
];

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost"]);

/** The tripwire's message for a blocked request. */
export function tripped(method: string, path: string): string {
  return `this step would call a provider: ${method} ${path}`;
}

function local(url: URL): boolean {
  return !url.protocol.startsWith("http") || LOCAL_HOSTS.has(url.hostname);
}

/**
 * Fake the providers' side on `page`: a passing RevenueCat test with one project to assign, the
 * discovery `discovered` gives, and the tripwire and egress guard around them. The backend never saw the
 * faked calls, so its reads still say "untested"; they are shown with the status the test gave (and,
 * for the readiness captures, the data readiness the walk sets, under `clock`).
 */
export async function fakeProviderApi(
  page: Page,
  { clock, discovered }: { clock: Date; discovered: (source: string | undefined) => Discovered },
): Promise<OfflineFake> {
  const fake: OfflineFake = {
    tested: new Set(),
    sources: new Map(),
    readiness: null,
    names: new Map(),
    blocked: [],
    egress: [],
    forwarded: [],
  };
  // browser-side egress (U-05): a request to any other host never leaves, and fails the walk
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!local(url)) fake.egress.push(`${request.method()} ${request.url()}`);
  });
  await page.route(
    (url) => !local(url),
    async (route) => {
      await route.abort("blockedbyclient");
    },
  );
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    const created = /^\/api\/sources\/([^/]+)\/connections$/.exec(url.pathname);
    if (method === "POST" && created !== null) {
      const response = await route.fetch();
      const body = (await response.json()) as { connection?: { connection_id?: string } };
      const id = body.connection?.connection_id;
      const [, source = ""] = created;
      if (id !== undefined) fake.sources.set(id, source);
      await route.fulfill({ response, body: JSON.stringify(body) });
      return;
    }
    const connect = /^\/api\/sources\/([^/]+)\/connect$/.exec(url.pathname);
    if (method === "POST" && connect !== null) {
      const [, source = ""] = connect;
      await testAndSave(route, fake, source);
      return;
    }
    const call = /^\/api\/connections\/([^/]+)\/(test|discover)$/.exec(url.pathname);
    if (method === "POST" && call !== null) {
      const [, id = "", kind] = call;
      if (kind === "test") fake.tested.add(id);
      const body =
        kind === "test"
          ? { ok: true, message: "Reached 1 RevenueCat project.", error: null, status: "active" }
          : discovered(fake.sources.get(id));
      if (kind === "discover" && "parts" in body) {
        // P13.31: the reads name what this discovery reported, as the backend's part names would
        for (const part of body.parts as {
          selector_type: string;
          selector_value: string;
          name?: string;
        }[]) {
          if (part.name !== undefined) {
            fake.names?.set(nameKey(id, part.selector_type, part.selector_value), part.name);
          }
        }
      }
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
      return;
    }
    if (TRIPWIRE.some((t) => t.method === method && t.path.test(url.pathname))) {
      await trip(route, fake, method, url.pathname);
      return;
    }
    if (method !== "GET" || (fake.tested.size === 0 && fake.names?.size === 0)) {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const type = response.headers()["content-type"] ?? "";
    if (!type.includes("application/json")) {
      await route.fulfill({ response });
      return;
    }
    await route.fulfill({
      response,
      body: JSON.stringify(mirror(await response.json(), fake, clock)),
    });
  });
  return fake;
}

interface ConnectBody {
  values?: Record<string, unknown>;
  display_name?: string;
  connection_id?: string;
  project_id?: string;
}

/**
 * "Test and save" without the provider: the backend's own handler would run the connector's real
 * connection test, so the typed key goes to the route that saves without a test instead (a new
 * connection: `POST /api/sources/<source>/connections`; a key replacement: `PUT
 * /api/connections/<id>/credential`, the route the dialog's `save()` uses), with the page's cookies and
 * CSRF header. A refusal (a key the source's form check rejects) is passed through as the backend gave
 * it; a saved key answers as a passed test, and the connection's reads then show it tested.
 */
async function testAndSave(route: Route, fake: OfflineFake, source: string): Promise<void> {
  const request = route.request();
  const body = (request.postDataJSON() ?? {}) as ConnectBody;
  const origin = new URL(request.url()).origin;
  const replacing = body.connection_id;
  const [method, path, sentBody] =
    replacing === undefined
      ? [
          "POST",
          `/api/sources/${source}/connections`,
          {
            display_name: body.display_name,
            values: body.values,
            ...(body.project_id === undefined ? {} : { project_id: body.project_id }),
          },
        ]
      : ["PUT", `/api/connections/${replacing}/credential`, { values: body.values }];
  fake.forwarded.push(`${method} ${path}`);
  const response = await route.fetch({
    url: `${origin}${path}`,
    method,
    postData: JSON.stringify(sentBody),
  });
  if (!response.ok()) {
    await route.fulfill({ response });
    return;
  }
  const saved = (await response.json()) as { connection?: { connection_id?: string } };
  const id = saved.connection?.connection_id ?? replacing;
  if (id === undefined) {
    await route.fulfill({ response });
    return;
  }
  fake.sources.set(id, source);
  fake.tested.add(id);
  await route.fulfill({
    contentType: "application/json",
    body: JSON.stringify({
      ok: true,
      message: "Reached 1 RevenueCat project.",
      error: null,
      connection_id: id,
    }),
  });
}

async function trip(route: Route, fake: OfflineFake, method: string, path: string): Promise<void> {
  fake.blocked.push(tripped(method, path));
  await route.abort("blockedbyclient");
}

/** Fail the walk when the tripwire or the egress guard blocked a request. */
export function expectOffline(fake: OfflineFake): void {
  const blocked = fake.blocked.at(0);
  if (blocked !== undefined) throw new Error(blocked);
  const egress = fake.egress.at(0);
  if (egress !== undefined) throw new Error(`this step would leave the machine: ${egress}`);
}
