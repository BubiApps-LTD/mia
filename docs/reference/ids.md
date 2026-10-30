# ID conventions

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §0.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Prefix | Meaning | Example |
|---|---|---|
| `U-xx` | Product invariant | U-01 |
| `S-xx` | Security invariant | S-02 |
| `T-xx` | Technical invariant | T-03 |
| `V-xx` | Data invariant (retention, versioning, time, money) | V-02 |
| `D-xx` | Decision (each one is an ADR seed) | D-07 |
| `J-xx` | User journey; end-to-end acceptance flow | J-04 |
| `Q-xx` | Core question (a question that must be answerable with MIA data) | Q-03 |
| `C-xx` | Data source (connector) | C-04 |
| `SP-xx` | Spike: an assumption that must be verified before implementation | SP-05 |
| `M-xx` | Manual task (external authorization or work the product owner will do) | M-03 |
| `R-xx` | Risk | R-02 |
| `P0…P12` | Phase | P4 |

## Tracking IDs (setup, 2026-10-30)

- `TODO.md` writes manual tasks without the hyphen (`M04` for blueprint `M-04`) because the workflow tooling parses `M\d+`; M14–M16 were added at setup.
- Tasks are `P<n>.<nn>` (e.g. `P3.04`); manual verification rows are `MV-<nn>`; product decision questions raised during a chain are `KR<n>`.
- ADRs are `docs/architecture/adr/NNNN-slug.md`; ADR-0001…0023 correspond to D-01…D-23, ADR-0024 records the blueprint-system setup.
