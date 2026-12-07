---
name: hindsight-hygiene
description: Use when auditing, aligning or cleaning Hindsight 2.0 memory banks. Verify bank isolation first; curate world/experience facts only, never delete documents.
license: MIT
---

# Hindsight Hygiene

Operational playbook for Hindsight 2.0 memory-bank audits, noise trimming, and claim
curation across one or more Hermes profiles. Content hygiene is never a configuration
change: memory claims, provider/model config, and bank policy are separate surfaces —
say so explicitly in any report and never edit config under a hygiene-only mandate.

The plugin ships `scripts/hindsight_hygiene.py`, a stdlib-only CLI that talks directly
to Hindsight's authenticated REST API. Prefer it over `hindsight-client` in scripts:
client method names vary across versions, the REST endpoints stay stable.

## 1. Verify bank isolation first

1. Read each profile's `<home>/hindsight/config.json` (`<home>` is `$HERMES_HOME`, or
   `~/.hermes`; profiles live under `<home>/profiles/<name>/`, the default profile at
   `<home>` itself). Confirm **distinct `bank_id` per profile** and **empty
   `additional_banks` / `recall_additional_banks`**.
2. Bootstrap files (`memories/MEMORY.md`, `USER.md`) are a separate layer. Identical
   bootstrap content across profiles is cross-contamination to remove, not shared
   memory to preserve.
3. Get each bank's total before planning — treatment for a 100-item bank and a
   100k-item bank differ by orders of magnitude.

`hindsight_hygiene.py align --dry-run` performs these checks across all profiles.

## 2. Know the layer you can touch

- Only `world` / `experience` facts are curatable: PATCH
  `/v1/default/banks/<bank_id>/memories/<id>` with
  `{"state": "invalidated", "reason": ...}`; revert with `{"state": "valid"}`. Both
  directions are audited server-side.
- `observations` are server-derived, non-curatable, and regenerate. **`delete_document`
  cascades irreversibly — never use it for hygiene.**
- Duplicate/noise amplification concentrates in the derived observation layer, which
  curation cannot reach. Hindsight Plugin 2.0 narrows `recall_types` to `observation`
  by default (preventing raw/observation cross-layer twins at recall) and stamps
  `(mentioned: YYYY-MM-DD)` dates.
- `recall_decision_model_dedup` / `recall_decision_model_prune` in bank config only fire
  when the server uses a decision-model reranker; they are no-ops on cross-encoder cloud
  recall, and they remain memory policy (the owner's call), not hygiene.
- Pre-2.0 local `bank_mission` / `bank_retain_mission` keys in `hindsight/config.json`
  were never sent to the server. Missions live in server bank config (`retain_mission`,
  `observations_mission`, `reflect_mission`). `align --apply` migrates them via
  `PATCH /v1/default/banks/<bank_id>/config` with `{"updates": {...}}` — without
  overwriting a mission the server already defines.

## 3. Why stale facts outrank current truth — and the fix

Recall ranking is dominated by semantic/cross-encoder relevance; recency is only a
±10% nudge (server-side `HINDSIGHT_API_RECENCY_ALPHA` default), and undated memories
score neutral. A memory's date records when a claim was captured, not when it stopped
being true. So a stale claim keeps outranking the correction unless you do both:

1. **Invalidate** the superseded curatable STATE claim (even when dated), and
2. **Retain one explicit dated superseding correction** — "what memory claimed, what is
   true now, and why" — so background consolidation refines and replaces the
   non-curatable stale observation derived from it.

`hindsight_hygiene.py supersede --profile P --entity E --old-claim ... --new-truth ...
--why ... --apply` writes that correction (tagged `superseding-correction`, dated) and
optionally invalidates the old claim id in the same pass.

Keep EVENT records, user instructions, correction records, incidents, and
boundary/result records — invalidating those destroys provenance.

## 4. Protected deny-list (never invalidate)

Every mutation rule in the CLI consults this list; respect it in manual review too:

- Scope/authorization/verification boundary records — "No X was performed",
  "nothing was changed", "never executed".
- Decisions, approvals, sign-offs, handoffs.
- Incidents, outages, postmortems, regressions.
- Result-bearing records — "N tests passed", exit codes, "verified on …".
- User-pinned facts, standing directives, corrections, "do not delete" notes.

A review pass that rejects part of your own manifest is the process working, not
failing.

## 5. Working-memory graduation (>75% capacity)

`mirror_builtin_memory: true` (2.0 default) copies new `MEMORY.md` / `USER.md` writes
into the profile's bank tagged `builtin-memory`. Never maintain local SHA checksum
sidecar files for local-to-local tracking — the mirror is the live path, and
`seed-builtin` is the explicit one-time backfill for pre-2.0 entries.

When `MEMORY.md` exceeds ~75% of its capacity:

1. Back up the file (copy with a dated suffix — keep backups, never hard-delete).
2. Graduate project/topic notes out of `MEMORY.md` into project docs or the bank.
3. Keep core identity and standing directives pinned in working memory.

`cron-check` watches this threshold, YAML health, and bank reachability, printing
`{"wakeAgent": false}` (and nothing else) when clean — wire it in with
`hermes cron create --script`.

## 6. Standard procedure

1. `audit --profile P --out manifest.json` — bounded read-only dump (id, fact_type,
   text, classification), paginated 200/page, curatable types only. Classify locally;
   never send private bank content to external services.
2. Review the manifest samples. Filter to `candidate` classifications.
3. `invalidate --manifest manifest.json --dry-run`, then `--apply` with a reason.
   The applied result manifest is the revert input — keep it in the case file.
4. Read back exact states on a sample (`GET .../memories/<id>` returns a plain dict).
   Record applied/reverted counts and rejected-observation counts separately.
5. Consolidation retires ids between dump and apply: treat 404s as churn and re-derive
   surviving ids, not as a reason to stop.
6. `revert --manifest <result>.json --apply` restores `state='valid'` if a review finds
   protected evidence was removed. Log the reversal in the case file.

## Pitfalls

- An omitted `mode` key in `hindsight/config.json` means **cloud** when `bank_id` is
  present (2.0 default). Strict `cfg.get("mode") == "cloud"` checks silently skip valid
  cloud banks. The CLI handles this; copy the habit.
- Inter-agent bot DMs auto-retain into recipient banks within seconds unless
  `retain_bot_turns: false` is active. During an audit, verify the running plugin's
  suppression flags before messaging teammates, and clear self-referential audit
  chatter in a final pass.
- Text-rule classifiers over-match on paths, results, and scope words — often exactly
  the durable pointers to keep. Hand-review matches before applying.
- Sync client wrappers inside `asyncio.run` die with "event loop is already running";
  close any `Hindsight(...)` client in `try/finally` so cron output stays clean.
  The shipped CLI avoids the client entirely.
