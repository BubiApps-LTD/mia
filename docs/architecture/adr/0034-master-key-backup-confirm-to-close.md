# ADR-0034: Master-key backup: downloadable until confirmed, re-authentication after the first serve, closed when setup completes

> Last updated: 2026-12-25 — P24.95 (client gate amended: in this browser, kept in localStorage); 2026-11-05 — P13 registration · Status: Accepted · Replaces the one-time compare-and-set download of P2.03 ([secrets](../../security/secrets.md)); implemented by P13.05 (backend) and P13.06 (wizard); evidence in [master-key download](../../research/panel-ux-2026-11/followup/master-key-download.md)

## Context
When MIA generates the master key itself (`mia init`, a non-compose run), setup step 3 offers the key file for download. P2.03 made the download one-time: `POST /api/setup/master-key` claims it with a compare-and-set **before** the response is sent and answers 410 afterwards. The owner ticked "I have stored the key file", continued, got no file and could not go back (O-02). A Playwright reproduction on fresh instances showed:
- the checkbox alone enables Continue; the wizard has no Back;
- a download the browser refuses still shows "Downloaded … This was the only download", and the server already answers 410;
- a connection that drops after the server answered shows no error at all (the panel never catches the rejected fetch), and the claim is spent;
- a key the owner skipped stays downloadable forever with only a session and CSRF token, because the route never checks that the wizard is open.

The key itself is not lost: it stays in the key file on the server. Losing the browser copy is a usability failure that becomes data loss only if the server disk is lost before a backup. The download is the single documented exception to S-01 ("secrets are not read back through the panel"); the key opens every saved credential (U-08), so any change to its exposure needs an ADR.

## Decision
Contract B ("confirm-to-close"):
- **Serve while unconfirmed.** `POST /api/setup/master-key` (session + CSRF) returns the 32 raw bytes (`Cache-Control: no-store`) while the generated key is unconfirmed, without claiming it. The first serve records `served_at`.
- **Re-authentication after the first serve.** Any download after `served_at` is set needs the password or, with TOTP on, a TOTP code (the existing `reauthenticate` check, counted by the login rate limit); without it the answer is 403 and nothing is sent. A stolen cookie alone cannot fetch a second copy.
- **Confirm closes it.** A new `POST /api/setup/master-key/confirm` (session + CSRF) runs the compare-and-set that the download ran before: it sets `downloaded_at` once (concurrent confirms write it exactly once; a repeat answers 410 or 200, never 500), and every later download answers 410.
- **Setup completion closes it.** `POST /api/setup/complete` closes an unconfirmed download; afterwards the download and confirm routes answer 410. A supplied key or a rotated key (`key_id` mismatch) is never offered (410 on both routes), as before.
- **State.** `GET /api/setup` reports `served_at` and `downloadable`. `state.sqlite` stores only `key_id`, `served_at` and `downloaded_at`; the key material never enters it.
- **Client gate (P13.06).** Continue on the key step is enabled iff a 200 download response arrived **in this browser session** (amended by P24.95: in this browser, remembered per key id in `localStorage`, so a reload or a second tab keeps it; the server rules are unchanged) and the checkbox "I saved the key file somewhere other than this server" is ticked; the checkbox stays disabled until that 200. A network error or a non-2xx answer shows an error with Retry. "Download again" asks for re-authentication. The object URL is revoked after a delay (`setTimeout`), not synchronously after `click()`, so the browser can start the download first. Copy is honest: "Your browser should have saved `mia_master_key`." Continue sends the confirm; a 200 or 410 moves on. "Continue without a backup?" is an alert dialog with Cancel.
- **Settings → Security** shows the key file path and how to copy it from the server, never key material.

## Alternatives
- **A. Keep claim-on-download and keep the bytes in memory for "Save again":** a dropped connection never delivers the bytes and a reload loses them, so two reproduced loss paths stay unrecoverable.
- **C. A re-download in Settings after re-authentication:** turns a one-off setup surface into a permanent key-material route in the everyday panel; the server already holds the key, and showing its path covers "I skipped it".
- **D. Copy the key as base64 text:** puts key material in the DOM and the clipboard (history and sync tools), needs a `secrets:test` exemption, and `mia restore` takes no key argument.
- **Leave the contract and fix only the client gate:** the refused and dropped downloads still spend the only claim.

## Consequences
- The fetch window becomes "until confirm or setup completion". That is longer than today within the wizard and shorter than today when the owner skips (today it never closes).
- Two downloads before confirm can both receive the key; both come from the authenticated owner, and the second needs re-authentication.
- `docs/security/secrets.md` and `docs/panel/panel.md` describe the new contract; the OpenAPI client is regenerated; the existing one-time-download tests change with it.
- Firefox and a headed save dialog were not reproduced (NOT RUN); the deferred revoke is a precaution for them.

## Revisit when
- MIA gains a key backup outside the wizard (for example an export bundled with `mia backup`), or the restore flow starts taking the key as input.
- A browser reproduction shows the deferred revoke or the session-scoped gate failing.

## Enforcement
P13.05 regression tests in `backend/tests/unit/test_setup_wizard.py`: a re-download before confirm needs re-authentication (403 without, 200 with, equal bytes); confirm then download → 410; concurrent confirms write `downloaded_at` once; setup completion → 410; supplied and rotated keys → 410; an interrupted first response leaves the key downloadable; no key bytes in `state.sqlite`; the download survives a restart until confirmed. `secrets:test` (critical path, [vault rules](../../../.claude/rules/vault.md)) still finds no key material in any GET response. P13.06 panel tests cover the gate (checkbox alone never enables Continue), the caught network error with Retry, and "Download again" with re-authentication.
