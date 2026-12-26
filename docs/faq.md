# FAQ

> Last updated: 2026-12-25 — P25.39 (where the demo's known truths are; the throwaway demo link); 2026-12-23 — P25.05 · Source: [philosophy](product/philosophy.md), [storage](data/storage.md), [open source](product/open-source.md), [ADR-0017](architecture/adr/0017-agpl-plus-cla.md), [demo story](research/public-readiness-2026-12/demo-story.md)

The project site's FAQ links here; each answer lives on this page once.

## Does MIA calculate ROAS, LTV or churn?

No. Your agent does, from the numbers each source reported, and it can show you the SQL. Values a source computed itself, such as an MMP's LTV, are kept and labelled as the vendor's. [Why](product/philosophy.md).

## How far back does the history go?

Two different things. The data goes back as far as each source's API allows; the first sync pulls the newest days first, then works back ([limits per source](connectors/README.md)). The history "as of" a past day covers the days MIA recorded: MIA knows what a source said on a given day only if it pulled that day. Older rows arrive as the source reports them now.

## An ad network reports more installs than the store. Why do they differ?

They count different things: a network counts the installs it attributes to its ads under its own rules and windows, a store counts downloads. MIA keeps both as each source reported them, with when they were pulled, so your agent can put them side by side and explain the gap. It never picks one as right.

## Can my company run it internally without publishing anything?

Yes. Running MIA for your own team publishes nothing to the world. If you modify MIA, section 13 of the licence asks you to offer the source of your modified version to everyone who uses it over a network, your own staff included; running an unmodified MIA asks nothing of you. Your agent and your scripts talk to MIA over HTTP and keep their own licence. The terms are in the [licence](../LICENSE) (AGPL-3.0-only); this answer is not legal advice.

## Why do contributors sign a CLA?

So that BubiApps can also offer MIA under a commercial licence later, for example a hosted or team edition ([ADR-0017](architecture/adr/0017-agpl-plus-cla.md)). Every version released under the [licence](../LICENSE) stays available under it.

## What is in the demo data?

Three fictional apps (Cedar Ritual, Saffron Ladder and Mossy Riddle) on iOS and Android, with a year of synthetic ad, store, subscription and analytics data, one sample repository and a few memory notes. Each demo question has a cause planted in the data and written down, so you can check your agent's answer. The wording of the answer changes from run to run. Try it in the [throwaway container](quickstart.md#throwaway-demo-today).

The planted causes are in the known truths file `/data/exports/demo-known-truths.json` inside the container, written by the demo generator and never computed by MIA. Read it on the Docker host (in the throwaway container, use its name `mia-demo` in place of `mia`):

```bash
docker exec mia cat /data/exports/demo-known-truths.json
```

After a demo load, your agent's `setup_status` names the same file (`demo_known_truths`).

## Does it work without an agent?

The panel shows your connections, data freshness, activity and approvals, but MIA has no dashboards or reports. Questions are answered by the agent you connect ([what to ask](questions.md)).

## Is this related to other projects called MIA?

No. Here MIA stands for Mobile Intelligence Agent, a data layer for mobile apps.
