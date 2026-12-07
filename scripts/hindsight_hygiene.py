#!/usr/bin/env python3
"""Hindsight Hygiene — stdlib-only operational CLI for Hindsight 2.0 memory banks.

Speaks directly to Hindsight's authenticated REST API (urllib only), so it is
immune to ``hindsight-client`` version drift. No third-party packages, no local
SHA/hash sidecar files: live writes are Hindsight Plugin 2.0's job
(``mirror_builtin_memory: true``), backfill is an explicit one-time
``seed-builtin``, and health is a capacity/YAML/JSON ``cron-check``.

Credential resolution order (never reads foreign credential stores):
  1. the profile's own ``hindsight/config.json`` (``apiKey`` / ``api_key``),
  2. Hermes' scoped secrets (``agent.secret_scope.get_secret``) when importable,
  3. the ``HINDSIGHT_API_KEY`` environment variable.

A ``hindsight/config.json`` that omits ``mode`` is treated as ``"cloud"`` when
``bank_id`` is present (Hindsight Plugin 2.0 defaults omitted mode to cloud).

Subcommands:
  align         Verify bank isolation across profiles and align 2.0 defaults;
                migrate dead pre-2.0 mission keys to server bank config.
  seed-builtin  One-time backfill of MEMORY.md/USER.md entries into the bank.
  audit         Read-only, bounded inventory of curatable world/experience facts.
  invalidate    Manifest-driven reversible invalidation (state='invalidated').
  revert        Reverse an invalidate manifest (state='valid').
  supersede     Retain an explicit dated superseding-truth correction.
  cron-check    Silent-by-default health gate for ``hermes cron create --script``.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "1.0.0"

DEFAULT_CLOUD_URL = "https://api.hindsight.vectorize.io"
DEFAULT_LOCAL_URL = "http://localhost:8888"
DEFAULT_TIMEOUT = 10.0
DEFAULT_MEMORY_CAPACITY = 3000
CAPACITY_WARN_FRACTION = 0.75
PAGE_SIZE = 200
DEFAULT_MAX_ITEMS = 1000

CURATABLE_TYPES = ("world", "experience")
NON_CURATABLE_TYPES = ("observation",)

# Hindsight Plugin 2.0 defaults this tool aligns local profile config to.
DEFAULTS_2_0 = {
    "mirror_builtin_memory": True,
    "recall_types": "observation",
    "retain_cron": False,
    "retain_kanban": False,
    "retain_bot_turns": False,
}

# Pre-2.0 local keys that were never sent to the server. Missions live in server
# bank config (retain_mission / observations_mission / reflect_mission).
DEAD_MISSION_KEYS = ("bank_mission", "bank_retain_mission")
MISSION_KEY_MAP = {
    "bank_retain_mission": "retain_mission",
    "bank_mission": "observations_mission",
}

# Protected boundary-record deny-list. Every mutation rule consults this list;
# a match is never invalidated by this tool. Keep these records:
#  - scope/authorization/verification boundaries ("no X was performed")
#  - decisions, sign-offs, handoffs
#  - incidents and postmortems
#  - result-bearing test/verification records
#  - user-pinned facts, standing instructions, corrections
DENYLIST_PATTERNS = [
    r"\bno\s+[\w][\w\s/-]{0,40}?\s+was\s+performed\b",
    r"\b(?:nothing|no\s+changes?)\s+(?:was|were)\s+(?:performed|applied|made|done)\b",
    r"\bnever\s+(?:performed|ran|run|executed|modified|deleted)\b",
    r"\bnot\s+(?:yet\s+)?(?:performed|applied|executed|run)\b",
    r"\b(?:decision|decided|approved|rejected|sign[- ]?off|signed off)\b",
    r"\b(?:incident|outage|postmortem|post-mortem|breach|regression)\b",
    r"\b\d+\s+(?:tests?\s+)?(?:passed|failed)\b",
    r"\b(?:tests?|checks?|validation|verification)\s+(?:passed|failed|complete|green)\b",
    r"\bexit\s*(?:code\s*)?\d+\b",
    r"\b(?:verified|verification)\s+(?:on|at|by)\b",
    r"\b(?:user|owner)\s+(?:said|instructed|pinned|requested|decided|approved)\b",
    r"\bstanding\s+(?:order|directive|instruction|constraint)\b",
    r"\b(?:handoff|hand-off|handover)\b",
    r"\bsupersed(?:es|ed|ing)\b",
    r"\bcorrection\s*[:—-]",
    r"\bdo\s+not\s+(?:delete|remove|invalidate|forget)\b",
    r"\bcore identity\b",
    r"^name\s*:",
    r"\buser[- ]pinned\b",
    r"^(?:prefers?|wants?|likes?)\s",
]
_DENYLIST_RES = [re.compile(p, re.IGNORECASE) for p in DENYLIST_PATTERNS]


class HygieneError(Exception):
    """Operational error: clean message on stderr, exit 2."""


class RestError(HygieneError):
    def __init__(self, status: int, detail: str, url: str):
        self.status = status
        self.detail = detail
        self.url = url
        super().__init__(f"HTTP {status or 'unreachable'} for {url}: {detail[:300]}")


# ── REST client (urllib only) ────────────────────────────────────────────────

def rest_request(method: str, url: str, api_key: str = "", body=None,
                 timeout: float = DEFAULT_TIMEOUT):
    """One authenticated JSON REST call. Returns (status, parsed_json_or_None)."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RestError(exc.code, detail, url)
    except urllib.error.URLError as exc:
        raise RestError(0, str(exc.reason), url)
    except OSError as exc:
        raise RestError(0, str(exc), url)


def api_join(api_url: str, path: str) -> str:
    return api_url.rstrip("/") + path


# ── Profile / config discovery ───────────────────────────────────────────────

def default_home() -> Path:
    env = os.environ.get("HERMES_HOME")
    return Path(env).expanduser() if env else Path.home() / ".hermes"


def resolve_api_key(cfg: dict) -> str:
    """Profile config first, then Hermes scoped secrets, then plain env."""
    val = cfg.get("apiKey") or cfg.get("api_key")
    if isinstance(val, str) and val:
        return val
    try:
        from agent.secret_scope import get_secret  # only importable inside Hermes
        secret = get_secret("HINDSIGHT_API_KEY", "")
        if secret:
            return secret
    except Exception:
        pass  # standalone run, or multiplex scope active: fall through to env
    return os.environ.get("HINDSIGHT_API_KEY", "")


def effective_mode(cfg: dict) -> str:
    """Omitted mode + bank_id means cloud (Hindsight Plugin 2.0 default)."""
    mode = cfg.get("mode")
    if isinstance(mode, str) and mode.strip():
        return mode.strip().lower()
    return "cloud" if cfg.get("bank_id") else "unset"


def effective_api_url(cfg: dict, mode: str) -> str:
    val = cfg.get("api_url") or cfg.get("apiUrl")
    if isinstance(val, str) and val.strip():
        return val.strip()
    env = os.environ.get("HINDSIGHT_API_URL", "")
    if env.strip():
        return env.strip()
    return DEFAULT_LOCAL_URL if mode == "local" else DEFAULT_CLOUD_URL


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HygieneError(f"{path}: invalid JSON: {exc}")
    if not isinstance(data, dict):
        raise HygieneError(f"{path}: expected a JSON object")
    return data


def discover_profiles(home: Path) -> list:
    """[(name, profile_home, hindsight_config_path)] for every profile with a
    hindsight config. The default profile's config sits at <home>/hindsight/."""
    found = []
    direct = home / "hindsight" / "config.json"
    if direct.is_file():
        found.append(("default", home, direct))
    profiles_dir = home / "profiles"
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir(), key=lambda p: p.name):
            cfg = child / "hindsight" / "config.json"
            if child.is_dir() and cfg.is_file():
                found.append((child.name, child, cfg))
    return found


def load_profile(home: Path, name: str):
    for prof_name, prof_home, cfg_path in discover_profiles(home):
        if prof_name == name:
            return prof_name, prof_home, cfg_path, _read_json(cfg_path)
    known = ", ".join(n for n, _, _ in discover_profiles(home)) or "(none)"
    raise HygieneError(f"profile {name!r} has no hindsight/config.json under {home}. "
                       f"Profiles with Hindsight: {known}")


def memory_files(profile_home: Path):
    """[(label, path)] for existing MEMORY.md / USER.md bootstrap files."""
    out = []
    for fname in ("MEMORY.md", "USER.md"):
        for cand in (profile_home / "memories" / fname, profile_home / fname):
            if cand.is_file():
                out.append((fname, cand))
                break
    return out


# ── §-entry parsing (zero hash files) ────────────────────────────────────────

def split_entries(text: str) -> list:
    """Split a bootstrap memory file into entries.

    Canonical format separates entries with a line containing only ``§``.
    Fallback for plain markdown: top-level ``- `` bullets. A file with neither
    is a single entry.
    """
    if re.search(r"(?m)^\s*§\s*$", text):
        parts = re.split(r"(?m)^\s*§\s*$", text)
        return [p.strip() for p in parts if p.strip()]
    bullets = [ln[2:].strip() for ln in text.splitlines() if ln.startswith("- ") and ln[2:].strip()]
    if bullets:
        return bullets
    stripped = text.strip()
    return [stripped] if stripped else []


# ── Deny-list guard ──────────────────────────────────────────────────────────

def denylist_hit(text: str):
    for pattern in _DENYLIST_RES:
        m = pattern.search(text or "")
        if m:
            return pattern.pattern, m.group(0)
    return None


def item_text(item: dict) -> str:
    for key in ("text", "content", "fact"):
        val = item.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def item_type(item: dict) -> str:
    val = item.get("fact_type", item.get("type", ""))
    return val if isinstance(val, str) else ""


# ── align ────────────────────────────────────────────────────────────────────

def cmd_align(args) -> int:
    home = Path(args.home).expanduser()
    profiles = discover_profiles(home)
    if args.profile:
        wanted = set(args.profile)
        profiles = [p for p in profiles if p[0] in wanted]
        missing = wanted - {p[0] for p in profiles}
        if missing:
            raise HygieneError(f"no hindsight config for profile(s): {', '.join(sorted(missing))}")
    if not profiles:
        raise HygieneError(f"no profiles with hindsight/config.json under {home}")

    apply = bool(args.apply)
    report = {"mode": "apply" if apply else "dry-run", "home": str(home),
              "profiles": [], "isolation": {"ok": True, "problems": []}}

    # Isolation: distinct bank_id per profile, empty additional banks.
    bank_owners = {}
    loaded = []
    for name, prof_home, cfg_path in profiles:
        cfg = _read_json(cfg_path)
        loaded.append((name, prof_home, cfg_path, cfg))
        bank = cfg.get("bank_id")
        if bank:
            bank_owners.setdefault(bank, []).append(name)
        for extra_key in ("additional_banks", "recall_additional_banks"):
            extra = cfg.get(extra_key)
            if extra:
                report["isolation"]["ok"] = False
                report["isolation"]["problems"].append(
                    f"{name}: {extra_key} is non-empty ({extra!r}); banks must stay isolated")
    for bank, owners in sorted(bank_owners.items()):
        if len(owners) > 1:
            report["isolation"]["ok"] = False
            report["isolation"]["problems"].append(
                f"bank_id {bank!r} is shared by profiles: {', '.join(owners)}")

    for name, prof_home, cfg_path, cfg in loaded:
        entry = {"profile": name, "config": str(cfg_path), "bank_id": cfg.get("bank_id"),
                 "mode": effective_mode(cfg), "actions": [], "warnings": []}
        if not cfg.get("bank_id"):
            entry["warnings"].append("no bank_id; Hindsight not configured for this profile")
            report["profiles"].append(entry)
            continue

        # 2.0 defaults alignment (local file).
        changed = {}
        for key, want in DEFAULTS_2_0.items():
            if key not in cfg:
                changed[key] = want
                entry["actions"].append(f"set {key}={want!r} (2.0 default)")
            elif cfg[key] != want:
                changed[key] = want
                entry["actions"].append(f"align {key}: {cfg[key]!r} -> {want!r}")

        # Dead pre-2.0 mission keys -> server bank config, then remove locally.
        migrations = []
        for dead in DEAD_MISSION_KEYS:
            if dead in cfg:
                server_key = MISSION_KEY_MAP[dead]
                migrations.append((dead, server_key, cfg[dead]))
                entry["actions"].append(
                    f"migrate dead key {dead!r} -> server bank config {server_key!r}, then remove locally")

        if apply and (changed or migrations):
            new_cfg = dict(cfg)
            new_cfg.update(changed)
            for dead, _, _ in migrations:
                new_cfg.pop(dead, None)
            if migrations:
                _migrate_missions(name, cfg, migrations, args, entry)
            cfg_path.write_text(json.dumps(new_cfg, indent=2) + "\n", encoding="utf-8")
            entry["actions"].append("config.json written")
        elif migrations:
            entry["warnings"].append("mission migration needs --apply (writes config + server PATCH)")

        # Optional dedup/prune (no-ops on cross-encoder cloud recall; decision-model only).
        if args.enable_dedup_prune:
            updates = {"recall_decision_model_dedup": True, "recall_decision_model_prune": True}
            if apply:
                _patch_bank_config(cfg, updates, args, entry,
                                   label="dedup/prune (decision-model rerankers only)")
            else:
                entry["actions"].append(
                    "would PATCH bank config recall_decision_model_dedup/prune=true "
                    "(fires only on decision-model rerankers)")
        report["profiles"].append(entry)

    _emit(report, args)
    if not report["isolation"]["ok"]:
        return 1
    return 0


def _migrate_missions(name: str, cfg: dict, migrations: list, args, entry: dict) -> None:
    updates = {}
    try:
        status, current = rest_request(
            "GET", api_join(effective_api_url(cfg, effective_mode(cfg)),
                            f"/v1/default/banks/{cfg['bank_id']}/config"),
            resolve_api_key(cfg), timeout=args.timeout)
        server_cfg = current.get("config", current) if isinstance(current, dict) else {}
    except RestError as exc:
        entry["warnings"].append(f"bank config GET failed ({exc}); skipping mission migration")
        raise
    for dead, server_key, value in migrations:
        if server_cfg.get(server_key):
            entry["warnings"].append(
                f"server already defines {server_key!r}; dropping local {dead!r} without overwrite")
        else:
            updates[server_key] = value
    if updates:
        _patch_bank_config(cfg, updates, args, entry, label="mission migration")


def _patch_bank_config(cfg: dict, updates: dict, args, entry: dict, label: str) -> None:
    url = api_join(effective_api_url(cfg, effective_mode(cfg)),
                   f"/v1/default/banks/{cfg['bank_id']}/config")
    status, _ = rest_request("PATCH", url, resolve_api_key(cfg), {"updates": updates},
                             timeout=args.timeout)
    if 200 <= status < 300:
        entry["actions"].append(f"PATCH bank config OK ({label}): {sorted(updates)}")
    else:
        entry["warnings"].append(f"PATCH bank config returned {status} ({label})")


# ── seed-builtin ─────────────────────────────────────────────────────────────

def cmd_seed_builtin(args) -> int:
    home = Path(args.home).expanduser()
    name, prof_home, cfg_path, cfg = load_profile(home, args.profile)
    if not cfg.get("bank_id"):
        raise HygieneError(f"profile {name!r} has no bank_id in {cfg_path}")
    files = memory_files(prof_home)
    if not files:
        raise HygieneError(f"no MEMORY.md/USER.md found under {prof_home}")

    plan = []
    for fname, path in files:
        entries = split_entries(path.read_text(encoding="utf-8"))
        for i, entry_text in enumerate(entries):
            plan.append({
                "content": entry_text,
                "tags": ["builtin-memory"],
                "metadata": {"source": fname, "seeded_at": args.date},
                "document_id": f"builtin-seed:{fname}:{i}",
            })

    report = {"mode": "apply" if args.apply else "dry-run", "profile": name,
              "bank_id": cfg["bank_id"], "files": [str(p) for _, p in files],
              "entries": len(plan), "batches": 0, "retained": 0}
    if not args.apply:
        report["sample"] = [str(p["content"])[:120] for p in plan[:5]]
        _emit(report, args)
        return 0

    url = api_join(effective_api_url(cfg, effective_mode(cfg)),
                   f"/v1/default/banks/{cfg['bank_id']}/memories")
    key = resolve_api_key(cfg)
    for start in range(0, len(plan), 100):
        batch = plan[start:start + 100]
        status, _ = rest_request("POST", url, key, {"items": batch}, timeout=args.timeout)
        if not 200 <= status < 300:
            raise HygieneError(f"retain batch at offset {start} returned HTTP {status}")
        report["batches"] += 1
        report["retained"] += len(batch)
    _emit(report, args)
    return 0


# ── audit ────────────────────────────────────────────────────────────────────

def cmd_audit(args) -> int:
    home = Path(args.home).expanduser()
    name, _, _, cfg = load_profile(home, args.profile)
    if not cfg.get("bank_id"):
        raise HygieneError(f"profile {name!r} has no bank_id")
    base = effective_api_url(cfg, effective_mode(cfg))
    key = resolve_api_key(cfg)
    types = [t.strip() for t in args.types.split(",") if t.strip()]
    bad = [t for t in types if t not in CURATABLE_TYPES]
    if bad:
        raise HygieneError(
            f"audit is bounded to curatable types {list(CURATABLE_TYPES)}; refusing {bad}. "
            "The observation layer is server-derived and non-curatable.")

    items = []
    for fact_type in types:
        offset = 0
        while len(items) < args.max_items:
            qs = urllib.parse.urlencode({"type": fact_type, "limit": PAGE_SIZE, "offset": offset})
            status, payload = rest_request(
                "GET", api_join(base, f"/v1/default/banks/{cfg['bank_id']}/memories/list?{qs}"),
                key, timeout=args.timeout)
            if not 200 <= status < 300 or not isinstance(payload, dict):
                raise HygieneError(f"memories/list returned HTTP {status}")
            batch = payload.get("items") or []
            items.extend(batch)
            total = payload.get("total", 0)
            offset += len(batch)
            if not batch or offset >= total:
                break
    items = items[: args.max_items]

    classified = []
    counts = {"protected": 0, "candidate": 0, "skipped_type": 0}
    for item in items:
        ftype = item_type(item)
        text = item_text(item)
        if ftype in NON_CURATABLE_TYPES:
            counts["skipped_type"] += 1
            continue
        hit = denylist_hit(text)
        if hit:
            classification, reason = "protected", f"deny-list: /{hit[0]}/ matched {hit[1]!r}"
            counts["protected"] += 1
        else:
            classification, reason = "candidate", "curatable; no deny-list match"
            counts["candidate"] += 1
        classified.append({"id": item.get("id"), "fact_type": ftype,
                           "mentioned_at": item.get("mentioned_at") or item.get("created_at"),
                           "classification": classification, "reason": reason,
                           "text": text})

    manifest = {"bank_id": cfg["bank_id"], "api_url": base, "profile": name,
                "generated_at": args.date, "max_items": args.max_items,
                "counts": counts, "items": classified}
    if args.out:
        Path(args.out).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        manifest = dict(manifest)  # keep stdout summary free of the full item list
        manifest["items"] = f"written to {args.out}"
    _emit(manifest, args)
    return 0


# ── invalidate / revert ──────────────────────────────────────────────────────

def _load_manifest(path_str: str, require_items: bool = True) -> dict:
    path = Path(path_str)
    if not path.is_file():
        raise HygieneError(f"manifest not found: {path}")
    data = _read_json(path)
    if not data.get("bank_id"):
        raise HygieneError(f"{path}: manifest needs 'bank_id'")
    if require_items and not isinstance(data.get("items"), list):
        raise HygieneError(f"{path}: manifest needs an 'items' list")
    return data


def _state_patch(args, manifest: dict, target_state: str, reason: str,
                 guard_denylist: bool) -> dict:
    base = getattr(args, "api_url", "") or manifest.get("api_url") or DEFAULT_CLOUD_URL
    key = resolve_api_key({})
    url_base = api_join(base, f"/v1/default/banks/{manifest['bank_id']}/memories")
    results = {"applied": [], "guarded": [], "skipped": [], "failed": []}
    for item in manifest["items"]:
        mid = item.get("id")
        text = item.get("text", "")
        ftype = item.get("fact_type", "")
        if not mid:
            results["skipped"].append({"id": None, "why": "missing id"})
            continue
        if ftype and ftype not in CURATABLE_TYPES:
            results["skipped"].append({"id": mid, "why": f"non-curatable type {ftype!r}"})
            continue
        if guard_denylist:
            hit = denylist_hit(text)
            if hit:
                results["guarded"].append({"id": mid, "why": f"deny-list: /{hit[0]}/"})
                continue
        if not args.apply:
            results["skipped"].append({"id": mid, "why": "dry-run"})
            continue
        body = {"state": target_state}
        if target_state == "invalidated":
            body["reason"] = reason
        try:
            status, _ = rest_request("PATCH", f"{url_base}/{mid}", key, body,
                                     timeout=args.timeout)
        except RestError as exc:
            if exc.status == 404:
                results["failed"].append({"id": mid, "why": "404 churn (consolidation retired id)"})
            else:
                results["failed"].append({"id": mid, "why": str(exc)[:200]})
            continue
        if 200 <= status < 300:
            results["applied"].append({"id": mid, "state": target_state})
        else:
            results["failed"].append({"id": mid, "why": f"HTTP {status}"})
    return results


def cmd_invalidate(args) -> int:
    manifest = _load_manifest(args.manifest)
    results = _state_patch(args, manifest, "invalidated", args.reason, guard_denylist=True)
    out = {"mode": "apply" if args.apply else "dry-run", "bank_id": manifest["bank_id"],
           "api_url": manifest.get("api_url"), "action": "invalidate",
           "reason": args.reason, "at": args.date,
           "counts": {k: len(v) for k, v in results.items()}, "results": results}
    if args.apply:
        # Reversible: the applied manifest is the revert input.
        out_path = args.out or f"invalidate-result-{args.date}.json"
        Path(out_path).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        out["result_manifest"] = out_path
    _emit(out, args)
    return 1 if results["failed"] and args.apply else 0


def cmd_revert(args) -> int:
    manifest = _load_manifest(args.manifest, require_items=False)
    source_items = manifest.get("items")
    if source_items is None and isinstance(manifest.get("results"), dict):
        source_items = manifest["results"].get("applied")
    if not source_items:
        raise HygieneError("manifest has neither 'items' nor 'results.applied' to revert")
    revert_manifest = {"bank_id": manifest["bank_id"],
                       "api_url": manifest.get("api_url"),
                       "items": [{"id": i.get("id"), "text": i.get("text", ""),
                                  "fact_type": i.get("fact_type", "")} for i in source_items]}
    results = _state_patch(args, revert_manifest, "valid", "", guard_denylist=False)
    out = {"mode": "apply" if args.apply else "dry-run", "bank_id": manifest["bank_id"],
           "action": "revert", "counts": {k: len(v) for k, v in results.items()},
           "results": results}
    _emit(out, args)
    return 1 if results["failed"] and args.apply else 0


# ── supersede ────────────────────────────────────────────────────────────────

def cmd_supersede(args) -> int:
    home = Path(args.home).expanduser()
    name, _, _, cfg = load_profile(home, args.profile)
    if not cfg.get("bank_id"):
        raise HygieneError(f"profile {name!r} has no bank_id")
    correction = (
        f"{args.date} supersession — entity/scope: {args.entity}. "
        f"Previous claim: {args.old_claim!r}. Current truth: {args.new_truth!r}. "
        f"Why: {args.why}"
    )
    item = {"content": correction,
            "tags": ["superseding-correction"],
            "metadata": {"entity": args.entity, "kind": "supersession", "date": args.date},
            "document_id": f"supersession:{args.entity}:{args.date}"}
    out = {"mode": "apply" if args.apply else "dry-run", "profile": name,
           "bank_id": cfg["bank_id"], "correction": correction,
           "invalidate_id": args.invalidate_id}
    if not args.apply:
        _emit(out, args)
        return 0

    base = effective_api_url(cfg, effective_mode(cfg))
    key = resolve_api_key(cfg)
    status, _ = rest_request("POST", api_join(base, f"/v1/default/banks/{cfg['bank_id']}/memories"),
                             key, {"items": [item]}, timeout=args.timeout)
    if not 200 <= status < 300:
        raise HygieneError(f"retain of superseding correction returned HTTP {status}")
    out["retained"] = True
    if args.invalidate_id:
        m = {"bank_id": cfg["bank_id"], "api_url": base,
             "items": [{"id": args.invalidate_id, "text": args.old_claim, "fact_type": "world"}]}
        results = _state_patch(args, m, "invalidated",
                               f"superseded {args.date}: {args.why}", guard_denylist=True)
        out["invalidate"] = {k: len(v) for k, v in results.items()}
        if results["guarded"]:
            out["invalidate_warning"] = ("old claim matched the protected deny-list; left valid. "
                                         "Review manually before invalidating boundary records.")
    _emit(out, args)
    return 0


# ── cron-check ───────────────────────────────────────────────────────────────

def _yaml_check(path: Path):
    """Return a problem string, or None. PyYAML when importable; structural lint
    otherwise (stdlib-only installs)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"unreadable: {exc}"
    try:
        import yaml  # type: ignore
    except ImportError:
        return _yaml_lint(text)
    try:
        yaml.safe_load(text)
    except Exception as exc:
        return f"invalid YAML: {exc}"
    return None


def _yaml_lint(text: str):
    for lineno, line in enumerate(text.splitlines(), 1):
        if "\t" in line[: len(line) - len(line.lstrip())]:
            return f"line {lineno}: tab indentation (YAML forbids tabs)"
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            continue
        if ":" not in stripped:
            return f"line {lineno}: {stripped[:40]!r} has no 'key:' shape"
        if stripped.count("[") != stripped.count("]") or stripped.count("{") != stripped.count("}"):
            return f"line {lineno}: unbalanced flow collection"
    return None


def cmd_cron_check(args) -> int:
    home = Path(args.home).expanduser()
    profiles = discover_profiles(home)
    if args.profile:
        wanted = set(args.profile)
        profiles = [p for p in profiles if p[0] in wanted]
    reasons = []

    for name, prof_home, cfg_path in profiles:
        # 1. YAML validation (profile config.yaml when present).
        yaml_path = prof_home / "config.yaml"
        if yaml_path.is_file():
            problem = _yaml_check(yaml_path)
            if problem:
                reasons.append(f"{name}: config.yaml {problem}")

        # 2. Hindsight JSON health.
        try:
            cfg = _read_json(cfg_path)
        except HygieneError as exc:
            reasons.append(f"{name}: {exc}")
            continue
        if cfg.get("bank_id"):
            mode = effective_mode(cfg)
            base = effective_api_url(cfg, mode)
            try:
                status, payload = rest_request(
                    "GET", api_join(base, f"/v1/default/banks/{cfg['bank_id']}/stats"),
                    resolve_api_key(cfg), timeout=args.timeout)
                if not (200 <= status < 300):
                    reasons.append(f"{name}: bank GET returned HTTP {status}")
                elif payload is not None and not isinstance(payload, (dict, list)):
                    reasons.append(f"{name}: bank GET returned non-JSON payload")
            except RestError as exc:
                reasons.append(f"{name}: bank GET returned HTTP {exc.status}: {exc.detail[:120]}")

        # 3. MEMORY.md capacity.
        for fname, path in memory_files(prof_home):
            if fname != "MEMORY.md":
                continue
            size = path.stat().st_size
            threshold = int(args.capacity * CAPACITY_WARN_FRACTION)
            if size > threshold:
                pct = round(100.0 * size / args.capacity)
                reasons.append(
                    f"{name}: MEMORY.md at {pct}% capacity ({size}/{args.capacity} bytes); "
                    "back up and graduate project/topic notes out of working memory")

    if reasons:
        for reason in reasons:
            print(f"hindsight-hygiene: {reason}")
        print(json.dumps({"wakeAgent": True, "reasons": reasons}))
    else:
        print(json.dumps({"wakeAgent": False}))
    return 0


# ── output / CLI wiring ──────────────────────────────────────────────────────

def _emit(payload: dict, args) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return
    _print_human(payload)


def _print_human(payload, indent: int = 0) -> None:
    pad = "  " * indent
    for key, value in payload.items():
        if isinstance(value, dict):
            print(f"{pad}{key}:")
            _print_human(value, indent + 1)
        elif isinstance(value, list):
            if value and all(isinstance(v, dict) for v in value):
                print(f"{pad}{key}: [{len(value)} entries]")
                for entry in value[:10]:
                    summary = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in entry.items()
                                        if k in ("id", "profile", "classification", "state",
                                                 "why", "fact_type"))
                    print(f"{pad}  - {summary or json.dumps(entry)[:120]}")
                if len(value) > 10:
                    print(f"{pad}  ... {len(value) - 10} more")
            else:
                print(f"{pad}{key}:")
                for entry in value[:20]:
                    print(f"{pad}  - {entry}")
                if len(value) > 20:
                    print(f"{pad}  ... {len(value) - 20} more")
        else:
            print(f"{pad}{key}: {value}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hindsight_hygiene.py",
        description="Hindsight 2.0 memory-bank hygiene: align, seed, audit, invalidate, "
                    "revert, supersede, cron-check. Stdlib-only; speaks authenticated REST.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, with_profile=False, with_apply=False):
        p.add_argument("--home", default=str(default_home()),
                       help="Hermes home (default: $HERMES_HOME or ~/.hermes)")
        p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
        p.add_argument("--json", action="store_true", help="emit JSON report")
        p.add_argument("--date", default=datetime.date.today().isoformat(),
                       help="date stamped on corrections/manifests (default: today)")
        if with_profile:
            p.add_argument("--profile", required=True, help="profile name (or 'default')")
        if with_apply:
            g = p.add_mutually_exclusive_group()
            g.add_argument("--dry-run", dest="apply", action="store_false", default=False,
                           help="report only (default)")
            g.add_argument("--apply", dest="apply", action="store_true", default=False,
                           help="perform the writes")

    p = sub.add_parser("align", help="verify bank isolation; align Hindsight 2.0 defaults")
    common(p, with_apply=True)
    p.add_argument("--profile", action="append", help="limit to profile(s); repeatable")
    p.add_argument("--enable-dedup-prune", action="store_true",
                   help="also PATCH recall_decision_model_dedup/prune=true "
                        "(decision-model rerankers only; no-op on cross-encoder cloud recall)")
    p.set_defaults(func=cmd_align)

    p = sub.add_parser("seed-builtin", help="one-time backfill of MEMORY.md/USER.md entries")
    common(p, with_profile=True, with_apply=True)
    p.set_defaults(func=cmd_seed_builtin)

    p = sub.add_parser("audit", help="bounded read-only inventory of curatable facts")
    common(p, with_profile=True)
    p.add_argument("--types", default="world,experience",
                   help="comma list; curatable types only (world, experience)")
    p.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS)
    p.add_argument("--out", help="write the full manifest JSON here")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("invalidate", help="manifest-driven reversible invalidation")
    p.add_argument("--manifest", required=True)
    p.add_argument("--reason", default="hindsight-hygiene curation")
    p.add_argument("--api-url", default="", help="override manifest api_url")
    p.add_argument("--out", help="where to write the applied result manifest")
    common(p, with_apply=True)
    p.set_defaults(func=cmd_invalidate)

    p = sub.add_parser("revert", help="reverse an invalidate manifest (state=valid)")
    p.add_argument("--manifest", required=True)
    p.add_argument("--api-url", default="", help="override manifest api_url")
    common(p, with_apply=True)
    p.set_defaults(func=cmd_revert)

    p = sub.add_parser("supersede", help="retain an explicit dated superseding truth")
    common(p, with_profile=True, with_apply=True)
    p.add_argument("--entity", required=True, help="entity/scope the claim is about")
    p.add_argument("--old-claim", required=True)
    p.add_argument("--new-truth", required=True)
    p.add_argument("--why", required=True)
    p.add_argument("--invalidate-id", help="also invalidate this memory id (deny-list guarded)")
    p.set_defaults(func=cmd_supersede)

    p = sub.add_parser("cron-check", help="silent-by-default health gate for cron scripts")
    p.add_argument("--home", default=str(default_home()))
    p.add_argument("--profile", action="append", help="limit to profile(s); repeatable")
    p.add_argument("--timeout", type=float, default=5.0)
    p.add_argument("--capacity", type=int, default=DEFAULT_MEMORY_CAPACITY,
                   help=f"MEMORY.md capacity in bytes (default {DEFAULT_MEMORY_CAPACITY}); "
                        "warns past 75%%")
    p.set_defaults(func=cmd_cron_check, json=True)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except HygieneError as exc:
        print(f"hindsight-hygiene: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
