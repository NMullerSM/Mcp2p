"""Auditoria y lista blanca del puente de desarrollo (devkit)."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

from src.app.devkit import audit as audit_mod
from src.app.devkit.audit import AuditLog, default_audit
from src.app.devkit.whitelist import ALLOWED_EXACT, SENSITIVE, is_bridge_method_allowed
from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (devmode.DEV_MODE_ENV, devmode.SANDBOX_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


# -- AuditLog ---------------------------------------------------------------------------------------------------

def test_record_writes_one_json_line_with_timestamp_and_event(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("bridge.call", name="pty_poll_output", pane="pane_1")
    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["event"] == "bridge.call" and row["name"] == "pty_poll_output" and row["pane"] == "pane_1"
    assert isinstance(row["ts"], float)


def test_read_returns_the_last_rows_in_order(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    for i in range(10):
        log.record("e", i=i)
    assert [r["i"] for r in log.read(limit=3)] == [7, 8, 9]
    assert len(log.read()) == 10


def test_record_hides_values_of_sensitive_field_names(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("auth", token="abc123", secret_key="k", Password="p", pane="pane_1")
    row = log.read()[0]
    assert row["token"] == "***" and row["secret_key"] == "***" and row["Password"] == "***"
    assert row["pane"] == "pane_1"
    assert "abc123" not in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")


def test_record_truncates_long_strings_and_stringifies_unserializable_values(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("e", big="x" * 5000, path=Path("/tmp/a"), raw=b"\x00\x01")
    row = log.read()[0]
    assert len(row["big"]) <= 501
    assert row["path"] == "/tmp/a"
    assert isinstance(row["raw"], str)


def test_concurrent_writers_never_mix_lines(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")

    def work(tag: str) -> None:
        for i in range(200):
            log.record("e", tag=tag, i=i)

    threads = [threading.Thread(target=work, args=(t,)) for t in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    rows = log.read(limit=1000)
    assert len(rows) == 400
    assert {r["tag"] for r in rows} == {"a", "b"}


def test_read_of_a_missing_file_is_empty(tmp_path: Path) -> None:
    assert AuditLog(tmp_path / "nada.jsonl").read() == []


def test_default_audit_needs_dev_mode_and_a_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert default_audit() is None
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    assert default_audit() is None  # sin sandbox
    monkeypatch.setenv(devmode.SANDBOX_ENV, str(tmp_path))
    assert default_audit() is None  # sin marcador no es un sandbox
    devmode.mark_sandbox(tmp_path)
    log = default_audit()
    assert log is not None
    log.record("e")
    assert (tmp_path.resolve() / "devkit_audit.jsonl").exists()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert default_audit() is None


# -- lista blanca -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "name",
    ["get_signaling_server_url", "get_signing_key_status", "get_github_pat_status", "save_github_pat", "clear_github_pat",
     "delete_project", "join_p2p_project", "set_signaling_server_url", "pty_install_cli", "pty_register_agy_mcp",
     "public_js_functions", "set_window", "apply_update_and_restart", "approve_collaborator", "_private", "__class__", ""],
)
def test_sensitive_or_unlisted_methods_are_denied(name: str) -> None:
    assert is_bridge_method_allowed(name) is False


@pytest.mark.parametrize(
    "name",
    ["get_system_info", "list_projects", "is_something_ready", "pty_spawn_pane", "pty_write_input", "pty_poll_output",
     "pty_set_cli_path", "select_project", "run_system_diagnostics", "guardian_capture_snapshot"],
)
def test_reads_and_pane_methods_are_allowed(name: str) -> None:
    assert is_bridge_method_allowed(name) is True


def test_matching_is_case_insensitive_for_the_sensitive_words() -> None:
    assert is_bridge_method_allowed("get_GITHUB_PAT") is False


def test_no_exact_allowed_name_is_itself_sensitive() -> None:
    assert [n for n in ALLOWED_EXACT if SENSITIVE.search(n)] == []


def test_non_string_names_are_denied() -> None:
    assert is_bridge_method_allowed(None) is False  # type: ignore[arg-type]
    assert is_bridge_method_allowed(123) is False  # type: ignore[arg-type]
