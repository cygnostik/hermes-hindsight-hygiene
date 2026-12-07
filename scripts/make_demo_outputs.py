#!/usr/bin/env python3
"""Regenerate docs/demo/*.txt — real CLI stdout against synthetic fixture data.

Runs the shipped CLI as a subprocess against tests/mock_hindsight.py's local
REST mock, from a throwaway working directory. All paths in the captured output
are relative (``hermes-home/...``), so the demos are safe to publish and useful
as screenshots/copy for documentation.

Run: python3 scripts/make_demo_outputs.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from mock_hindsight import MockHandler, MockStore  # noqa: E402

SCRIPT = ROOT / "scripts" / "hindsight_hygiene.py"
OUT_DIR = ROOT / "docs" / "demo"
DEMO_KEY = "demo-key"
DATE = "2026-03-01"
FORBIDDEN = ("/" + "Users" + "/", "cygno" + "stik", "Chr" + "is")


def write_profile(home: Path, name, bank_id, api_url, *, mode="cloud",
                  extra_cfg=None, memory=None, user=None):
    prof = home if name == "default" else home / "profiles" / name
    cfg_dir = prof / "hindsight"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = {"bank_id": bank_id, "api_url": api_url}
    if mode is not None:
        cfg["mode"] = mode
    if extra_cfg:
        cfg.update(extra_cfg)
    (cfg_dir / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (prof / "config.yaml").write_text("model: demo\nrecall_budget: mid\n", encoding="utf-8")
    if memory is not None or user is not None:
        mem = prof / "memories"
        mem.mkdir(parents=True, exist_ok=True)
        if memory is not None:
            (mem / "MEMORY.md").write_text(memory, encoding="utf-8")
        if user is not None:
            (mem / "USER.md").write_text(user, encoding="utf-8")
    return prof


def run_cli(args, cwd, env):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=30,
    )
    output = result.stdout
    if result.stderr:
        output += ("\n" if output and not output.endswith("\n") else "") + result.stderr
    if result.returncode not in (0, 1):
        raise RuntimeError(f"CLI {' '.join(args)} exited {result.returncode}: {output}")
    return output.rstrip() + "\n"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="hindsight-hygiene-demo-"))
    home = work / "hermes-home"
    (work / "demo-work").mkdir()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    httpd.store = MockStore(api_key=DEMO_KEY)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        store = httpd.store
        for bank in ("bank-default", "bank-alpha", "bank-beta"):
            store.bank(bank)
        store.bank("bank-default")["config"]["retain_mission"] = "retain durable facts"

        # Synthetic profiles: alpha is a pre-2.0 config (dead mission keys,
        # omitted mode); beta and default are already clean.
        write_profile(home, "default", "bank-default", url)
        write_profile(home, "beta", "bank-beta", url)
        write_profile(
            home, "alpha", "bank-alpha", url, mode=None,
            extra_cfg={"bank_mission": "observe the widget project",
                       "bank_retain_mission": "retain durable facts",
                       "retain_bot_turns": True, "retain_cron": True},
            memory="Core identity: a maintenance assistant.\n§\n"
                   "Standing directive: keep answers concise.\n§\n"
                   "The widget service runs on port 8000.\n",
            user="- Name: Example\n- Prefers concise output\n",
        )

        store.add_memory("bank-alpha", "The widget service runs on port 8000.", "world", mid="m1")
        store.add_memory("bank-alpha", "The build cache is stored at /var/tmp/cache.", "world", mid="m2")
        store.add_memory("bank-alpha", "No migration was performed during the March audit.",
                         "world", mid="m3")
        store.add_memory("bank-alpha", "The team prefers weekly releases.", "experience", mid="m4")
        store.add_memory("bank-alpha", "derived observation twin", "observation", mid="m5")

        env = {k: v for k, v in os.environ.items()
               if k not in ("HERMES_HOME", "HINDSIGHT_API_URL", "HINDSIGHT_API_KEY")}
        env["HINDSIGHT_API_KEY"] = DEMO_KEY
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        def save(number, label, args):
            output = run_cli(args, work, env)
            for needle in FORBIDDEN:
                if needle in output:
                    raise RuntimeError(f"{label}: forbidden {needle!r} leaked into demo output")
            path = OUT_DIR / f"{number}-{label}.txt"
            path.write_text(output, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)} ({len(output)} bytes)")
            return output

        base = ["--home", "hermes-home"]
        date = ["--date", DATE]

        save("01", "align-dry-run", ["align", *base, "--dry-run", *date, "--json"])
        save("02", "align-apply", ["align", *base, "--apply", *date, "--json"])

        seed = ["seed-builtin", *base, "--profile", "alpha", *date]
        save("03", "seed-builtin-dry-run", [*seed, "--dry-run", "--json"])
        save("04", "seed-builtin-apply", [*seed, "--apply", "--json"])

        manifest = "demo-work/audit-manifest.json"
        result_manifest = "demo-work/invalidate-result.json"
        save("05", "audit", ["audit", *base, "--profile", "alpha",
                             "--out", manifest, *date, "--json"])
        inv = ["invalidate", "--manifest", manifest, *date]
        save("06", "invalidate-dry-run", [*inv, "--dry-run", "--json"])
        save("07", "invalidate-apply", [*inv, "--apply",
                                        "--reason", "stale port claim, case DEMO-001",
                                        "--out", result_manifest, "--json"])
        save("08", "revert", ["revert", "--manifest", result_manifest, "--apply", "--json"])

        sup = ["supersede", *base, "--profile", "alpha", "--entity", "widget service",
               "--old-claim", "the widget service runs on port 8000",
               "--new-truth", "the widget service runs on port 9100",
               "--why", "migrated during the March deploy", *date]
        save("09", "supersede-dry-run", [*sup, "--dry-run", "--json"])
        save("10", "supersede-apply", [*sup, "--invalidate-id", "m1", "--apply", "--json"])

        save("11", "cron-check-healthy", ["cron-check", *base])

        # Capacity attention: grow one MEMORY.md past 75% of the 3000-byte cap.
        (home / "profiles" / "alpha" / "memories" / "MEMORY.md").write_text(
            "x" * 2600, encoding="utf-8")
        save("12", "cron-check-attention", ["cron-check", *base])

        save("13", "help", ["--help"])
        print("demo outputs regenerated")
        return 0
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    sys.exit(main())
