"""scripts/doctor.py: the checks that catch the silent drifts of 2026-10-25 (stdlib host script, fakes only)."""

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("doctor", REPO / "scripts" / "doctor.py")
doctor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(doctor)

OURS = {"command": "/bin/bash", "args": [str(REPO / "scripts" / "mcp_server.sh")], "env": {"PATH": "/usr/bin"}}
CYBEROS = {
    "command": "uv",
    "args": ["run", "--directory", "/Users/x/Project/CyberOS/ai/backend", "python", "-m", "cyberos_ai.mcp.cli"],
    "env": {"OPENAI_API_KEY": "sk-abcdefghijklmnopqrstuvwxyz123456"},
}


def test_the_mcp_entry_must_run_this_repo_server():
    assert doctor.check_mcp_entry({"mcpServers": {"personal-kb": OURS}}, REPO)[0] is True


def test_the_mcp_entry_running_via_uv_is_accepted():
    uv_ours = {
        "command": "uv",
        "args": [
            "run",
            "--directory",
            str(REPO / "backend"),
            "--env-file",
            str(REPO / ".env"),
            "python",
            "-m",
            "personal_kb.mcp.cli",
        ],
    }
    ok, verdict = doctor.check_mcp_entry({"mcpServers": {"personal-kb": uv_ours}}, REPO)
    assert ok is True
    assert "runs personal_kb.mcp.cli from this repo via uv" in verdict


def test_an_mcp_entry_pointing_elsewhere_names_the_directory_and_no_secret():
    ok, verdict = doctor.check_mcp_entry({"mcpServers": {"personal-kb": CYBEROS}}, REPO)

    assert ok is False
    assert "/Users/x/Project/CyberOS/ai/backend" in verdict
    assert "sk-" not in verdict and "OPENAI" not in verdict


def test_a_missing_mcp_entry_fails():
    assert doctor.check_mcp_entry({}, REPO)[0] is False


def test_an_empty_config_mount_says_how_to_fix_it():
    ok, verdict = doctor.check_project_map([])

    assert ok is False
    assert "docker compose up -d --force-recreate backend" in verdict
    assert doctor.check_project_map(["projects.json"])[0] is True


def test_config_mount_handles_failed_docker_process():
    import subprocess

    failed_proc = subprocess.CompletedProcess(
        args=["docker", "exec"],
        returncode=1,
        stdout="",
        stderr="Error response from daemon: container is not running",
    )
    ok, verdict = doctor.check_project_map(failed_proc)
    assert ok is False
    assert "kb-backend unreachable or offline" in verdict


def test_every_spec_on_disk_must_be_in_the_store():
    assert doctor.check_documents(27, 27)[0] is True
    ok, verdict = doctor.check_documents(25, 27)
    assert ok is False and "scripts/ingest.sh" in verdict


def test_a_spec_deleted_from_disk_but_still_in_the_store_fails():
    ok, verdict = doctor.check_documents(28, 27)

    assert ok is False and "not on disk" in verdict


def test_check_documents_set_reconciliation():
    # 1. Matching IDs 1:1
    ok, verdict = doctor.check_documents({"SPC-1", "SPC-2"}, {"SPC-1", "SPC-2"})
    assert ok is True
    assert "2 documents synchronized (IDs matched 1:1)" in verdict

    # 2. Spec on disk missing in database
    ok, verdict = doctor.check_documents({"SPC-1"}, {"SPC-1", "SPC-2"})
    assert ok is False
    assert "missing ['SPC-2']" in verdict
    assert "scripts/ingest.sh" in verdict

    # 3. Orphaned doc in database not on disk
    ok, verdict = doctor.check_documents({"SPC-1", "SPC-3"}, {"SPC-1"})
    assert ok is False
    assert "orphaned ['SPC-3']" in verdict

    # 4. Failed docker process
    import subprocess

    failed_proc = subprocess.CompletedProcess(
        args=["docker", "exec"],
        returncode=1,
        stdout="",
        stderr="Error response from daemon: container kb-postgres is not running",
    )
    ok, verdict = doctor.check_documents(failed_proc, {"SPC-1"})
    assert ok is False
    assert "kb-postgres unreachable or offline" in verdict


def test_the_report_can_be_json_for_scripts():
    report = doctor.render([("OK", "backend", "up"), ("WARN", "reranker", "down")], as_json=True)

    assert json.loads(report) == [
        {"level": "OK", "check": "backend", "verdict": "up"},
        {"level": "WARN", "check": "reranker", "verdict": "down"},
    ]
    assert doctor.render([("OK", "backend", "up")], as_json=False) == "OK   backend: up"


def test_the_reranker_down_is_a_warning_with_its_effect():
    level, verdict = doctor.reranker_level(None)

    assert level == "WARN" and "unranked" in verdict
    assert doctor.reranker_level([{"index": 0, "score": 0.9}])[0] == "OK"


def test_mcp_without_the_host_venv_is_a_warning_that_says_how_to_fix_it(tmp_path):
    level, verdict = doctor.mcp_runtime_level(tmp_path / "python")

    assert level == "WARN" and "docker exec" in verdict and "uv sync" in verdict
    (tmp_path / "python").write_text("")
    (tmp_path / "python").chmod(0o755)
    assert doctor.mcp_runtime_level(tmp_path / "python")[0] == "OK"


def test_the_report_exits_one_only_on_a_failure():
    assert doctor.exit_code([("OK", "a", ""), ("WARN", "b", "")]) == 0
    assert doctor.exit_code([("OK", "a", ""), ("FAIL", "b", "")]) == 1


def test_check_document_freshness_detects_byte_drift_and_passes_when_synced():
    import subprocess

    ok, verdict = doctor.check_document_freshness({"A": 100, "B": 250}, {"A": 100, "B": 250})
    assert ok is True
    assert "2 documents byte-synced" in verdict

    ok, verdict = doctor.check_document_freshness({"A": 100, "B": 200}, {"A": 100, "B": 260})
    assert ok is False
    assert "B(+60B)" in verdict
    assert "./scripts/ingest.sh" in verdict

    # Empty or missing spec_id must NOT false-pass
    ok, verdict = doctor.check_document_freshness({}, {"A": 100})
    assert ok is False
    assert "missing in DB A" in verdict

    ok, verdict = doctor.check_document_freshness({"A": 100}, {"A": 100, "B": 250})
    assert ok is False
    assert "missing in DB B" in verdict

    # CompletedProcess handling
    ok_proc = subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="A|100\nB|250\n", stderr="")
    assert doctor.check_document_freshness(ok_proc, {"A": 100, "B": 250})[0] is True

    fail_proc = subprocess.CompletedProcess(
        args=["docker"], returncode=1, stdout="", stderr="container kb-postgres is not running"
    )
    ok, verdict = doctor.check_document_freshness(fail_proc, {"A": 100})
    assert ok is False
    assert "kb-postgres unreachable or offline" in verdict


def test_tc_4_4_check_worklog_backup_warns_when_missing_or_stale_and_passes_when_fresh(tmp_path):
    import os
    import time

    missing = tmp_path / "worklog.jsonl"
    level, verdict = doctor.check_worklog_backup(missing)
    assert level == "WARN" and "backup" in verdict.lower()

    fresh = tmp_path / "fresh.jsonl"
    fresh.write_text('{"id": 1}\n', encoding="utf-8")
    level, verdict = doctor.check_worklog_backup(fresh)
    assert level == "OK" and "1 entries" in verdict

    stale = tmp_path / "stale.jsonl"
    stale.write_text('{"id": 1}\n{"id": 2}\n', encoding="utf-8")
    old_time = time.time() - (72 * 3600)
    os.utime(stale, (old_time, old_time))
    level, verdict = doctor.check_worklog_backup(stale)
    assert level == "WARN" and "stale" in verdict.lower()


def test_tc_5_1_templates_excluded_from_specs_on_disk_and_worklog_guard_ingest(tmp_path, monkeypatch):
    import importlib.util
    import os

    from personal_kb.services.knowledge_files import spec_files

    kdir = tmp_path / "knowledge"
    (kdir / "templates").mkdir(parents=True)
    (kdir / "PKB-01.md").write_text("---\nid: PKB-01\n---\n# PKB", encoding="utf-8")
    (kdir / "templates" / "pull_request_template.md").write_text("# PR Template", encoding="utf-8")

    # 1. spec_files excludes templates/
    assert [p.name for p in spec_files(kdir)] == ["PKB-01.md"]

    # 2. doctor._specs_on_disk_sizes excludes templates/
    monkeypatch.setattr(doctor, "REPO", tmp_path)
    sizes = doctor._specs_on_disk_sizes()
    assert set(sizes.keys()) == {"PKB-01"}

    # 3. worklog_guard._maybe_trigger_background_ingest ignores templates/ newer than stamp
    wg_spec = importlib.util.spec_from_file_location("worklog_guard_tc51", REPO / "scripts" / "worklog_guard.py")
    wg = importlib.util.module_from_spec(wg_spec)
    wg_spec.loader.exec_module(wg)

    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ingest.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    stamp = tmp_path / "last.stamp"
    stamp.write_text("1", encoding="utf-8")
    old = 1_700_000_000.0
    os.utime(kdir / "PKB-01.md", (old, old))
    os.utime(stamp, (old + 100, old + 100))
    os.utime(kdir / "templates" / "pull_request_template.md", (old + 500, old + 500))

    triggered = wg._maybe_trigger_background_ingest(
        knowledge_dir=kdir,
        stamp_path=stamp,
        attempt_stamp_path=tmp_path / "attempt.stamp",
        force_in_test=True,
    )
    assert triggered is False


def test_tc_5_3_host_scripts_parse_cleanly_under_python_3_9():
    import ast

    for rel in (
        "scripts/doctor.py",
        "scripts/worklog_guard.py",
        "scripts/project_brief.py",
        "scripts/guardrail_pretool.py",
    ):
        source = (REPO / rel).read_text(encoding="utf-8")
        ast.parse(source, filename=rel, feature_version=(3, 9))
