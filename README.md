# Hindsight Hygiene

A community-tier [Hermes Agent](https://hermes-agent.nousresearch.com/docs) plugin for
operational hygiene of [Hindsight](https://hindsight.vectorize.io) 2.0 memory banks:
bank-isolation verification, 2.0 defaults alignment, safe curation of curatable facts,
and a silent cron health gate.

**0 tools · 0 hooks · 0 middleware · 0 required env vars.** Installing this plugin adds
no prompt tokens and no tool schemas to everyday agent turns. It registers exactly one
thing: the `hindsight-hygiene` skill (the operational playbook). All work happens in
`scripts/hindsight_hygiene.py`, a self-contained **Python-stdlib-only** CLI that speaks
directly to Hindsight's authenticated REST API — immune to `hindsight-client` version
drift, and safe to run from cron.

## What it does

| Subcommand | Purpose |
| --- | --- |
| `align` | Verify bank isolation across profiles (distinct `bank_id`, empty `additional_banks`), align Hindsight 2.0 local defaults (`mirror_builtin_memory`, `recall_types: "observation"`, `retain_cron/kanban/bot_turns: false`), and migrate dead pre-2.0 `bank_mission` / `bank_retain_mission` keys into server bank config via REST `PATCH`. `--enable-dedup-prune` optionally sets decision-model dedup/prune flags. |
| `seed-builtin` | Explicit one-time backfill of existing `MEMORY.md` / `USER.md` `§`-entries into the profile's own bank, tagged `builtin-memory`. Zero local hash/checksum files — Plugin 2.0's `mirror_builtin_memory` covers live writes. |
| `audit` | Bounded, read-only inventory of curatable `world`/`experience` items (paginated 200/page), classified against the protected deny-list into `candidate` vs `protected`, written as a review manifest. |
| `invalidate` | Manifest-driven reversible `PATCH` to `state='invalidated'` with a recorded reason. Deny-list guardrails re-checked at apply time; 404s treated as consolidation churn. Writes a result manifest for revert. |
| `revert` | Reverse an invalidate manifest (`state='valid'`). |
| `supersede` | Retain one explicit dated superseding-truth correction ("what memory claimed, what is true now, why"), optionally invalidating the stale claim id in the same pass. |
| `cron-check` | Silent-by-default pre-check for `hermes cron create --script`: YAML validation, Hindsight JSON health, and `MEMORY.md` >75% capacity. Prints only `{"wakeAgent": false}` when healthy — zero tokens when clean. |

## Install

```sh
hermes plugins install /path/to/hermes-hindsight-hygiene
```

Then restart Hermes (or rescan plugins). The skill appears as
`hindsight-hygiene:hindsight-hygiene` in `skills_list`.

## Use the CLI

```sh
# Dry-run everywhere first. Nothing writes without --apply.
python3 scripts/hindsight_hygiene.py align --dry-run
python3 scripts/hindsight_hygiene.py align --apply

python3 scripts/hindsight_hygiene.py seed-builtin --profile myprofile --dry-run
python3 scripts/hindsight_hygiene.py seed-builtin --profile myprofile --apply

python3 scripts/hindsight_hygiene.py audit --profile myprofile --out audit-manifest.json
python3 scripts/hindsight_hygiene.py invalidate --manifest audit-manifest.json --dry-run
python3 scripts/hindsight_hygiene.py invalidate --manifest audit-manifest.json --apply \
    --reason "stale state claims, case 2026-001"
python3 scripts/hindsight_hygiene.py revert --manifest invalidate-result-2026-01-01.json --apply

python3 scripts/hindsight_hygiene.py supersede --profile myprofile \
    --entity "widget service" \
    --old-claim "the widget service runs on port 8000" \
    --new-truth "the widget service runs on port 9100" \
    --why "migrated during the December deploy" \
    --invalidate-id <memory-id> --apply
```

Cron gate (wakes the agent only when something needs attention):

```sh
hermes cron create --script "python3 <plugin-dir>/scripts/hindsight_hygiene.py cron-check" ...
```

### Credential resolution

The CLI reads `HINDSIGHT_API_KEY` via Hermes' scoped secrets
(`agent.secret_scope.get_secret`) when running inside a Hermes runtime, and falls back
to the plain `HINDSIGHT_API_KEY` environment variable standalone. It never reads other
profiles' credential stores. A profile's own `hindsight/config.json` `apiKey` value, when
present, takes precedence for that profile.

A `hindsight/config.json` that omits `mode` is treated as `"cloud"` when `bank_id` is
present (matching Hindsight Plugin 2.0's default). `mode: "local"` targets
`http://localhost:8888` and needs no API key.

## Layout

```
plugin.yaml                      manifest v2 — empty tools/hooks/middleware/env
__init__.py                      registers the bundled skill; nothing else
skills/hindsight-hygiene/        the operational playbook (SKILL.md)
scripts/hindsight_hygiene.py     the stdlib-only CLI (Python 3.9+)
tests/                           pytest suite with a local mock REST server
docs/demo/                       captured CLI output (synthetic fixture data)
```

## Safety model

- **Dry-run by default.** Every mutating subcommand requires `--apply`.
- **Curatable types only.** `audit`/`invalidate` refuse the `observation` layer — it is
  server-derived, non-curatable, and regenerates. `delete_document` is never used.
- **Protected deny-list.** Boundary records ("no X was performed"), decisions,
  incidents, result-bearing test records, handoffs, standing instructions, and prior
  corrections are guarded from invalidation — checked again at apply time, not just at
  audit time.
- **Reversible.** Invalidation is a `state` PATCH, not a deletion; every applied run
  writes a result manifest that `revert` consumes.
- **No hash sidecars.** Live sync is Plugin 2.0's `mirror_builtin_memory`; backfill is
  the explicit `seed-builtin`; health is capacity/YAML/JSON checks. No local SHA files.

## Development

```sh
python3 -m pytest tests/ -v          # stdlib + pytest only
hermes plugins validate . --json     # manifest + capability + security-scan gate
```

The test suite spins up a local mock Hindsight REST server (no network, no
credentials) and exercises every subcommand, error paths, deny-list guards,
reversible invalidate/revert, and a repo-wide neutral-defaults scan.

## License

MIT — see [LICENSE](LICENSE).
