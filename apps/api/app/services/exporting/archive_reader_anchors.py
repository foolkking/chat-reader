"""Reconnect typed Reader locators to the render blocks built during restore."""
from collections import defaultdict
from itertools import islice
import uuid

from sqlalchemy import and_, or_, tuple_
from sqlalchemy.orm.attributes import flag_modified

from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.services.exporting.archive_preflight import READER_BLOCK_KEYS, embedded_references

_VERSION_KEYS = ("message_version_id", "messageVersionId", "version_id", "versionId",
                 "current_version_id", "currentVersionId")


def _first(data, keys, fallback):
    return next((data[key] for key in keys if data.get(key) is not None), fallback)


def _locators(value, message, version, index):
    if isinstance(value, list):
        for item in value:
            yield from _locators(item, message, version, index)
    elif isinstance(value, dict):
        local_message = _first(value, ("message_id", "messageId"), message)
        if local_message != message:
            version, index = None, None
        references = embedded_references(value, reader=True)
        version = _first(value, (key for key in _VERSION_KEYS if key in references), version)
        index = _first(value, ("block_index", "blockIndex", "start_block_index", "startBlockIndex"), index)
        for key in READER_BLOCK_KEYS.intersection(value):
            if value[key] is not None:
                # Never keep a source UUID if the original location is gone.
                value[key] = None
                if (local_message or version) and type(index) is int and 0 <= index <= 2**31 - 1:
                    mid = uuid.UUID(local_message) if local_message else None
                    yield (mid, uuid.UUID(version) if version else None, index), value, key
        for item in value.values():
            yield from _locators(item, local_message, version, index)


def _resolve(db, wanted):
    keys = iter(wanted)
    while chunk := list(islice(keys, 200)):
        versions = {(vid, index) for _, _, vid, index in chunk if vid}
        current = {(mid, index) for _, mid, vid, index in chunk if not vid}
        filters = []
        if versions:
            filters.append(tuple_(RenderBlock.message_version_id, RenderBlock.block_index).in_(versions))
        if current:
            filters.append(and_(Message.current_version_id == MessageVersion.id,
                                tuple_(Message.id, RenderBlock.block_index).in_(current)))
        matches = (db.query(Message.conversation_id, Message.id, Message.current_version_id,
                            MessageVersion.id, RenderBlock.block_index, RenderBlock.id)
                   .join(MessageVersion, MessageVersion.message_id == Message.id)
                   .join(RenderBlock, RenderBlock.message_version_id == MessageVersion.id)
                   .filter(or_(*filters)))
        for cid, mid, active, vid, offset, block in matches.yield_per(200):
            # Never substitute a current block for a missing historical one.
            targets = [(mid, vid), (None, vid)]
            if active == vid:
                targets.append((mid, None))
            for message, version in targets:
                for node, key in wanted.get((cid, message, version, offset), ()):
                    node[key] = str(block)


def reconnect_reader_anchors(db, pending, *, heartbeat=None):
    """Resolve the few affected rows in batches, inside the restore transaction."""
    for (model, column), identities in pending.items():
        ids = iter(identities)
        while batch := list(islice(ids, 100)):
            rows = db.query(model).filter(model.id.in_(batch)).all()
            wanted = defaultdict(list)
            for row in rows:
                message = getattr(row, "message_id", None)
                version = getattr(row, "message_version_id", None)
                index = getattr(row, "block_index", getattr(row, "start_block_index", None))
                for locator, node, key in _locators(getattr(row, column), str(message) if message else None,
                                                    str(version) if version else None, index):
                    wanted[(row.conversation_id, *locator)].append((node, key))
            _resolve(db, wanted)
            for row in rows:
                flag_modified(row, column)
            db.flush()
            if heartbeat:
                heartbeat()
