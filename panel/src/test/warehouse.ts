// SPDX-License-Identifier: AGPL-3.0-only

import type { WarehousePublish } from "@/api/client";

/** The warehouse publish state while publishing works (P11.50): no banner. */
export const PUBLISHING_OK: WarehousePublish = {
  failing: false,
  last_attempt_at: "2026-11-26T00:22:40Z",
  last_success_at: "2026-11-26T00:22:45Z",
  publish_failing_since: null,
  reason: null,
  error: null,
  generation: 754,
  published_at: "2026-11-26T00:22:45Z",
};

/** The pilot's state (P11.32): every rebuild since generation 754 failed with too many open files. */
export const PUBLISH_FAILING: WarehousePublish = {
  failing: true,
  last_attempt_at: "2026-11-27T05:59:00Z",
  last_success_at: "2026-11-26T00:22:45Z",
  publish_failing_since: "2026-11-26T00:40:31Z",
  reason: "open_file_limit",
  error: "IOException: IO Error: Too many open files",
  generation: 754,
  published_at: "2026-11-26T00:22:45Z",
};
