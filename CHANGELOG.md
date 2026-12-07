# Changelog

## 1.0.0

Initial release.

- Hindsight 2.0 hygiene playbook skill (`hindsight-hygiene`) and the stdlib-only
  `hindsight_hygiene.py` REST CLI: `align`, `seed-builtin`, `audit`, `invalidate`,
  `revert`, `supersede`, `cron-check`.
- Dry-run by default; every mutating subcommand requires `--apply`.
- Protected deny-list guardrails re-checked at apply time; invalidation is a reversible
  state PATCH, never a deletion.
- Silent-by-default cron health gate: `{"wakeAgent": false}` when healthy.
- 0 tools, 0 hooks, 0 middleware, 0 required env vars; no prompt-token cost.
- pytest suite with a local mock REST server; synthetic demo outputs in `docs/demo/`;
  reproducible launch artwork generator in `media/`.
