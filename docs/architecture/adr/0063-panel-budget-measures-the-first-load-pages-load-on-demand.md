# ADR-0063: The panel budget measures the first load; pages load on demand

> Last updated: 2026-12-23 — P24.11 (built as decided); 2026-12-23 — P24.07 (built as decided); 2026-12-23 — P24.10 (built as decided); 2026-12-23 — P24.17 review (fails closed on no JavaScript, symlinked call); 2026-12-23 — P24.17 · Status: Accepted (owner decision 2026-12-23: KR46 option 1 for KR46, KR47 and KR48) · Source: P24.17 ([spec](../../product/public-readiness-panel-readme-tasks.md#p2417)), blueprint §17, [performance](../../operations/performance.md) · Touches U-06 (one container, one static handler)

## Context
- The blueprint (§17) and [performance](../../operations/performance.md) set "Panel first load < 300 KB JS (gzip)". `panel/scripts/bundle-budget.mjs` (P2.10) summed every JavaScript file of `panel/dist/`, which was the same number while the panel was one bundle.
- That bundle reached 299.95 KB, and P24.10, P24.07 and P24.11 each stopped on it (decisions KR46, KR47, KR48); P24.02, P24.05 and P24.08 add more pages. The target names the first load, not every page the panel has.

## Decision
- **Pages load on demand.** `panel/src/router.tsx` keeps the shell, sign-in, Home (and the Projects list, which is Home's page until P24.02) and the not-found page in the entry chunk. Every other page is a lazy route component (`lazyRouteComponent` of TanStack Router through `panel/src/shell/lazy-page.ts`), one chunk per area: actions (`actions/pages.ts`), activity, connections with the unassigned list and the OAuth return (`connections/pages.ts`), data, projects, settings (`settings/pages.ts`), the setup wizard, agents, and the one-time human pages (`human-pages.ts`). Route paths, search parsing and guards do not change.
- **States.** While a chunk loads, the page area shows the shared loading state (`LoadingState`: `aria-busy`, nothing for 300 ms, then a skeleton; no blank flash on a warm cache). A chunk that fails to load, for example a tab left open across an upgrade that asks for a file name the new build no longer has, shows the shared error state with a Reload action inside the shell (`panel/src/shell/page-states.tsx`); the router's own reload-once on a missing module is not used, so the reader always sees why. Any other render error keeps the router's error component.
- **The budget reads the build manifest.** `vite.config.ts` writes `dist/.vite/manifest.json`. `bundle-budget.mjs` reports two gzip numbers: the **first load**, the entry chunk plus every chunk it reaches through static imports, each counted once and never a dynamic import, under **300 KB**; and **all chunks together**, every JavaScript file of the build, under **450 KB**, so a lazy chunk never hides unbounded weight. It fails on a missing manifest, a manifest without an entry, an entry or import it cannot find, an entry that is not JavaScript (`.js`, `.mjs` and `.cjs` count), a build with no JavaScript, or either limit, so it never passes a build it measured as empty; it runs the same when called through a symlinked path. The 300 KB limit does not move.
- **Serving.** Chunks are served from the same origin by the same static handler (`backend/mia/panel_api/spa.py`) with the same headers as the entry file (`assets/` is `immutable`); a missing file under `assets/` is a 404, never `index.html`, so a stale tab gets a clean chunk error. The manifest holds only build file names and source module paths of the public repository; it lands at `panel/dist/.vite/manifest.json` (`/app/panel/.vite/manifest.json` in the image) and is served like any other build file.

## Alternatives
- **Raise the limit or count only the entry file:** rejected by the owner; the blueprint target stays, and an entry-only count would let its static imports grow unseen.
- **Replace libraries or cut pages to fit one bundle:** rejected (KR46 option 1); `cmdk` stays in P24.08's plan.
- **Split by vendor package instead of by route:** does not reduce what the first screen downloads.

## Consequences
- Opening a page the first time fetches its area chunk; the router preloads it while it matches the route, so a warm cache shows no loading state.
- The total grows a little from the split (shared helpers land in their own chunks); the 450 KB cap bounds it.
- A new page joins an area chunk or gets its own lazy import in `router.tsx`; `panel/src/router.test.tsx` fails until the route has a render case.
- P24.10 (KR46) was built as decided: its Open requests section lives in the Connections chunk that `lazyPage` loads on demand, with the 300 KB first-load limit unchanged (first load 210.1 KB, all chunks 333.6 KB of 450 KB).
- P24.07 (KR47) was built as decided: the phone-ready human pages stay in the on-demand human-pages chunk that `lazyPage` loads, with no library replaced and the 300 KB first-load limit unchanged (first load 210.1 KB, all chunks 337.2 KB of 450 KB).
- P24.11 (KR48) was built as decided: the agent-first `/setup` step stays in the on-demand setup chunk that `lazyPage` loads, with no library replaced, the modulepreload polyfill kept and the 300 KB first-load limit unchanged (first load 210.6 KB, all chunks 338.4 KB of 450 KB).

## Enforcement
- `panel/scripts/bundle-budget.test.mjs` (vitest, fixture manifests): a static chain summed once per chunk, also when two chunks import the same third; a dynamic import outside the first load but inside the total; a first load at the limit and a total at the cap fail; a missing manifest, no entry, a missing entry or import and a CSS-only entry fail with a message; an `.mjs` entry is counted; a run through a symlinked path still reports (P24.17 review).
- `panel/src/router.test.tsx`: only the shell, sign-in and Home routes are eager; every route of the tree renders its page after its chunk loads. `panel/src/router-chunk-error.test.tsx`: a rejected chunk import shows the error state with Reload inside the shell.
- `backend/tests/unit/test_panel_api.py`: a chunk has the entry's headers; a stale chunk name is a 404, not the shell.
- `pnpm -C panel budget` in the panel steps of `verify:task` and `verify:batch` prints both numbers.
