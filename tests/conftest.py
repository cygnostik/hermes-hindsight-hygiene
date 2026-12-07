"""Shared fixtures: in-process module load, mock Hindsight REST server, fixture homes.

The mock server lives in mock_hindsight.py (stdlib only) so the demo-output
generator can reuse it without importing pytest.
"""
import importlib.util
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from mock_hindsight import MockHandler, MockStore  # noqa: F401  (re-exported for tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "hindsight_hygiene.py"

spec = importlib.util.spec_from_file_location("hindsight_hygiene", SCRIPT)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.fixture
def mock_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    httpd.store = MockStore()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", httpd.store
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def api_env(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_API_KEY", "test-secret")
    # Ensure a host Hermes runtime's scoped secrets never leak into tests.
    monkeypatch.delenv("HINDSIGHT_API_URL", raising=False)


# ── Fixture home builder ─────────────────────────────────────────────────────

def write_profile(home: Path, name, bank_id, api_url, *, mode="cloud",
                  extra_cfg=None, memory=None, user=None, config_yaml="model: test\n"):
    prof = home if name == "default" else home / "profiles" / name
    cfg_dir = prof / "hindsight"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = {"bank_id": bank_id, "api_url": api_url}
    if mode is not None:
        cfg["mode"] = mode
    if extra_cfg:
        cfg.update(extra_cfg)
    (cfg_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    if config_yaml is not None:
        (prof / "config.yaml").write_text(config_yaml, encoding="utf-8")
    if memory is not None or user is not None:
        mem_dir = prof / "memories"
        mem_dir.mkdir(parents=True, exist_ok=True)
        if memory is not None:
            (mem_dir / "MEMORY.md").write_text(memory, encoding="utf-8")
        if user is not None:
            (mem_dir / "USER.md").write_text(user, encoding="utf-8")
    return prof


@pytest.fixture
def home(tmp_path):
    return tmp_path / "hermes-home"


@pytest.fixture
def run_cli(capsys):
    """Invoke main() in-process; returns (exit_code, stdout, stderr)."""
    def run(argv):
        code = cli.main(argv)
        captured = capsys.readouterr()
        return code, captured.out, captured.err
    return run
