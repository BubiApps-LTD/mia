// SPDX-License-Identifier: AGPL-3.0-only

import { execFileSync } from "node:child_process";
import { join } from "node:path";

import type { Page } from "@playwright/test";

// P16.15 (ADR-0045 M33 option 2): the wizard's step 2 asks for the code `mia setup-token` printed, so a fresh
// install is not first-come. verify:smoke runs `docker exec ... mia setup-token` and passes the code in
// MIA_E2E_SETUP_CODE; a local instance of scripts/e2e-server.sh (data folder $TMPDIR/mia-e2e-<port>/data)
// gets one from the same command run on that folder, as the owner would on the server.

const BACKEND = join(import.meta.dirname, "..", "..", "backend");
const PRINTED = /^MIA setup token: (mia_setup_[A-Za-z0-9_-]{43})$/m;

/** The setup code for the MIA instance at `url` (the page's address). */
export function setupCode(url: string): string {
  const given = process.env["MIA_E2E_SETUP_CODE"];
  if (given !== undefined && given !== "") return given;
  const port = new URL(url).port;
  const data = join(process.env["TMPDIR"] ?? "/tmp", `mia-e2e-${port}`, "data");
  const out = execFileSync("uv", ["run", "--frozen", "mia", "setup-token", "--data-dir", data], {
    cwd: BACKEND,
    encoding: "utf8",
  });
  const found = PRINTED.exec(out);
  if (found?.[1] === undefined) throw new Error("mia setup-token printed no code");
  return found[1];
}

/** Fill the wizard's "Setup code" field (step 2) with a fresh code for the page's instance. */
export async function fillSetupCode(page: Page): Promise<void> {
  await page.getByLabel("Setup code").fill(setupCode(page.url()));
}
