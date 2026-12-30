"""Typed references shared by portable archives and in-database copies."""

EMBEDDED_REFERENCES = {
    "conversation_id": "conversations", "conversationId": "conversations",
    "message_id": "messages", "messageId": "messages",
    "message_version_id": "message_versions", "messageVersionId": "message_versions",
    "current_version_id": "message_versions", "version_id": "message_versions",
    "annotation_id": "annotations", "annotationId": "annotations",
    "attachment_id": "attachments", "attachmentId": "attachments",
}

READER_BLOCK_KEYS = frozenset(("block_id", "blockId", "render_block_id", "renderBlockId"))
LOCATOR_REFERENCES = {**EMBEDDED_REFERENCES, "currentVersionId": "message_versions", "versionId": "message_versions"}


def _has_block(value):
    if isinstance(value, list):
        return any(_has_block(item) for item in value)
    return isinstance(value, dict) and (
        not READER_BLOCK_KEYS.isdisjoint(value) or any(_has_block(item) for item in value.values())
    )


def embedded_references(value, *, reader):
    # A locator can put its version on the parent of a list of blocks.
    # Unrelated metadata and attachment-provider version IDs are opaque.
    if reader and ("versionId" in value or "currentVersionId" in value) and _has_block(value):
        return LOCATOR_REFERENCES
    return EMBEDDED_REFERENCES
