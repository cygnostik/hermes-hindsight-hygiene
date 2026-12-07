# Hindsight Hygiene installed

This plugin registered **no tools, hooks, or middleware** — your prompt is unchanged.

What you got:

- **Skill** `hindsight-hygiene` — the Hindsight 2.0 bank-hygiene playbook. Your agent
  loads it with `skill_view("hindsight-hygiene:hindsight-hygiene")` when an audit,
  alignment, or cleanup task comes up.
- **CLI** `scripts/hindsight_hygiene.py` (in the plugin directory) — stdlib-only,
  dry-run by default:

  ```sh
  python3 scripts/hindsight_hygiene.py align --dry-run      # isolation + 2.0 defaults
  python3 scripts/hindsight_hygiene.py cron-check           # silent health gate
  ```

Recommended first run: `align --dry-run` against your Hermes home, review the report,
then `--apply` if the proposed changes look right.

Optional: wire the silent health gate into cron so capacity and reachability problems
surface without spending tokens when everything is clean:

```sh
hermes cron create --script "python3 <plugin-dir>/scripts/hindsight_hygiene.py cron-check" ...
```
