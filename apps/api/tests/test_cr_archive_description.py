"""The single-conversation .cr contract is intentionally retired."""

from test_import_preview_api import client  # noqa: F401
from test_cr_archive import _commit_source


def test_single_conversation_cr_export_format_is_rejected(client):
    source_id = _commit_source(client)
    response = client.post(
        f"/api/conversations/{source_id}/exports",
        json={"format": "cr_v2"},
        headers={"Idempotency-Key": "retired-single-conversation-cr"},
    )
    assert response.status_code == 422, response.text


def test_single_conversation_cr_upload_is_rejected_with_backup_recovery_path(client):
    response = client.post(
        "/api/imports/preview",
        files={"files": ("old-conversation.cr", b"not a current backup archive", "application/octet-stream")},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "LEGACY_CONVERSATION_ARCHIVE_UNSUPPORTED"
    assert "personal or system archive" in response.json()["detail"]["message"]
