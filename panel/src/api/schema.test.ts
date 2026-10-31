// SPDX-License-Identifier: AGPL-3.0-only

import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript";
import { describe, expect, it } from "vitest";

import document from "../../openapi.json?raw";

// The panel's API types are generated from the backend's OpenAPI document (P2.01). The backend test
// `test_panel_api.py` keeps openapi.json in step with the code; this test keeps schema.d.ts in step with
// openapi.json. `pnpm api:generate` rewrites schema.d.ts after an API change.
describe("generated API types", () => {
  it("match the committed OpenAPI document", async () => {
    const ast = await openapiTS(JSON.parse(document) as Parameters<typeof openapiTS>[0]);
    const generated = `// SPDX-License-Identifier: AGPL-3.0-only\n${COMMENT_HEADER}${astToString(ast)}`;
    await expect(generated).toMatchFileSnapshot("./schema.d.ts");
  });
});
