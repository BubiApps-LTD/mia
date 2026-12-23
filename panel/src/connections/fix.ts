// SPDX-License-Identifier: AGPL-3.0-only

import { formatUtc } from "@/connections/shared";

// One fix per error kind (P24.05, ux-audit X-04/X-06, mockup 05b): a failing connection says its cause
// in words and offers exactly one action. The kinds are the scheduler's permanent error kinds
// (`jobs.error_kind`, P11.39); any other failure is retried by MIA, so its one action is Sync now.

export type FixAction =
  | { kind: "link"; cause: string; label: string; href: string }
  | { kind: "sync"; cause: string; label: string };

/** An in-page link to a section of the connection page (its heading's ID). */
function section(id: string): string {
  return `#${id}`;
}

const KEY: FixAction = {
  kind: "link",
  cause: "The source rejected the saved key.",
  label: "Replace key",
  href: section("connection-credential"),
};

const BY_KIND: Readonly<Record<string, FixAction>> = {
  auth: KEY,
  permission: {
    kind: "link",
    cause: "The key works but may not read this data.",
    label: "Check the key's access",
    href: section("connection-credential"),
  },
  config_unbound: {
    kind: "link",
    cause: "No account, app or campaign of this connection is assigned to a project.",
    label: "Assign to a project",
    href: section("connection-assignments"),
  },
  unknown_stream: {
    kind: "link",
    cause: "The source no longer offers one of the data feeds.",
    label: "Review data feeds",
    href: section("connection-streams"),
  },
  request_rejected: {
    kind: "link",
    cause: "The source refused the request for one of the data feeds.",
    label: "Review data feeds",
    href: section("connection-streams"),
  },
  egress: {
    kind: "link",
    cause: "A request went to a host this source may not call, so MIA blocked it.",
    label: "Open System & security",
    href: "/settings/system",
  },
};

const RETRY: FixAction = {
  kind: "sync",
  cause: "The source did not answer as expected. MIA retries on its own.",
  label: "Retry the failed sync now",
};

/** The one fix of a failure: by its error kind; a connection whose key was rejected always gets the key. */
export function fixAction(errorKind: string | null, status: string): FixAction {
  if (status === "auth_error") return KEY;
  if (errorKind !== null && Object.hasOwn(BY_KIND, errorKind)) return BY_KIND[errorKind] ?? RETRY;
  return RETRY;
}

/** A run's error kind in words, for the run history ("Key rejected"); `null` for a run without one. */
export function errorKindText(errorKind: string | null): string | null {
  switch (errorKind) {
    case null:
      return null;
    case "auth":
      return "Key rejected";
    case "permission":
      return "No permission";
    case "config_unbound":
      return "Nothing assigned";
    case "unknown_stream":
      return "Feed not offered";
    case "request_rejected":
      return "Request refused";
    case "egress":
      return "Host not allowed";
    case "transient_exhausted":
      return "Retries used up";
    default:
      return errorKind;
  }
}

/** A run's outcome in words. */
export function runStatusText(status: string): string {
  switch (status) {
    case "done":
      return "Done";
    case "failed":
      return "Failed";
    case "running":
      return "Running";
    case "queued":
      return "Queued";
    default:
      return status;
  }
}

/**
 * A run's or the last success's time in the one UTC format of the P24 binding rule ("2026-12-21 14:05
 * UTC"), the same moment `connection_get` gives the agent.
 */
export function runTime(at: string): string {
  return formatUtc(at);
}
