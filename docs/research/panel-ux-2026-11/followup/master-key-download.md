# O-02 follow-up: the master key download, root cause and backend contract

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: Playwright reproduction against fresh local instances (`panel/scripts/e2e-server.sh`), the code and docs cited inline, and [ux-audit](../ux-audit.md), [design-mobbin](../design-mobbin.md), [copy-audit](../copy-audit.md). Reproduction script, logs and screenshots are raw material kept outside the repo. Outcome: [ADR-0034](../../../architecture/adr/0034-master-key-backup-confirm-to-close.md).
> Paths under `raw/` name evidence files (fetched pages, logs, scripts, screenshots); they are raw material kept outside the repo.

Owner item O-02 (owner brief, raw material kept outside the repo): "I ticked 'I've saved it' and continued; it didn't download anything, and I couldn't go back."

## 0. Summary

- **The synchronous `URL.revokeObjectURL` does not lose the file in Chromium.** In both the Chromium headless shell and full Chromium 156 the 32-byte file arrived, and it was byte-identical to the server's key file, even though the revoke ran 0.1–0.4 ms after `anchor.click()` (`raw/followup-2/accept-shell.json`, `accept-chromium.json`). In Chromium, ux-audit W-04/BUG-04's "might lose the only download" did not happen. Firefox was **NOT RUN** (not in the local Playwright cache).
- **The owner's symptom matches the gate bug, not the revoke.** The checkbox alone enables Continue (`panel/src/setup/wizard.tsx:314`, `disabled={!stored}`). This is reproduced: ticking the box enables Continue with no download, the wizard moves to "Demo or source", and there is no Back control (`raw/followup-2/skip-shell.json`). The server still reports `downloadable: true`. We do not know whether the owner clicked Download at all. If his browser blocked the download, the next bullet applies.
- **The real loss paths are "claim before delivery" and "false success".** (a) If the browser refuses the download, the UI still says "Downloaded as mia_master_key. This was the only download." The server has already spent the claim and answers 410 to every retry (`blocked-shell.json`). (b) If the connection drops after the server answered, the claim is spent and the panel shows **no error at all**, because `download()` does not catch a rejected fetch (`wizard.tsx:255-267`, `drop-shell.json`). A retry then shows the raw server message.
- **The key is never truly lost.** A generated key stays on the server at the key path (`backend/mia/vault/master.py:175-177`, `docs/security/secrets.md:12`), and Settings shows that path (`docs/panel/panel.md:176`). Losing the browser copy is a usability failure. It only becomes data loss if the server disk is lost before the owner backs up the key.
- **Recommendation: Option B**, which keeps the key downloadable until an explicit confirm. Close the download on confirm or on wizard completion, and require a re-authentication for any download after the first. Combine it with a client fix: a deferred revoke, a caught fetch error and honest copy. Continue is enabled only after a download response arrived in this session **and** the box is ticked. The box is disabled until then. Clicking Continue sends the confirm. Do not add a Settings re-download (C) or copy-as-text (D).

## 1. Reproduction

Setup: a panel build into `panel/node_modules/.e2e/dist` (the location `e2e-server.sh` serves, `panel/scripts/e2e-server.sh:17`). Six fresh instances were started via `e2e-server.sh <port>` with `TMPDIR` set to a scratch folder, so data and the generated key were in a per-port folder under it (`e2e-server.sh:12-16`). Every scenario walks steps 1–2 like `panel/e2e/wizard.spec.ts:55-66` and then acts on step 3. The script wraps `URL.createObjectURL`, `HTMLAnchorElement.click` and `URL.revokeObjectURL` to log their order. Server state was read with `GET /api/setup` and a direct `POST /api/setup/master-key` (session + CSRF). Every instance was stopped afterwards and the scratch folder was deleted.

| # | Scenario | Browser | File arrived? | UI after | Server after | Evidence |
|---|---|---|---|---|---|---|
| R1 | Normal download | Chromium 156 headless shell | Yes, 32 bytes, equal to the server key file | "Downloaded as mia_master_key. This was the only download."; Continue disabled until the box is ticked | `downloadable:false`, `downloaded_at` set; retry POST → **410** | `raw/followup-2/accept-shell.json`, `accept-shell-2-after.png` |
| R2 | Normal download | Full Chromium 156 (`channel: chromium`, new headless) | Yes, 32 bytes, equal | same | same, 410 | `accept-chromium.json`, `accept-chromium-2-after.png` |
| R3 | Download blocked by the browser (`acceptDownloads: false`, which stands in for a browser or policy refusing the save) | headless shell | **No**: `download.failure()` = refused | **False success**: "Downloaded as mia_master_key. This was the only download." | `downloadable:false`; retry → **410**. The browser copy is lost. | `blocked-shell.json`, `blocked-shell-2-after.png` |
| R4 | Download cancelled (`download.cancel()` on the download event) | headless shell | Yes: the Blob was already in memory and the save had finished before the cancel. Could not be cancelled in time. | same as R1 | 410 | `cancel-shell.json` |
| R5 | Connection drops after the server answered (`route.fetch()` then `route.abort("connectionreset")`) | headless shell | No | **No error shown**: the Download button stays and the console logs only `net::ERR_CONNECTION_RESET`. A second click shows the raw text "the master key can no longer be downloaded: it was downloaded already or you supplied it" | `downloadable:false`; 410 | `drop-shell.json`, `drop-shell-2-after-drop.png`, `drop-shell-3-ui-retry.png` |
| R6 | The owner's path: tick the box, Continue, no download | headless shell | No download started | Continue enabled by the box alone; next heading "Demo or source"; **0** Back controls. A reload returns to "Master key" (because `mode` is still null, `panel/src/setup/steps.ts:27`) | `downloadable:true` after Continue; a direct POST → 200 (32 bytes), then 410 | `skip-shell.json`, `skip-shell-2-next-step.png`, `skip-shell-3-after-reload.png` |
| — | Any scenario | Firefox | **NOT RUN**: only `chromium-*` and `chromium_headless_shell-*` are in `~/.cache/ms-playwright/` | — | — | — |
| — | Headed Chrome with "Ask where to save each file" | — | **NOT RUN**: headless cannot show the save dialog. Unknown whether a dialog cancelled by the user, after a synchronous revoke, behaves like R3 | — | — | — |

Notes:
- **Order observed in R1/R2.** `create` → `anchor.click` → `revoke`, all within one task (for example 585.6 / 585.7 / 586.1 ms in `accept-chromium.json`). In Chromium the download had already captured the Blob before the revoke ran. So deferring the revoke is a cheap safety measure for other engines, but it is not the fix for O-02 in Chromium.
- **R6 confirms ux-audit W-02/BUG-02** (`../ux-audit.md:31,192`). Ticking the box enables Continue, because the gate checks only `stored` (`wizard.tsx:250-251,314`).
- **R6 also confirms W-03.** The POST still answers 200 after the owner moved on. Reading the code: the route never calls `_require_open` (`backend/mia/panel_api/setup.py:241-249`, compared with `:265,281`), so this stays true **after the wizard is complete**. This was read from the code, not run after completion. A key the owner skipped stays downloadable forever, with only a session and CSRF token, and no UI says so.
- **R5 is a new client bug, not in the three audits.** openapi-fetch rejects on a network error, `download()` has no `try/catch` (`wizard.tsx:255-267`), and it is called as `void download()` (`wizard.tsx:294`). So the panel shows no error even though the server spent the claim.
- **R3 shows that the browser's download outcome is invisible to page script.** The UI sets `downloaded=true` as soon as `saveFile` returns (`wizard.tsx:264-265`). Copy-audit row 3's "Check that the file was saved" (`copy-audit.md:39`) is the honest wording. Its second half, "You cannot download it again", is only true under today's contract.

## 2. The current contract, as documented

- `docs/security/secrets.md:12`: when MIA generates the key, `setup.master_key_backup` stores only `key_id` and `downloaded_at`. `POST /api/setup/master-key` (session + CSRF) returns the 32 raw bytes **once** (`no-store`), claimed with a compare-and-set, then 410. A supplied or rotated key is never offered, and the key never enters `state.sqlite`.
- Code: the claim is in `backend/mia/state/setup.py:79-92`. The route claims and then streams (`backend/mia/panel_api/setup.py:244-258`). The state is read in `state/setup.py:71-76`.
- `docs/panel/panel.md:36,50` describe the same "one-time download; 410 afterwards" contract.
- Tests that lock it in: `backend/tests/unit/test_setup_wizard.py:91-103` (200 once, then 410, `downloadable:false`, no key bytes in `state.sqlite`), `:141-148` (a supplied key → 410), `:151-157` (survives a restart until used); the panel unit test `panel/src/setup/wizard.test.tsx:147-149,379-394`; the e2e test `panel/e2e/wizard.spec.ts:68-79`.
- The invariants involved:
  - S-01 (`docs/architecture/invariants.md:68`): "Secrets … are not read back through MCP or the panel." `secrets:test` scans every parameterless GET route (`backend/tests/gates/test_secrets.py:100-112`). The POST download is outside the scan by construction, so it is the single documented exception.
  - U-08 (`invariants.md:35`) covers saved **credentials**. The master key is not a saved credential, but it opens all of them (`secrets.md:11`). Any wider exposure of the key is therefore treated as a U-08/S-01 matter.
- The blueprint asks only for a "master key backup warning" in J-01 (`docs/blueprint/mia-blueprint-v1.md:280`). "Exactly once" is a P2.03 implementation choice (`secrets.md:12`), not a frozen blueprint rule, so changing it needs a doc update and an ADR, not a blueprint deviation.
- **Which deployments show this step at all.** `deploy/install.sh` creates the key file before the first start (`docs/operations/deployment.md:17`), and compose mounts it as a Docker secret (`deploy/compose.yaml:34-35,72-75`). That key is "supplied" (`generated:false`), so the wizard shows "You supplied the master key" and nothing to download (`wizard.tsx:269-278`). The download step only appears when MIA generates the key itself (`master.py:173-177`): `mia init`, a non-compose run, or the e2e server. We do not know which way the owner's instance was started.
- **Restore.** A backup never contains the key (`docs/operations/backup-restore.md:7,12`). `mia restore` takes no key argument (`backup-restore.md:14`). The service reads the key from the key file or from `MIA_MASTER_KEY` as base64 (`master.py:8,163-172`).

## 3. Contract options

The threat this feature is about: someone with the owner's panel session (stolen cookie + CSRF, XSS, or an unlocked browser) downloads the key. With a copy of `state.sqlite` or a backup, the key opens every stored credential (`secrets.md:11`). Today's one-time claim limits that window to "until the owner downloads it". Under R6, though, that window never closes (see §1, notes on R6).

### A. Claim on download (as today) plus an in-memory "Save again"

- **Change.** The server stays as it is. The client keeps the Blob in component state while step 3 is mounted, offers "Save again" from it, and revokes the object URL after a delay (`setTimeout`), not synchronously after `click()`.
- **R3 (blocked).** Partly fixed: "Save again" works only if the second save is allowed and the page has not been reloaded.
- **R5 (drop).** **Not fixed**: the bytes never reached the page, so there is nothing in memory to save again.
- **R6 (skip).** Not fixed without a client gate.
- **Threat, S-01.** Unchanged on the server. The key bytes stay in the JS heap for the life of the step. An XSS could read them, but an XSS could already POST while `downloadable` is true, so the gain for an attacker is small.
- **Threat, U-08 and secrets.md.** No change to the contract.
- **Doc/ADR.** `docs/panel/panel.md:36` gets a sentence about "Save again". No ADR.
- **Regression tests.**
  - Panel unit test: after a download, "Save again" calls `saveFile` without a second POST (`wizard.test.tsx` mock, `keyDownloads` stays 1).
  - Panel unit test: a rejected fetch shows an error (covers R5's missing `catch`).
  - Panel unit test: revoke after a timer (fake timers).
- **Verdict.** Not enough on its own. It leaves R5, and R3 after a reload, as unrecoverable.

### B. Downloadable until an explicit confirm

- **Change.**
  - `POST /api/setup/master-key` serves the key while it is unconfirmed, without claiming it. It records `served_at` for the first serve.
  - A new `POST /api/setup/master-key/confirm` (session + CSRF) runs the compare-and-set that `claim_master_key_download` (`state/setup.py:79-92`) runs today: it sets `downloaded_at`, and every later download returns 410.
  - The download also closes when the wizard completes (`POST /api/setup/complete`). The route gains `_require_open` (`setup.py:211-213`).
  - Any download **after the first serve** requires `reauthenticate` (`backend/mia/panel_api/auth.py:180-201`, password or TOTP).
- **R3 / R4 / R5.** All recoverable: "Download again" works until Continue, including after a reload.
- **R6.** Fixed by the client gate in §4.
- **Threat, S-01.**
  - The window during which the key can be fetched becomes "until confirm or wizard completion". Today it is "until the first download", or **forever** when the owner skips (§1, R6). Because completion now closes it, B is *shorter* than today in the skip case and longer only within the wizard.
  - The first download keeps today's auth (session + CSRF). Later downloads need a re-authentication, so a stolen cookie alone cannot fetch a second copy.
  - Concurrent requests may now both get the key. Today the CAS stops that (`state/setup.py:82`), but both requests come from the same authenticated owner, so the race no longer protects anything. The CAS moves to confirm, so exactly one confirm wins.
  - The key still never enters `state.sqlite`. Only `served_at` and `downloaded_at` are stored.
- **Threat, U-08.** No saved credential is shown. The key is still never returned by any GET (`secrets:test` scan unchanged).
- **Threat, secrets.md.** Line 12 must be rewritten: "served while unconfirmed (first serve: session + CSRF; later serves: re-authentication); closed by confirm or by wizard completion, then 410."
- **Doc/ADR.**
  - Change `docs/security/secrets.md:12` and `docs/panel/panel.md:36,50`. Add a confirm row to the wizard endpoint table (`panel.md:49-53`). Regenerate the OpenAPI client.
  - Write **a new ADR**, "Master key backup: confirm-to-close instead of claim-on-download". It changes the single documented S-01 exception, and the source precedence puts S invariants above docs (`AGENTS.md`, "Source precedence").
- **Regression tests.** Backend tests in `backend/tests/unit/test_setup_wizard.py`:
  - Two downloads before confirm: the second needs a re-authentication (403 without one, 200 with one), and the bytes are equal.
  - Confirm, then download → 410; a second confirm → 410 or 200, idempotent, never 500.
  - Two concurrent confirms: exactly one `downloaded_at` is written.
  - Wizard completion closes an unconfirmed download → 410.
  - A supplied key and a rotated key (`key_id` mismatch, `state/setup.py:73-74`) → 410 on both routes.
  - The key bytes are never in `state.sqlite` (keep `:103`).
  - The download survives a restart until confirm (adapt `:151-157`).
  - The `secrets:test` GET scan still passes, with an unconfirmed key present.

  Panel and e2e tests:
  - Panel unit test: the §4 gate.
  - Panel unit test: a rejected fetch shows an error.
  - Panel unit test: "Download again" after a reload asks for re-authentication.
  - E2E: R3 (`acceptDownloads:false`) → "Download again" after re-authentication delivers 32 bytes. Run it in Chromium; add Firefox when it is installed.
- **Verdict.** Fixes every reproduced loss path, closes the R6 forever-window, and needs one ADR and two doc edits.

### C. Re-download from Settings after re-authentication while unconfirmed

- **Change.** Settings → Security shows "Your key has not been backed up" with a Download button gated by `reauthenticate` while `downloadable` is true. This is ux-audit W-03 (`ux-audit.md:32`). Settings today shows only the key id, source, path and rotation (`panel/src/settings/settings-page.tsx:300-333`).
- **Threat, S-01.** It moves the key download from a one-off setup surface to a **permanent** post-setup surface. That window has no end unless something confirms. Re-authentication helps, but it still opens a second key-material route in the panel's everyday area.
- **Threat, U-08.** Same as B.
- **Threat, secrets.md.** Line 12 and the Settings paragraph (`panel.md:176`, "Key material is never returned (U-08)") would both have to change. `panel.md:176` states the opposite today.
- **Doc/ADR.** The same ADR as B, plus `panel.md:176`.
- **Regression tests.**
  - The Settings button is shown only when `downloadable`.
  - A 403 without re-authentication.
  - A 410 after confirm.
  - The `secrets:test` scan of `GET /api/settings` still passes.
- **Verdict.** Not recommended. The server disk already holds the key, and Settings can show the path and a copy command (`docker compose cp …`) without any key material. That covers "I skipped it" without a new key route.

### D. Copy as text (base64)

- **Change.** A route or response returns the key as base64 for the clipboard (design-mobbin Q1 `design-mobbin.md:621`, ux-audit W-04 `ux-audit.md:33`).
- **Threat, S-01.**
  - Key material enters the DOM and the system clipboard. Clipboard history and sync tools copy it off the machine with no MIA control.
  - A JSON body with the base64 key is exactly what the `secrets:test` scanner looks for (`test_secrets.py:7`). It would need its own exemption.
  - Clipboard writes on plain HTTP are unreliable (ux-audit G-07 was NOT RUN, `ux-audit.md:219`).
- **Threat, secrets.md.** It adds a second representation of the key. Design-mobbin says "`mia restore` would accept" the text, but `mia restore` takes no key (`backup-restore.md:14`). Only `MIA_MASTER_KEY` reads base64 (`master.py:8,167-172`), and the docs treat that path as a warned exception (`secrets.md:5,12`).
- **Doc/ADR.** It needs an ADR and a scanner exemption.
- **Regression tests.**
  - A scanner exemption test proving that only this route carries the key.
  - A clipboard e2e test.
- **Verdict.** Not recommended.

## 4. Recommendation

**Adopt B (confirm-to-close, re-authentication after the first serve, closed on wizard completion) plus the client fixes from A**: a deferred revoke, a caught fetch error and honest copy. Reject C and D for now.

The exact gating rule for step 3 when `master_key.generated && master_key.downloadable`:

1. **Before any successful response.** The primary button is "Download key file". The checkbox is **rendered but disabled**, with the helper text "Download the key file first." **Continue is disabled.**
2. **On a 200 response.** Call `saveFile`, then set `served = true`. The status reads "Your browser should have saved `mia_master_key`. Did not get it? Download again." Do not claim the save succeeded: page script cannot see the result (R3).
   - A secondary "Download again" button appears. It asks for the password or TOTP code (the server enforces re-authentication after the first serve).
   - The checkbox becomes enabled.
3. **On a network error or non-2xx response.** Show an error with Retry. `served` stays false. With B the claim is not spent, so Retry works (fixes R5).
4. **Continue is enabled iff `served && stored`.**
   - `served` means a 200 arrived in this browser session.
   - `stored` is the checkbox, worded "I saved the key file somewhere other than this server" (adapting copy-audit row 5, `copy-audit.md:41`).
   - On click, send `POST /api/setup/master-key/confirm`. On a 200 **or a 410**, go to the next step. Any other response shows an error and stays on the step.
5. **After a reload.** If `downloadable` is still true, the step shows the "Download again" (re-authentication) path with `served = false`, so the gate restarts at rule 1.
6. **If `!downloadable && generated` (already confirmed).** Show "Backed up on {downloaded_at}"; Continue is enabled. **If `!generated` (supplied key).** Keep the current text and an enabled Continue (`wizard.tsx:269-278`).
7. **Back.** Out of scope for the contract, but needed for O-02. A Back on step 3 goes to step 2's TOTP screen; it does not undo the password. Closing the download on wizard completion makes it safe for the owner to leave step 3 without confirming: nothing stays open after setup.

Supporting changes:
- Revoke the object URL in a `setTimeout` (Firefox **NOT RUN**, so this is a precaution).
- Wrap `download()` in `try/catch` (`wizard.tsx:255-267`).
- Settings → Security shows the key file path and how to copy it from the server, but no key material (`panel.md:176` unchanged).

## 5. Open points

- Firefox, and headed Chrome with a save dialog: **NOT RUN**. Run the R1/R3/R5 matrix again when Firefox is in the Playwright cache.
- How the owner's instance was started (`install.sh`, which supplies the key, or a generated key) is unknown. It decides whether he saw this step for the reason assumed here.
- The ADR number is not assigned yet. The newest ADR is 0033 (`docs/architecture/adr/`).
