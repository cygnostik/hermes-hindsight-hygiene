# Demo outputs

These files are **real stdout from the shipped CLI**, captured against a local
in-process mock of the Hindsight REST API with synthetic fixture data (profiles
`default`, `alpha`, `beta`; banks `bank-default`, `bank-alpha`, `bank-beta`). No
live service, credentials, or personal data are involved. Paths in the outputs
are relative (`hermes-home/...`) so they are safe to publish as screenshots or
copy for documentation.

Regenerate with:

```sh
python3 scripts/make_demo_outputs.py
```

(The mock's ephemeral `127.0.0.1:<port>` values change between runs; everything
else is deterministic — the demo date is pinned to `2026-03-01`.)

| File | What it shows |
| --- | --- |
| `01-align-dry-run.txt` | Isolation OK; 2.0 defaults proposed for three profiles; dead pre-2.0 mission keys flagged for migration; omitted `mode` correctly reported as `cloud`. |
| `02-align-apply.txt` | The write pass: `config.json` aligned, mission migration `PATCH` OK. |
| `03-seed-builtin-dry-run.txt` | `§`-entry backfill plan with samples; zero writes. |
| `04-seed-builtin-apply.txt` | One-time `builtin-memory` backfill retained. |
| `05-audit.txt` | Bounded curatable-only inventory: candidates vs protected deny-list matches. |
| `06-invalidate-dry-run.txt` | Guardrails visible before any write. |
| `07-invalidate-apply.txt` | Reversible invalidation: applied ids, guarded protected records, result-manifest path. |
| `08-revert.txt` | `state='valid'` restored from the result manifest. |
| `09-supersede-dry-run.txt` | The explicit dated superseding-truth correction text. |
| `10-supersede-apply.txt` | Correction retained + stale claim invalidated in one pass. |
| `11-cron-check-healthy.txt` | Silent gate: the only line is `{"wakeAgent": false}`. |
| `12-cron-check-attention.txt` | Wake gate for `MEMORY.md` past 75% capacity. |
| `13-help.txt` | CLI help — all subcommands at a glance. |
