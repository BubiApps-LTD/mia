# Panel copy audit: glossary and 40 rewrites

> Last updated: 2026-11-05 — P13 registration (panel UX round)
> Source: panel and connector source at commit `1ff5e29` (keys below) and the [persona brief](persona.md); the owner brief and the review-pool output are raw material kept outside the repo.

US-English copy audit for the evening evaluator. Recommendations are editorial judgments based on source inspection, not observed user-test results. Old text contains exact excerpts; placeholders represent runtime values. Apply terminology changes consistently to visible labels, accessible names, and cross-references.

| Concept | Preferred user-facing term |
|---|---|
| Provider integration | Source |
| Saved source access configuration | Connection |
| Account-scoped connection | Shared connection |
| Project-scoped connection | Project-only connection |
| Binding / marking | Project assignment; verb: Assign |
| Master key | Encryption key; explain its purpose before requesting a backup |
| Stream | Data feed |
| Pull | Sync |
| Backfill | History import |
| Restatement window | Recent data refresh window |
| Published generation | Published snapshot |
| MCP access | Agent access (MCP) on first mention |
| Scope | Permission |
| TOTP code | Authenticator code |
| vendor_computed | Computed by the source; retain machine identifiers in technical contracts |
| Proposal / action | Proposal = group of proposed ad changes; action = one change |

| # | File:line key | Old | New | Why |
|---|---|---|---|---|
| 1 | ST:9 | Master key | Back up your encryption key | Names the task. |
| 2 | W:283 | MIA generated a master key (key id {id}). It encrypts every credential you save. | This encryption key protects your saved source credentials. Key ID: {id}. | Purpose before internals. |
| 3 | W:290 | Downloaded as {filename}. This was the only download. | Download started: {filename}. Check that the file was saved. You cannot download it again. | Browser completion is unverified. |
| 4 | W:294 | Download the master key | Download encryption key | Matches the glossary. |
| 5 | W:312 | I have stored the key file in a safe place | I downloaded the encryption key and saved a separate backup | Makes the acknowledgment explicit. |
| 6 | W:402 | Connect a source | Create your first project | Names the actual next step. |
| 7 | W:504 | Connect the project's sources in this order. | Choose a source to connect. For shared connections, assign the accounts or apps that belong to this project. | Removes implied mandatory order and level jargon. |
| 8 | W:611 | MIA is ready. Ask your agent: | Setup is complete. Once your agent is connected, ask: | Completion does not prove connectivity. |
| 9 | SC:75 | Account-level: connected once, then the part that belongs to this project is marked. | Shared connection: connect once, then assign accounts or apps to each project. | Explains reuse and assignment. |
| 10 | SC:76 | Project-level: this project's own key. | Project-only connection: available only to this project. | Describes access boundaries. |
| 11 | SC:124 | Get the credential | Set up access to {provider} | Avoids an abstract singular credential. |
| 12 | SC:132 | Open the console | Open {provider} setup | Identifies the destination. |
| 13 | SC:289 + GA:34 | Manager account ID (optional) (optional) | Manager account ID (optional) | Render optionality once; keep it out of schema titles. |
| 14 | SC:460 | Mark for this project | Assign to this project | One verb for assignment. |
| 15 | PP:169 | Aliases | Other project names (optional) | Explains an unfamiliar field. |
| 16 | PP:20 | Repos | Repositories | Uses the full term already present elsewhere. |
| 17 | PP:20 | SKAN schemas | SKAdNetwork conversion values | Expands the acronym and names the content. |
| 18 | CV:79 | Enter what your iOS apps' SKAN conversion values mean… | Define your iOS apps' SKAdNetwork conversion values if no connected source provides them. Each definition applies from its start date until the next definition starts. | Distinguishes schema versions from app releases. |
| 19 | SE:135 | Bind a source | Assign source data | Removes binding jargon. |
| 20 | SE:113 | Unbind | Remove assignment | Distinguishes assignment removal from disconnecting access. |
| 21 | CL:30 | A connection is one saved credential of a source. | Connections store access settings for your sources. Shared connections can serve multiple projects; assign each project's accounts or apps on its Sources tab. | Avoids equating a connection with one secret. |
| 22 | CP:459 | Streams | Data feeds | Introduces the glossary term. |
| 23 | CP:510 | Restatement window | Recent data refresh window | Explains rereading without accounting jargon. |
| 24 | CP:519 | Backfill | History import | Describes the operation. |
| 25 | TF:66 | The token is shown only now; MIA keeps only its hash. | Copy this token now. You cannot view it again after leaving this screen. | Gives the required action; preserves U-08. |
| 26 | TF:149 | Scopes | Permissions | Familiar access-control language. |
| 27 | TF:23 | Propose: proposals and sync requests (you approve each change in the panel) | Propose ad changes and request syncs. Each ad change requires your approval in the panel. | Keeps sync requests distinct from ad approvals. |
| 28 | OA:263 | Allow Dynamic Client Registration (RFC 7591) | Allow apps to register themselves (advanced) | Explains DCR; retain the existing password/access warning. |
| 29 | AP:148 | High-risk change: confirm with your password or a TOTP code. | High-risk change: confirm with your password or an authenticator code if two-factor sign-in is enabled. | Explains the acronym and availability. |
| 30 | AP:214 | Run again | Retry approved change | Makes the retry's effect explicit. |
| 31 | AP:270 | Undo action {n} [accessible name] | Propose undo for action {n} | Matches the new-proposal behavior and visible label. |
| 32 | AP:401 | Approve all {n} | Approve and apply these {n} changes | Names execution and the reviewed subset. |
| 33 | SP:642 | Repo read deny list | Files agents cannot access | Leads with the protection provided. |
| 34 | SP:324 | Rotation re-wraps every stored credential with a new key. | Replacing the encryption key updates protection for all saved credentials. Run this command on your server, back up the new key, then restart MIA: | Keeps required steps; removes cryptographic implementation language. |
| 35 | SP:785 | Generation {n}, published {time} | Published snapshot {n} · {time} | Explains the version as a data snapshot. |
| 36 | MAX:34 | AppLovin keeps MAX report data for 45 days only… | MAX reports are available for 45 days. MIA syncs daily and retries missed days while they remain available. Missing days older than 45 days cannot be recovered from AppLovin. | Preserves the source's warning without meta.gaps jargon. |
| 37 | GA:48 | Set the OAuth consent screen… connection stops with invalid_grant. | Set your Google Cloud OAuth consent screen to “In production.” In “Testing,” Google expires the refresh token after 7 days, stopping the connection. Your own app may show an unverified-app warning. No developer token is needed. | Keeps prerequisites; removes the raw error code. |
| 38 | TJ:27 | App ids | App IDs | Consistent acronym capitalization. |
| 39 | U:207 | Unassigned | Needs project assignment | Explains the destination's purpose; update navigation too. |
| 40 | NF:12 | Back to start | Go to projects | Names the authenticated destination. |

Keep the existing “computed by the source” wording (D:272); the inspected description does not expose the literal vendor_computed flag. Do not replace source-reported values with MIA metric claims. Preserve saved-secret restrictions, per-action approval, authentication, and exact provider permission names.

The checkbox cannot establish that a download succeeded (W:304–315); copy changes alone cannot enforce this. The existing key-loss warning (W:287) and separate-backup warning (SP:184–186) must remain. External provider requirements and timings above are preserved from repository copy, not independently verified.

## Key findings

- Highest priority: clarify encryption-key backup, name the actual next setup step, and make approval buttons disclose execution.
- Duplicate optional labels are confirmed by schema titles passing through unchanged and the UI appending '(optional)' again: forms.py:56, SC:289, GA:34. The connection editor repeats the same pattern at CP:182.
- Assignment vocabulary varies across bind, mark, and assign. Standardize visible text and accessible names together.
- Runtime download completion and current external provider policies are unknown; no browser or live provider validation was performed.

## Source keys

Line numbers refer to commit `1ff5e29`.

- Specification: `docs/panel/panel.md`
- ST = `panel/src/setup/steps.ts`
- W = `panel/src/setup/wizard.tsx`
- SC = `panel/src/sources/source-cards.tsx`
- PP = `panel/src/projects/project-page.tsx`
- CV = `panel/src/projects/cv-schemas-editor.tsx`
- SE = `panel/src/projects/sources-editor.tsx`
- CL = `panel/src/connections/connections-list.tsx`
- CP = `panel/src/connections/connection-page.tsx`
- TF = `panel/src/mcp/token-flow.tsx`
- OA = `panel/src/mcp/oauth-section.tsx`
- AP = `panel/src/actions/proposal-page.tsx`
- SP = `panel/src/settings/settings-page.tsx`
- MAX = `backend/mia/connectors/applovin_max/connector.yaml`
- GA = `backend/mia/connectors/google_ads/connector.yaml`
- TJ = `backend/mia/connectors/tenjin/connector.yaml`
- U = `panel/src/unassigned/unassigned-page.tsx`
- NF = `panel/src/routes/not-found.tsx`
- D = `panel/src/data/data-page.tsx`
- forms.py = `backend/mia/panel_api/forms.py`
