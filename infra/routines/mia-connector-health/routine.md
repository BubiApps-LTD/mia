---
# Maintainer routine (R-01, P12.02). Installed by install.sh into /home/mahir/routines/routines/mia-connector-health/
# and scheduled by that repo's bin/routine-sync. Local time Europe/Istanbul.
title: MIA connector health (live check)
schedule: 07:30
days: Mon,Thu
enabled: true
workdir: /home/mahir/Documents/mia
provider: claude
instance_id:
runtime_mode: full-access
---
Maintainer live check of the MIA connectors (risk R-01). Recorded fixtures never notice a vendor API change;
this run pulls one short window per connector from the real APIs with the maintainer's own BubiApps
credentials, joins the result with `docs/deprecations.yaml` and opens a maintenance task for every API
version whose shutdown is 60 days away or closer.

Scripts (in the MIA repo, do not edit them in this run):
`/home/mahir/Documents/mia/infra/routines/mia-connector-health/run.sh` and
`/home/mahir/Documents/mia/infra/routines/mia-connector-health/open_maintenance.py`.
Credentials: `~/.config/routines/mia-connector-health.env` (chmod 600, `MIA_*` variables, the names
`mia dev live-check` prints for an unset connector). Never print, copy or commit its values.

STEPS
1. `git -C /home/mahir/Documents/mia fetch origin`. Do not pull, switch branches or change files in that
   checkout; when it is not on `main` or not clean, say so in the report and continue with what is there.
2. Run `bash /home/mahir/Documents/mia/infra/routines/mia-connector-health/run.sh`. It writes
   `~/.local/state/mia-connector-health/<day>.json` and `.md` (also `latest.json`/`latest.md`) and exits
   0 (healthy), 1 (a connector failed or a version in use is past its shutdown) or 2 (the check itself
   could not run: report the last 30 lines of its output and stop).
3. Run `python3 /home/mahir/Documents/mia/infra/routines/mia-connector-health/open_maintenance.py
   ~/.local/state/mia-connector-health/latest.json --repo BubiApps-LTD/mia`. It opens one GitHub issue per
   maintenance item that has none yet (the item key in the body deduplicates, at most 5 per run) and prints
   what it created and what already existed.
4. For every deprecation row with `review_due` true (its vendor notice was last read more than 90 days ago),
   open its `source` URL and read the vendor's current notice. Do not edit `docs/deprecations.yaml` in this
   run; list the rows whose shutdown date changed or that now announce one, with the URL, in the report.
5. For every connector with status `fail`, compare with the previous report in
   `~/.local/state/mia-connector-health/` (if any): new failure or repeated failure.

LIMITS
- Never write to an ad account or any source; the live check only reads, and nothing else may call a vendor
  API in this run.
- No commits, pushes, branches or file edits in the MIA repo. GitHub: only the issues `open_maintenance.py`
  creates; never close, edit or comment on issues.
- Never paste a credential, token, key file content or personal data into the report or an issue. The
  report files are already redacted; quote them, do not enrich them.

REPORT (last message, English, short)
- One line per connector that is not `ok` (status, error kind, new or repeated), then the count of `ok`
  and `not_configured` connectors.
- Maintenance issues created / already open (number and title).
- Vendor notices with a changed or new shutdown date (step 4).
- The path of the Markdown report.
