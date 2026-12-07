"""Regression suite: every CLI subcommand against a local mock Hindsight REST server.

Run: python3 -m pytest tests/ -v   (stdlib + pytest only; no network, no credentials)
"""
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from conftest import ROOT, cli, write_profile  # noqa: F401  (fixtures: see conftest.py)


# ── helpers ──────────────────────────────────────────────────────────────────

def cfg(home, name):
    path = (home if name == "default" else home / "profiles" / name) / "hindsight" / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))


def stdout_json(out):
    return json.loads(out)


# ── units: mode, §-entries, deny-list, YAML lint ─────────────────────────────

def test_effective_mode_omitted_with_bank_is_cloud():
    assert cli.effective_mode({}) == "unset"
    assert cli.effective_mode({"bank_id": "bank-alpha"}) == "cloud"
    assert cli.effective_mode({"bank_id": "bank-alpha", "mode": "local"}) == "local"
    assert cli.effective_mode({"mode": "  CLOUD "}) == "cloud"


def test_effective_api_url_defaults_and_overrides():
    assert cli.effective_api_url({}, "cloud") == cli.DEFAULT_CLOUD_URL
    assert cli.effective_api_url({}, "local") == cli.DEFAULT_LOCAL_URL
    assert cli.effective_api_url({"apiUrl": "http://127.0.0.1:1234"}, "cloud") == "http://127.0.0.1:1234"


def test_split_entries_section_separator():
    text = "First pinned fact.\n§\nSecond pinned fact.\n§\nThird fact.\n"
    assert cli.split_entries(text) == ["First pinned fact.", "Second pinned fact.", "Third fact."]


def test_split_entries_bullet_and_plain_fallbacks():
    assert cli.split_entries("- alpha\n- beta\n") == ["alpha", "beta"]
    assert cli.split_entries("just one long fact") == ["just one long fact"]
    assert cli.split_entries("") == []


def test_denylist_guards_boundary_and_result_records():
    assert cli.denylist_hit("No migration was performed on 2026-01-02")
    assert cli.denylist_hit("Decision: keep the old provider for now")
    assert cli.denylist_hit("77 tests passed on Python 3.14")
    assert cli.denylist_hit("Handoff: reviewer approved the release")
    assert cli.denylist_hit("Do not delete this boundary record")
    assert cli.denylist_hit("The outage postmortem is filed")
    assert cli.denylist_hit("Core identity: a maintenance assistant")
    assert cli.denylist_hit("Name: Example")
    assert cli.denylist_hit("Prefers concise output")
    assert cli.denylist_hit("user-pinned fact: keep the old provider")


def test_denylist_does_not_block_plain_stale_claims():
    assert cli.denylist_hit("The widget service runs on port 8000") is None
    assert cli.denylist_hit("The build cache lives at /var/tmp/cache") is None
    # Conservative, but not over-broad: a third-party preference state is curatable.
    assert cli.denylist_hit("The team prefers weekly releases") is None


def test_yaml_lint_catches_tabs_and_bad_shapes():
    assert cli._yaml_lint("model: test\n\tscope: bad\n")
    assert cli._yaml_lint("this line has no colon\n")
    assert cli._yaml_lint("key: [unclosed\n")
    assert cli._yaml_lint("model: test\nrecall_budget: mid\n") is None


# ── align ────────────────────────────────────────────────────────────────────

def test_align_dry_run_writes_nothing_and_reports_defaults(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url,
                  extra_cfg={"retain_bot_turns": True, "bank_mission": "observe the project"})
    before = cfg(home, "alpha")

    code, out, err = run_cli(["align", "--home", str(home), "--json"])

    assert code == 0, err
    report = stdout_json(out)
    assert report["mode"] == "dry-run"
    assert report["isolation"]["ok"] is True
    entry = report["profiles"][0]
    actions = " ".join(entry["actions"])
    assert "mirror_builtin_memory=True" in actions
    assert "recall_types='observation'" in actions
    assert "retain_bot_turns: True -> False" in actions
    assert "bank_mission" in actions and "observations_mission" in actions
    assert cfg(home, "alpha") == before
    assert store.calls == [], "dry-run must not touch the REST API"


def test_align_apply_sets_2_0_defaults_and_migrates_dead_keys(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url, mode=None,
                  extra_cfg={"bank_mission": "observe the project",
                             "bank_retain_mission": "retain durable facts",
                             "retain_cron": True, "recall_types": "world"})

    code, out, err = run_cli(["align", "--home", str(home), "--apply", "--json"])

    assert code == 0, err
    report = stdout_json(out)
    assert report["profiles"][0]["mode"] == "cloud", "omitted mode must count as cloud"
    after = cfg(home, "alpha")
    assert after["mirror_builtin_memory"] is True
    assert after["recall_types"] == "observation"
    assert after["retain_cron"] is False
    assert after["retain_kanban"] is False
    assert after["retain_bot_turns"] is False
    assert "bank_mission" not in after and "bank_retain_mission" not in after
    assert after["bank_id"] == "bank-alpha" and after["api_url"] == url
    # Both migrations landed in one PATCH to the server bank config.
    patches = [b for method, path, b in store.calls
               if method == "PATCH" and path.endswith("/config")]
    assert len(patches) == 1
    assert patches[0]["updates"] == {
        "observations_mission": "observe the project",
        "retain_mission": "retain durable facts",
    }
    assert store.banks["bank-alpha"]["config"]["retain_mission"] == "retain durable facts"


def test_align_does_not_overwrite_server_defined_mission(run_cli, home, mock_server, api_env):
    url, store = mock_server
    store.bank("bank-alpha")["config"]["retain_mission"] = "server-truth"
    write_profile(home, "alpha", "bank-alpha", url,
                  extra_cfg={"bank_retain_mission": "stale local value"})

    code, out, err = run_cli(["align", "--home", str(home), "--apply", "--json"])

    assert code == 0, err
    assert store.banks["bank-alpha"]["config"]["retain_mission"] == "server-truth"
    assert "bank_retain_mission" not in cfg(home, "alpha")
    assert any("already defines" in w for w in stdout_json(out)["profiles"][0]["warnings"])
    assert not [b for m, p, b in store.calls if m == "PATCH" and p.endswith("/config")]


def test_align_detects_shared_bank_id(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-shared", url)
    write_profile(home, "beta", "bank-shared", url)

    code, out, err = run_cli(["align", "--home", str(home), "--json"])

    assert code == 1
    report = stdout_json(out)
    assert report["isolation"]["ok"] is False
    assert any("shared by profiles" in p for p in report["isolation"]["problems"])


def test_align_detects_nonempty_additional_banks(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url,
                  extra_cfg={"additional_banks": ["bank-beta"]})

    code, out, _ = run_cli(["align", "--home", str(home), "--json"])

    assert code == 1
    assert any("additional_banks is non-empty" in p
               for p in stdout_json(out)["isolation"]["problems"])


def test_align_enable_dedup_prune_patches_bank_config(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)

    code, out, err = run_cli(["align", "--home", str(home), "--apply",
                              "--enable-dedup-prune", "--json"])

    assert code == 0, err
    assert store.banks["bank-alpha"]["config"]["recall_decision_model_dedup"] is True
    assert store.banks["bank-alpha"]["config"]["recall_decision_model_prune"] is True
    assert any("decision-model" in a for a in stdout_json(out)["profiles"][0]["actions"])


def test_align_dry_run_dedup_prune_does_not_patch(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    run_cli(["align", "--home", str(home), "--enable-dedup-prune", "--json"])
    assert not [c for c in store.calls if c[0] == "PATCH"]


def test_align_unknown_profile_is_an_error(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    code, out, err = run_cli(["align", "--home", str(home), "--profile", "ghost", "--json"])
    assert code == 2
    assert "no hindsight config" in err


def test_align_bad_config_json_is_a_clean_error(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    prof = write_profile(home, "alpha", "bank-alpha", url)
    (prof / "hindsight" / "config.json").write_text("{broken", encoding="utf-8")
    code, out, err = run_cli(["align", "--home", str(home), "--json"])
    assert code == 2
    assert "invalid JSON" in err


# ── seed-builtin ─────────────────────────────────────────────────────────────

def test_seed_builtin_dry_run_reports_entries_without_writes(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url,
                  memory="First pinned fact.\n§\nSecond pinned fact.\n§\nThird fact.\n",
                  user="- Name: Example\n- Prefers concise output\n")

    code, out, err = run_cli(["seed-builtin", "--home", str(home), "--profile", "alpha", "--json"])

    assert code == 0, err
    report = stdout_json(out)
    assert report["mode"] == "dry-run"
    assert report["entries"] == 5   # 3 §-entries + 2 USER.md bullets
    assert report["retained"] == 0
    assert store.calls == []


def test_seed_builtin_apply_posts_tagged_items_with_stable_ids(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url,
                  memory="First pinned fact.\n§\nSecond pinned fact.\n",
                  user="- Name: Example\n")

    code, out, err = run_cli(["seed-builtin", "--home", str(home), "--profile", "alpha",
                              "--apply", "--date", "2026-03-01", "--json"])

    assert code == 0, err
    report = stdout_json(out)
    assert report["entries"] == 3 and report["retained"] == 3
    posts = [b for m, p, b in store.calls if m == "POST" and p.endswith("/memories")]
    assert len(posts) == 1
    items = posts[0]["items"]
    assert {i["document_id"] for i in items} == {
        "builtin-seed:MEMORY.md:0", "builtin-seed:MEMORY.md:1",
        "builtin-seed:USER.md:0",
    }
    assert all(i["tags"] == ["builtin-memory"] for i in items)
    assert all(i["metadata"]["seeded_at"] == "2026-03-01" for i in items)
    assert all("Authorization" not in str(i) and "secret" not in str(i) for i in items)


def test_seed_builtin_missing_profile_errors_cleanly(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    code, out, err = run_cli(["seed-builtin", "--home", str(home), "--profile", "ghost", "--apply"])
    assert code == 2
    assert "no hindsight/config.json" in err


# ── audit ────────────────────────────────────────────────────────────────────

def test_audit_inventory_classifies_and_writes_manifest(run_cli, home, mock_server, api_env, tmp_path):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    store.add_memory("bank-alpha", "The widget service runs on port 8000", "world", mid="m1")
    store.add_memory("bank-alpha", "No migration was performed during the audit", "world", mid="m2")
    store.add_memory("bank-alpha", "The cache directory lives at /var/tmp", "experience", mid="m3")
    store.add_memory("bank-alpha", "derived observation twin", "observation", mid="m4")
    out_path = tmp_path / "audit.json"

    code, out, err = run_cli(["audit", "--home", str(home), "--profile", "alpha",
                              "--out", str(out_path), "--json"])

    assert code == 0, err
    summary = stdout_json(out)
    assert summary["counts"] == {"protected": 1, "candidate": 2, "skipped_type": 0}
    manifest = json.loads(out_path.read_text(encoding="utf-8"))
    assert manifest["bank_id"] == "bank-alpha"
    by_id = {i["id"]: i for i in manifest["items"]}
    assert by_id["m1"]["classification"] == "candidate"
    assert by_id["m2"]["classification"] == "protected"
    assert "m4" not in by_id, "observation layer must never enter the manifest"
    paths = [p for m, p, _ in store.calls if m == "GET" and "/memories/list" in p]
    assert len(paths) == 2   # world + experience only
    assert all("type=observation" not in p for p in paths)
    assert not [m for m, _, _ in store.calls if m == "PATCH"], "audit is read-only"


def test_audit_refuses_noncuratable_types(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    code, out, err = run_cli(["audit", "--home", str(home), "--profile", "alpha",
                              "--types", "world,observation"])
    assert code == 2
    assert "bounded to curatable types" in err


def test_audit_paginates(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    for i in range(250):
        store.add_memory("bank-alpha", f"fact number {i}", "world")
    code, out, err = run_cli(["audit", "--home", str(home), "--profile", "alpha",
                              "--types", "world", "--max-items", "1000", "--json"])
    assert code == 0, err
    assert stdout_json(out)["counts"]["candidate"] == 250
    pages = [p for m, p, _ in store.calls if "/memories/list" in p]
    assert len(pages) >= 2


def test_audit_max_items_bounds_the_walk(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    for i in range(10):
        store.add_memory("bank-alpha", f"fact number {i}", "world")
    code, out, _ = run_cli(["audit", "--home", str(home), "--profile", "alpha",
                            "--types", "world", "--max-items", "3", "--json"])
    assert code == 0
    assert sum(stdout_json(out)["counts"].values()) == 3


# ── invalidate / revert ──────────────────────────────────────────────────────

def _manifest_file(tmp_path, store, bank_id="bank-alpha", api_url="http://example.invalid"):
    store.add_memory(bank_id, "The widget service runs on port 8000", "world", mid="cand-1")
    store.add_memory(bank_id, "No migration was performed on 2026-01-02", "world", mid="guard-1")
    store.add_memory(bank_id, "derived observation twin", "observation", mid="obs-1")
    data = {"bank_id": bank_id, "api_url": api_url, "items": [
        {"id": "cand-1", "text": "The widget service runs on port 8000", "fact_type": "world"},
        {"id": "guard-1", "text": "No migration was performed on 2026-01-02", "fact_type": "world"},
        {"id": "obs-1", "text": "derived observation twin", "fact_type": "observation"},
        {"id": None, "text": "missing id", "fact_type": "world"},
    ]}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_invalidate_dry_run_changes_nothing(run_cli, mock_server, api_env, tmp_path):
    url, store = mock_server
    path = _manifest_file(tmp_path, store, api_url=url)
    code, out, err = run_cli(["invalidate", "--manifest", str(path),
                              "--api-url", url, "--json"])
    assert code == 0, err
    report = stdout_json(out)
    assert report["counts"]["guarded"] == 1
    assert report["counts"]["skipped"] == 3
    assert report["counts"]["applied"] == 0
    assert store.banks["bank-alpha"]["memories"]["cand-1"]["state"] == "valid"
    assert not [m for m, _, _ in store.calls if m == "PATCH"]


def test_invalidate_apply_guards_denylist_and_is_reversible(run_cli, mock_server, api_env, tmp_path):
    url, store = mock_server
    path = _manifest_file(tmp_path, store, api_url=url)
    result_path = tmp_path / "result.json"

    code, out, err = run_cli(["invalidate", "--manifest", str(path), "--api-url", url,
                              "--apply", "--reason", "stale claim, case 2026-001",
                              "--out", str(result_path), "--date", "2026-03-01", "--json"])

    assert code == 0, err
    report = stdout_json(out)
    assert report["counts"] == {"applied": 1, "guarded": 1, "skipped": 2, "failed": 0}
    mem = store.banks["bank-alpha"]["memories"]
    assert mem["cand-1"]["state"] == "invalidated"
    assert mem["cand-1"]["invalidation_reason"] == "stale claim, case 2026-001"
    assert mem["guard-1"]["state"] == "valid", "protected boundary record must stay valid"
    assert mem["obs-1"]["state"] == "valid", "observation layer must never be patched"
    bodies = [b for m, p, b in store.calls if m == "PATCH" and "/memories/" in p]
    assert len(bodies) == 1 and bodies[0]["state"] == "invalidated"

    # revert from the applied result manifest
    code, out, err = run_cli(["revert", "--manifest", str(result_path),
                              "--api-url", url, "--apply", "--json"])
    assert code == 0, err
    assert stdout_json(out)["counts"]["applied"] == 1
    assert store.banks["bank-alpha"]["memories"]["cand-1"]["state"] == "valid"
    revert_bodies = [b for m, p, b in store.calls if m == "PATCH" and b and b.get("state") == "valid"]
    assert len(revert_bodies) == 1


def test_invalidate_404_is_treated_as_churn(run_cli, mock_server, api_env, tmp_path):
    url, store = mock_server
    data = {"bank_id": "bank-alpha", "api_url": url,
            "items": [{"id": "retired-id", "text": "old claim", "fact_type": "world"}]}
    path = tmp_path / "m.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    code, out, err = run_cli(["invalidate", "--manifest", str(path), "--api-url", url,
                              "--apply", "--out", str(tmp_path / "r.json"), "--json"])
    assert code == 1
    failed = stdout_json(out)["results"]["failed"]
    assert len(failed) == 1 and "404 churn" in failed[0]["why"]


def test_invalidate_missing_manifest_errors(run_cli, tmp_path):
    code, out, err = run_cli(["invalidate", "--manifest", str(tmp_path / "nope.json"), "--apply"])
    assert code == 2
    assert "manifest not found" in err


def test_revert_dry_run_does_not_patch(run_cli, mock_server, api_env, tmp_path):
    url, store = mock_server
    path = _manifest_file(tmp_path, store, api_url=url)
    store.banks["bank-alpha"]["memories"]["cand-1"]["state"] = "invalidated"
    code, out, err = run_cli(["revert", "--manifest", str(path), "--api-url", url, "--json"])
    assert code == 0, err
    assert stdout_json(out)["counts"]["applied"] == 0
    assert not [m for m, _, _ in store.calls if m == "PATCH"]


# ── supersede ────────────────────────────────────────────────────────────────

def test_supersede_dry_run_writes_no_retain(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    code, out, err = run_cli(["supersede", "--home", str(home), "--profile", "alpha",
                              "--entity", "widget service",
                              "--old-claim", "the widget service runs on port 8000",
                              "--new-truth", "the widget service runs on port 9100",
                              "--why", "migrated in the December deploy",
                              "--date", "2026-03-01", "--json"])
    assert code == 0, err
    report = stdout_json(out)
    assert report["mode"] == "dry-run"
    assert "2026-03-01 supersession" in report["correction"]
    assert "Current truth" in report["correction"] and "Why:" in report["correction"]
    assert store.calls == []


def test_supersede_apply_retains_dated_correction_and_optionally_invalidates(
        run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    store.add_memory("bank-alpha", "the widget service runs on port 8000", "world", mid="old-1")

    code, out, err = run_cli(["supersede", "--home", str(home), "--profile", "alpha",
                              "--entity", "widget service",
                              "--old-claim", "the widget service runs on port 8000",
                              "--new-truth", "the widget service runs on port 9100",
                              "--why", "migrated in the December deploy",
                              "--date", "2026-03-01", "--invalidate-id", "old-1",
                              "--apply", "--json"])

    assert code == 0, err
    posts = [b for m, p, b in store.calls if m == "POST" and p.endswith("/memories")]
    assert len(posts) == 1
    item = posts[0]["items"][0]
    assert "2026-03-01" in item["content"]
    assert item["tags"] == ["superseding-correction"]
    assert item["metadata"]["kind"] == "supersession"
    assert stdout_json(out)["invalidate"]["applied"] == 1
    assert store.banks["bank-alpha"]["memories"]["old-1"]["state"] == "invalidated"


def test_supersede_invalidate_respects_denylist(run_cli, home, mock_server, api_env):
    url, store = mock_server
    write_profile(home, "alpha", "bank-alpha", url)
    store.add_memory("bank-alpha", "No migration was performed on 2026-01-02", "world", mid="old-1")

    code, out, err = run_cli(["supersede", "--home", str(home), "--profile", "alpha",
                              "--entity", "migration",
                              "--old-claim", "No migration was performed on 2026-01-02",
                              "--new-truth", "the migration completed",
                              "--why", "reviewed evidence", "--invalidate-id", "old-1",
                              "--apply", "--json"])
    assert code == 0, err
    assert stdout_json(out)["invalidate"]["guarded"] == 1
    assert store.banks["bank-alpha"]["memories"]["old-1"]["state"] == "valid"


# ── cron-check ───────────────────────────────────────────────────────────────

def test_cron_check_healthy_is_exactly_silent_gate(run_cli, home, mock_server, api_env):
    url, store = mock_server
    store.bank("bank-alpha")  # bank exists on the server, no memories needed
    write_profile(home, "alpha", "bank-alpha", url, memory="short\n")
    code, out, err = run_cli(["cron-check", "--home", str(home)])
    assert code == 0, err
    assert out == '{"wakeAgent": false}\n'
    assert err == ""
    gets = [p for m, p, _ in store.calls if m == "GET" and p.endswith("/bank-alpha/stats")]
    assert len(gets) == 1


def test_cron_check_no_profiles_is_silent(run_cli, tmp_path):
    code, out, err = run_cli(["cron-check", "--home", str(tmp_path / "empty")])
    assert code == 0
    assert out == '{"wakeAgent": false}\n'


def test_cron_check_wakes_on_memory_capacity(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url, memory="x" * 2500)
    code, out, err = run_cli(["cron-check", "--home", str(home)])
    assert code == 0
    lines = out.strip().splitlines()
    assert "MEMORY.md at 83% capacity" in " ".join(lines)
    gate = json.loads(lines[-1])
    assert gate["wakeAgent"] is True and gate["reasons"]


def test_cron_check_wakes_on_bad_yaml(run_cli, home, mock_server, api_env):
    url, _ = mock_server
    write_profile(home, "alpha", "bank-alpha", url, config_yaml="model: [unclosed\n")
    code, out, err = run_cli(["cron-check", "--home", str(home)])
    assert code == 0
    assert json.loads(out.strip().splitlines()[-1])["wakeAgent"] is True
    assert "config.yaml" in out


def test_cron_check_wakes_on_unreachable_bank(run_cli, home):
    write_profile(home, "alpha", "bank-alpha", "http://127.0.0.1:1", memory="ok\n")
    code, out, err = run_cli(["cron-check", "--home", str(home), "--timeout", "1"])
    assert code == 0
    gate = json.loads(out.strip().splitlines()[-1])
    assert gate["wakeAgent"] is True
    assert any("bank GET returned HTTP 0" in r or "Connection refused" in r
               for r in gate["reasons"])


def test_cron_check_wakes_on_invalid_hindsight_json(run_cli, home, mock_server):
    url, _ = mock_server
    prof = write_profile(home, "alpha", "bank-alpha", url)
    (prof / "hindsight" / "config.json").write_text("{bad", encoding="utf-8")
    code, out, err = run_cli(["cron-check", "--home", str(home)])
    assert code == 0
    assert json.loads(out.strip().splitlines()[-1])["wakeAgent"] is True


def test_cron_check_bank_error_status_wakes(run_cli, home, api_env):
    # A bank named in config but unknown to the server -> HTTP 404 -> wake.
    from conftest import MockHandler, MockStore
    from http.server import ThreadingHTTPServer
    import threading
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    httpd.store = MockStore()
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}"
        write_profile(home, "alpha", "bank-missing", url)
        code, out, err = run_cli(["cron-check", "--home", str(home)])
        assert code == 0
        assert "HTTP 404" in out
        assert json.loads(out.strip().splitlines()[-1])["wakeAgent"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=5)


# ── credentials ──────────────────────────────────────────────────────────────

def test_secret_resolution_env_fallback_standalone(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_API_KEY", "from-env")
    assert cli.resolve_api_key({}) == "from-env"


def test_secret_resolution_prefers_profile_own_config(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_API_KEY", "from-env")
    assert cli.resolve_api_key({"apiKey": "profile-key"}) == "profile-key"


def test_secret_resolution_uses_hermes_scoped_secret(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_API_KEY", "from-env")
    fake = types.ModuleType("agent.secret_scope")
    fake.get_secret = lambda name, default=None: "scoped-secret" if name == "HINDSIGHT_API_KEY" else default
    agent_pkg = types.ModuleType("agent")
    monkeypatch.setitem(sys.modules, "agent", agent_pkg)
    monkeypatch.setitem(sys.modules, "agent.secret_scope", fake)
    assert cli.resolve_api_key({}) == "scoped-secret"


def test_secret_resolution_falls_back_when_scope_fails_closed(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_API_KEY", "from-env")
    fake = types.ModuleType("agent.secret_scope")

    def boom(name, default=None):
        raise RuntimeError("no profile secret scope active")
    fake.get_secret = boom
    monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
    monkeypatch.setitem(sys.modules, "agent.secret_scope", fake)
    assert cli.resolve_api_key({}) == "from-env", "must never read foreign credential stores"


def test_mock_server_rejects_missing_key(run_cli, home, mock_server, monkeypatch):
    url, store = mock_server
    monkeypatch.delenv("HINDSIGHT_API_KEY", raising=False)
    write_profile(home, "alpha", "bank-alpha", url,
                  extra_cfg={"bank_mission": "observe"})
    code, out, err = run_cli(["align", "--home", str(home), "--apply", "--json"])
    assert code == 2
    assert "HTTP 401" in err


# ── plugin packaging, neutral defaults, standalone invocation ────────────────

def test_plugin_manifest_is_zero_tool_zero_hook():
    text = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    for line in ("manifest_version: 2", "api_version: 1",
                 'requires_hermes: ">=0.23.2"', "license: MIT",
                 "provides_tools: []", "provides_hooks: []",
                 "provides_middleware: []", "requires_env: []",
                 "python_dependencies: []"):
        assert line in text, f"plugin.yaml missing {line!r}"


def test_register_registers_only_a_skill():
    import importlib.util
    spec = importlib.util.spec_from_file_location("plugin_init", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Ctx:
        def __init__(self):
            self.calls = []

        def register_skill(self, *args, **kwargs):
            self.calls.append(("register_skill", args, kwargs))

        def __getattr__(self, name):
            def recorder(*args, **kwargs):
                self.calls.append((name, args, kwargs))
            return recorder

    ctx = Ctx()
    mod.register(ctx)
    assert len(ctx.calls) == 1 and ctx.calls[0][0] == "register_skill"
    assert ctx.calls[0][1][0] == "hindsight-hygiene"
    assert Path(ctx.calls[0][1][1]).is_file()


def test_skill_frontmatter_matches_directory():
    text = (ROOT / "skills" / "hindsight-hygiene" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front = text.split("---", 2)[1]
    assert "name: hindsight-hygiene" in front
    assert "description:" in front
    for topic in ("bank_id", "additional_banks", "observation", "delete_document",
                  "invalidated", "supersed", "75%"):
        assert topic in text, f"SKILL.md missing playbook topic {topic!r}"


def test_no_personal_paths_or_owner_identifiers_anywhere():
    # Built by parts so the needles never appear as literals in this file.
    # Public maintainer handle is allowed in manifest/README metadata, never in runtime code.
    needles = ["/" + "Users" + "/", "Chr" + "is",
               "-M" + "AC", "kimi-" + "k3", "hermes-" + "clini" + "cal-practice"]
    runtime_only_needles = ["cygno" + "stik"]
    # NB: a bare "for" + "ge" needle is deliberately omitted: it is a substring
    # of ordinary words such as "forget" and would produce false positives.
    suffixes = {".md", ".yaml", ".py", ".txt", ".json", ".toml", ""}
    offenders = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or ".git" in path.parts or "__pycache__" in path.parts \
                or ".pytest_cache" in path.parts:
            continue
        if path.suffix not in suffixes:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = str(path.relative_to(ROOT))
        for needle in needles:
            if needle in text:
                offenders.append((rel, needle))
        if rel.startswith(("scripts/", "skills/", "tests/")):
            for needle in runtime_only_needles:
                if needle in text:
                    offenders.append((rel, needle))
    assert offenders == [], f"personal/owner-specific strings found: {offenders}"


def test_cli_runs_standalone_with_stdlib_python():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "hindsight_hygiene.py"), "--version"],
        capture_output=True, text=True, timeout=30,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert result.returncode == 0
    assert "hindsight_hygiene.py" in result.stdout
    assert cli.VERSION in result.stdout


def test_cli_has_no_third_party_imports():
    import ast
    tree = ast.parse((ROOT / "scripts" / "hindsight_hygiene.py").read_text(encoding="utf-8"))
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | {
        "argparse", "datetime", "json", "os", "re", "sys", "urllib", "pathlib",
        "__future__", "yaml",  # yaml is optional; falls back to stdlib lint
        "agent",  # Hermes' own optional scoped-secret module (not a third-party dep)
    }
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= stdlib, f"non-stdlib imports: {imported - stdlib}"
