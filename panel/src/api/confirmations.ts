// SPDX-License-Identifier: AGPL-3.0-only

import type { Middleware } from "openapi-fetch";
import { toast } from "sonner";

// Toasts confirm something the user just did (P13.13, design-mobbin §2.11): sonner, top-right (clear
// of sticky footers and tile grids, P13.28 R-14), 4 s, paused on hover, at most one at a time and gone
// when the user leaves the screen or opens a dialog (P13.22 V-21, P13.28 R-14). One table names the
// confirmation of every state-changing panel request, so
// every page confirms its actions the same way. A request whose answer the page shows in place (a
// connection test, a SQL result, an approval's outcome, a setup step) is listed with `null`. Errors
// are never toasts: the page shows them inline with what to do. These are in-panel confirmations, not
// notifications (ADR-0020): no browser Notification API, sound, email or push.

/** The toast's lifetime: 4 s, paused while the pointer is over it (sonner's default). */
export const TOAST_DURATION_MS = 4000;

/** The one toast region's corner (P13.28, R-14): top-right, so it never covers a footer or a grid. */
export const TOAST_POSITION = "top-right";

/**
 * The toast region's distance from the top (P13.32): below the header bar (the shell's 56 px bar, the
 * setup and sign-in header), so a toast never covers the theme switch, Sign out or the breadcrumb.
 */
export const TOAST_OFFSET = { top: 72 } as const;

/** `METHOD /schema/path` → the confirmation, or `null` when the page shows the result itself. */
export const CONFIRMATIONS: Readonly<Record<string, string | null>> = {
  // approvals: the outcome of approve/execute is shown on the proposal itself
  "POST /api/actions/proposals/{proposal_id}/approve-all": null,
  "POST /api/actions/{action_id}/approve": null,
  "POST /api/actions/{action_id}/execute": null,
  "POST /api/actions/{action_id}/verify-manual": null,
  "POST /api/actions/{action_id}/reject": "Change rejected",
  "POST /api/actions/{action_id}/undo": "Undo ready for your approval",
  "POST /api/actions/{action_id}/dismiss-manual": "Marked as not done",
  "PUT /api/actions/settings/account-limit": "Account limit saved",
  "PUT /api/actions/settings/budget-ceiling": "Budget ceiling saved",
  "PUT /api/actions/settings/enablement": "Change types saved",
  "PUT /api/actions/settings/limits": "Limit saved",
  "PUT /api/actions/settings/master-switch": "Write switch saved",
  // sign-in and the setup wizard move to the next screen instead
  "POST /api/auth/login": null,
  "POST /api/auth/logout": null,
  "POST /api/auth/setup": null,
  // P16.15: the single-use admin setup page goes on to two-factor sign-in and the key backup
  "POST /api/admin-setup/{link_id}": null,
  // P21.08: "Allow this agent" on the admin setup page goes on to its last screen
  "PUT /api/mcp/agent-grant": null,
  "POST /api/auth/totp/setup": null,
  "POST /api/setup/complete": null,
  "POST /api/setup/master-key": null,
  "POST /api/setup/master-key/confirm": null,
  "POST /api/setup/mode": null,
  "POST /api/setup/project": null,
  "POST /api/oauth/complete": null,
  // P16.11: the single-use credential page shows the saved-and-tested outcome itself
  "POST /api/connect/{link_id}": null,
  // P17.08: the page goes on to the provider's sign-in
  "POST /api/connect/{link_id}/oauth/start": null,
  // P16.22: the single-use confirm page shows the job outcome itself
  "POST /api/confirm/{link_id}": null,
  // P17.21: the single-use token reveal page shows the new token itself
  "POST /api/reveal/{link_id}": null,
  // P17.27: the single-use review page shows the approval or rejection outcome itself
  "POST /api/review/{link_id}": null,
  "POST /api/auth/password": "Password changed",
  "POST /api/auth/totp/enable": "Two-factor sign-in turned on",
  "POST /api/auth/totp/disable": "Two-factor sign-in turned off",
  "DELETE /api/auth/sessions/{session_id}": "Session signed out",
  // connections: a test or discovery shows its result next to the button
  "POST /api/connections/{connection_id}/test": null,
  "POST /api/connections/{connection_id}/discover": null,
  "POST /api/connections/{connection_id}/oauth/start": null,
  "POST /api/connections/{connection_id}/sync": "Sync started",
  "PUT /api/connections/{connection_id}/credential": "Credential saved",
  "PATCH /api/connections/{connection_id}": "Sync interval saved",
  "PATCH /api/connections/{connection_id}/streams/{stream}": "Data feed saved",
  "POST /api/connections/{connection_id}/streams/{stream}/retry-history":
    "Failed parts queued again",
  "PUT /api/connections/{connection_id}/writes": "Writes turned on",
  "DELETE /api/connections/{connection_id}/writes": "Writes turned off",
  "DELETE /api/connections/{connection_id}": "Disconnected",
  // the provider dialog shows "Testing the key…" and then the result in place (P11.17)
  "POST /api/sources/{source}/connections": null,
  "POST /api/sources/{source}/connect": null,
  "POST /api/unassigned/assign": "Assigned to the project",
  // the SQL console shows its rows
  "POST /api/data/sql": null,
  // repositories
  "POST /api/github/connections": "GitHub connected",
  "PUT /api/github/connections/{connection_id}/token": "GitHub token saved",
  "PUT /api/github/read-deny": "Protected files saved",
  // agents: a new token or client secret is shown once on the page
  "POST /api/mcp/tokens": null,
  "POST /api/mcp/oauth/clients": null,
  "POST /api/mcp/tokens/{token_id}/revoke": "Token revoked",
  "POST /api/mcp/oauth/clients/{client_id}/revoke": "Client revoked",
  "POST /api/mcp/oauth/grants/{grant_id}/revoke": "Access revoked",
  "PUT /api/mcp/oauth/dcr": "Client registration saved",
  // projects
  "POST /api/projects": "Project created",
  "PATCH /api/projects/{project_id}": "Project saved",
  "DELETE /api/projects/{project_id}": "Project deleted",
  "POST /api/projects/{project_id}/apps": "App added",
  "PATCH /api/projects/{project_id}/apps/{app_id}": "App saved",
  "DELETE /api/projects/{project_id}/apps/{app_id}": "App removed",
  "POST /api/projects/{project_id}/bindings": "Added to the project",
  "DELETE /api/projects/{project_id}/bindings": "Removed from the project",
  "POST /api/projects/{project_id}/cv-schemas": "Conversion value schema saved",
  "DELETE /api/projects/{project_id}/cv-schemas/{schema_id}": "Conversion value schema removed",
  "PUT /api/projects/{project_id}/memory/notes/{slug}": "Note saved",
  "POST /api/projects/{project_id}/memory/notes/{slug}/edit": "Note saved",
  "POST /api/projects/{project_id}/memory/notes/{slug}/archive": "Note archived",
  "POST /api/projects/{project_id}/memory/notes/{slug}/restore": "Note restored",
  "POST /api/projects/{project_id}/memory/notes/{slug}/revert": "Note reverted",
  "POST /api/projects/{project_id}/memory/notes/{slug}/confirm": "Note confirmed",
  "POST /api/projects/{project_id}/memory/proposals/{proposal_id}/approve": "Agent write approved",
  "POST /api/projects/{project_id}/memory/proposals/{proposal_id}/reject": "Agent write rejected",
  "DELETE /api/projects/{project_id}/memory/notes/{slug}": "Note deleted",
  "POST /api/projects/{project_id}/memory/runlog": "Runlog entry added",
  "PATCH /api/projects/{project_id}/memory/settings": "Memory settings saved",
  "PUT /api/projects/{project_id}/memory/settings/review": "Memory review setting saved",
  // the import card shows its dry-run or import report in place (P19.07)
  "POST /api/projects/{project_id}/memory/import": null,
  "POST /api/projects/{project_id}/repos": "Repository added",
  "PATCH /api/projects/{project_id}/repos/{owner}/{name}": "Repository saved",
  "DELETE /api/projects/{project_id}/repos/{owner}/{name}": "Repository removed",
  // settings
  "PUT /api/settings/backups": "Backup settings saved",
  // Back up now shows "Backup queued", "Done: <file>" or the error beside its button (P24.39)
  "POST /api/settings/backups/run": null,
  "PUT /api/settings/public-url": "Public address saved",
  "PUT /api/settings/retention": "Retention saved",
  "PUT /api/settings/update-check": "Update check saved",
};

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** The confirmation of a finished request, or null (a read, a failure or an in-place result). */
export function confirmationFor(method: string, schemaPath: string, ok: boolean): string | null {
  const verb = method.toUpperCase();
  if (!ok || SAFE_METHODS.has(verb)) return null;
  return CONFIRMATIONS[`${verb} ${schemaPath}`] ?? null;
}

/**
 * A toast shown this long before a route or wizard-step change survives it: the confirmation of the
 * request that caused the change ("Project created", then the project page) stays readable.
 */
export const NAVIGATION_GRACE_MS = 1000;

/** The confirmations on screen, by toast id, with when each was shown. */
const shown = new Map<string | number, number>();

/**
 * Shows one confirmation (P13.22, V-21): at most one is visible, so a new one replaces the last, and
 * the same message twice is one toast.
 */
export function showConfirmation(message: string, now: number = Date.now()): void {
  for (const id of shown.keys()) if (id !== message) toast.dismiss(id);
  shown.clear();
  const forget = () => {
    shown.delete(message);
  };
  const id = toast.success(message, {
    id: message,
    duration: TOAST_DURATION_MS,
    onDismiss: forget,
    onAutoClose: forget,
  });
  shown.set(id, now);
}

/**
 * Dismisses the confirmations that belong to the screen being left (V-21); called on every route and
 * wizard-step change. One shown within `NAVIGATION_GRACE_MS` belongs to the action that navigated.
 */
export function dismissStaleConfirmations(now: number = Date.now()): void {
  for (const [id, at] of shown) {
    if (now - at > NAVIGATION_GRACE_MS) {
      toast.dismiss(id);
      shown.delete(id);
    }
  }
}

/**
 * Dismisses every confirmation on screen (P13.28, R-14): opening a dialog starts a new step, so the
 * toast of the step before must not sit over it.
 */
export function dismissAllConfirmations(): void {
  for (const id of shown.keys()) toast.dismiss(id);
  shown.clear();
}

/** Shows the confirmation toast of every successful state-changing request. */
export function confirmationMiddleware(): Middleware {
  return {
    onResponse({ request, response, schemaPath }) {
      const message = confirmationFor(request.method, schemaPath, response.ok);
      if (message !== null) showConfirmation(message);
      return undefined;
    },
  };
}
