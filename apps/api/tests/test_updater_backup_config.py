"""The host updater must allow routine program updates without data backup storage."""
import importlib.util
from pathlib import Path

import pytest


UPDATER_HOST = Path(__file__).resolve().parents[3] / "deploy" / "updater" / "host.py"
SPEC = importlib.util.spec_from_file_location("chat_reader_updater_host", UPDATER_HOST)
HOST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HOST)


def test_backup_directory_can_be_explicitly_disabled():
    assert HOST.configured_backups(None) is None


def test_app_only_program_update_needs_no_backup_or_data_restore(tmp_path, monkeypatch):
    import json

    jobs = tmp_path / "jobs"
    stage_id = "1" * 32
    job_id = "2" * 32
    source = jobs / stage_id
    job_dir = jobs / job_id
    source.mkdir(parents=True)
    job_dir.mkdir()
    profile = tmp_path / "program-profile.yml"
    profile.write_text("profile")
    monkeypatch.setattr(HOST, "JOBS", jobs)
    monkeypatch.setattr(HOST, "PROFILE", profile)
    monkeypatch.setattr(HOST, "GATE", tmp_path / "maintenance-gate")

    plan = {"mode": "program", "roles": ["web"]}
    incumbent = {"config": "same-compose", "roles": [], "schema": "schema-a"}
    (source / "plan.json").write_text(json.dumps(plan))
    (source / "incumbent").write_text(json.dumps(incumbent))
    (job_dir / "staging-job").write_text(stage_id)
    (job_dir / "program.json").write_text(json.dumps({
        "Plan": plan, "Stage": stage_id, "Rollback": False,
    }))

    def release(revision):
        return {
            "schema": "schema-a", "provider_abi": "provider-a", "job_abi": "jobs-a",
            "revision": revision,
            "installed_roles": {
                role: {"revision": revision if role == "web" else "a" * 40, "image": {}}
                for role in ("api", "import-worker", "web")
            },
            "images": {"api": {}, "web": {}},
        }

    host = HOST.Host.__new__(HOST.Host)
    host.dir = job_dir
    host.old = release("a" * 40)
    host.new = release("b" * 40)
    host.fp = "f" * 64
    host.backups = None
    host.pointer_matches = lambda target: None
    host.program_budget = lambda: None
    host.fingerprint = lambda: host.fp
    host.exclusive = lambda: None
    host.program_ready = lambda target, roles: incumbent
    host.protected = lambda: ["postgres-data", "asset-storage"]
    host.image = lambda role, target: f"{role}:{target['revision']}"
    # The production adapter fsyncs parent directories, which is Linux-only;
    # this unit contract runs on Windows CI without changing the state logic.
    monkeypatch.setattr(HOST, "durable", lambda path, data, mode=0o600: path.write_text(data))

    host.program_op("program-preflight")

    assert json.loads((job_dir / "program-baseline").read_text()) == {
        "live": incumbent, "mounts": ["postgres-data", "asset-storage"],
    }
    assert not (tmp_path / "backup").exists()


def test_backup_directory_requires_existing_absolute_directory(tmp_path):
    assert HOST.configured_backups(str(tmp_path)) == tmp_path
    with pytest.raises(ValueError):
        HOST.configured_backups(str(tmp_path / "not-created"))
    with pytest.raises(ValueError):
        HOST.configured_backups("relative/backups")


def test_backup_configuration_rejects_non_path_values():
    for value in (False, True, 0, {}, []):
        with pytest.raises(ValueError):
            HOST.configured_backups(value)
