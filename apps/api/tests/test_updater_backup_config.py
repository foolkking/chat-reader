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
