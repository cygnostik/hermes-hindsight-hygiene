# Hindsight Hygiene

Keep [Hindsight](https://hindsight.vectorize.io) 2.0 memory banks honest: verify bank
isolation across profiles, correct stale facts behind a protected deny-list, and add a
cron health gate that stays silent when everything is clean.

![Hindsight Hygiene](docs/media/readme-hero.png)

A community plugin for [Hermes Agent](https://hermes-agent.nousresearch.com/docs).
**0 tools, 0 hooks, 0 middleware, 0 required env vars.** Installing it adds no prompt
tokens and no tool schemas to everyday turns. It registers exactly one thing, the
`hindsight-hygiene` skill (the operational playbook); all work happens in
`scripts/hindsight_hygiene.py`, a Python-stdlib-only CLI that speaks directly to
Hindsight's authenticated REST API. That makes it immune to `hindsight-client` version
drift, safe to run from cron, and dry-run by default: nothing writes without `--apply`.

## What you can do

| Subcommand | Purpose |
| --- | --- |
| `align` | Verify bank isolation across profiles (distinct `bank_id`, empty `additional_banks`), align Hindsight 2.0 local defaults (`mirror_builtin_memory`, `recall_types: "observation"`, `retain_cron/kanban/bot_turns: false`), and migrate dead pre-2.0 `bank_mission` / `bank_retain_mission` keys into server bank config via REST `PATCH`. `--enable-dedup-prune` optionally sets decision-model dedup/prune flags. |
| `seed-builtin` | Explicit one-time backfill of existing `MEMORY.md` / `USER.md` `§`-entries into the profile's own bank, tagged `builtin-memory`. Zero local hash/checksum files; Plugin 2.0's `mirror_builtin_memory` covers live writes. |
| `audit` | Bounded, read-only inventory of curatable `world`/`experience` items (paginated 200/page), classified against the protected deny-list into `candidate` vs `protected`, written as a review manifest. |
| `invalidate` | Manifest-driven reversible `PATCH` to `state='invalidated'` with a recorded reason. Deny-list guardrails are re-checked at apply time; 404s are treated as consolidation churn. Writes a result manifest for revert. |
| `revert` | Reverse an invalidate manifest (`state='valid'`). |
| `supersede` | Retain one explicit dated superseding-truth correction ("what memory claimed, what is true now, why"), optionally invalidating the stale claim id in the same pass. |
| `cron-check` | Silent-by-default pre-check for `hermes cron create --script`: YAML validation, Hindsight JSON health, and `MEMORY.md` above 75% capacity. Prints only `{"wakeAgent": false}` when healthy, so a clean check spends zero tokens. |

## Proof

The screenshots below are real CLI stdout, captured against a local in-process mock of
the Hindsight REST API with synthetic fixture data (profiles `default`, `alpha`, `beta`;
banks `bank-default`, `bank-alpha`, `bank-beta`). No live service, credentials, or
personal data are involved. Full outputs live in [`docs/demo/`](docs/demo/README.md) and
regenerate with `python3 scripts/make_demo_outputs.py`.

### Bank isolation and 2.0 defaults

![align --dry-run: isolation ok across three profiles, 2.0 defaults proposed, zero writes](docs/media/screenshot-isolation.png)

`isolation.ok` is `true` across every profile, the 2.0 defaults are proposed per
profile, and the dry run writes nothing.

### The protected boundary guard

![invalidate --dry-run: five records guarded by the deny-list, four candidates skipped](docs/media/screenshot-guard.png)

Boundary records ("no X was performed"), decisions, incidents, standing instructions,
and prior corrections are guarded from invalidation. Guardrails are checked again at
apply time, not just at audit time, and candidates are skipped until `--apply`.

### Dated corrections and the silent gate

![supersede --apply retaining a dated correction, and cron-check printing wakeAgent false](docs/media/screenshot-correction-and-gate.png)

A superseding correction records what memory claimed, what is true now, and why, then
invalidates the stale claim in the same pass. The cron gate stays silent when healthy
and wakes the agent only when `MEMORY.md` passes 75% capacity.

## Install

Marketplace listing: **pending.** This plugin is an independent community project; the
catalog submission is in progress and `hermes plugins install hindsight-hygiene`
will work once merged. Until then, install directly from GitHub:

```sh
hermes plugins install https://github.com/cygnostik/hermes-hindsight-hygiene --enable
```

Then restart Hermes (or rescan plugins). The skill appears as
`hindsight-hygiene:hindsight-hygiene` in `skills_list`, and the plugin registers no
tools, hooks, or middleware.

## First run

```sh
# From the installed plugin directory (or a checkout):
python3 scripts/hindsight_hygiene.py align --dry-run
```

Visible success: a JSON report listing every profile with its bank and mode, the
proposed 2.0 default actions, and `"isolation": {"ok": true, "problems": []}`. A dry
run writes nothing. Review the report, then rerun with `--apply` to make the proposed
changes.

Recommended next steps:

```sh
python3 scripts/hindsight_hygiene.py seed-builtin --profile myprofile --dry-run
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

## Credentials and network behavior

The CLI reads `HINDSIGHT_API_KEY` via Hermes' scoped secrets
(`agent.secret_scope.get_secret`) when running inside a Hermes runtime, and falls back
to the plain `HINDSIGHT_API_KEY` environment variable standalone. It never reads other
profiles' credential stores. A profile's own `hindsight/config.json` `apiKey` value,
when present, takes precedence for that profile.

A `hindsight/config.json` that omits `mode` is treated as `"cloud"` when `bank_id` is
present (matching Hindsight Plugin 2.0's default). `mode: "local"` targets
`http://localhost:8888` and needs no API key.

The CLI talks only to the Hindsight REST endpoint configured for the profile (the cloud
API or local loopback). It makes no other network calls and collects nothing.

## Safety model

- **Dry-run by default.** Every mutating subcommand requires `--apply`.
- **Curatable types only.** `audit`/`invalidate` refuse the `observation` layer; it is
  server-derived, non-curatable, and regenerates. `delete_document` is never used.
- **Protected deny-list.** Boundary records, decisions, incidents, result-bearing test
  records, handoffs, standing instructions, and prior corrections are guarded from
  invalidation, checked again at apply time rather than only at audit time.
- **Reversible.** Invalidation is a `state` PATCH, not a deletion; every applied run
  writes a result manifest that `revert` consumes.
- **No hash sidecars.** Live sync is Plugin 2.0's `mirror_builtin_memory`; backfill is
  the explicit `seed-builtin`; health is capacity/YAML/JSON checking. No local SHA files.

## Platform and version support

- Hermes Agent `>= 0.23.2` (manifest `requires_hermes`).
- Python 3.9 or newer; no third-party Python dependencies.
- The CLI is stdlib-only and portable by construction; the test suite has been exercised
  on macOS (Python 3.9.6 and 3.14.9).

## Limitations

- The `observation` layer is never curatable by this tool, by design.
- REST behavior is verified against a local mock server in the test suite; live
  Hindsight cloud calls are exercised as part of release verification, not in CI.
- The plugin performs no live `MEMORY.md` sync; Hindsight Plugin 2.0's
  `mirror_builtin_memory` owns that job. This tool's `seed-builtin` is the explicit,
  one-time backfill.

## Update, disable, uninstall

```sh
hermes plugins list                      # confirm it is installed
hermes plugins update hindsight-hygiene  # pull a newer release
hermes plugins disable hindsight-hygiene # keep files, stop registering the skill
hermes plugins remove hindsight-hygiene  # uninstall
```

The plugin stores no state of its own outside Hermes' plugin records. Manifests written
by `audit`/`invalidate` land wherever you run the CLI and are plain JSON you can delete.

## Troubleshooting

- **401 / unauthorized:** set `HINDSIGHT_API_KEY` (Hermes scoped secret or environment),
  or put `apiKey` in the profile's `hindsight/config.json`.
- **`mode` reported as `cloud` unexpectedly:** a `hindsight/config.json` without `mode`
  is treated as cloud whenever `bank_id` is present; set `"mode": "local"` for a local
  server.
- **`invalidate` reports a 404 on an id:** treated as consolidation churn on the server
  side; the id is skipped, not failed.

## Development

```sh
python3 -m pytest tests/ -v          # stdlib + pytest only; local mock REST server
hermes plugins validate . --json     # manifest + capability + security-scan gate
python3 scripts/make_demo_outputs.py # regenerate docs/demo/ stdout captures
node media/render_media.mjs          # regenerate docs/media/ launch artwork
```

The test suite spins up a local mock Hindsight REST server (no network, no credentials)
and exercises every subcommand, error paths, deny-list guards, reversible
invalidate/revert, and a repo-wide neutral-defaults scan. Launch artwork is generated
from the same demo outputs by the compositor in [`media/`](media/README.md); nothing is
hand-edited.

## License

MIT. See [LICENSE](LICENSE). Bundled fonts are SIL OFL 1.1; see
[`media/NOTICE.md`](media/NOTICE.md).
