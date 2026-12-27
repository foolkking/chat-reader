"""Explicit recovery of an orphaned source binding. Never choose between copies."""
import hashlib
import json
import uuid
import zipfile
from datetime import timezone

from sqlalchemy import select, func

from app.models.attachment import Attachment, AssetObject
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.import_record import ImportRecord
from app.models.source_message_ref import SourceMessageRef
from app.services.adaptive_import.reader_package import INDEX, PROFILE, index_rows, package_header


def provenance(db, target, source_id):
    """Only intact imported messages, in their original order, can seed a binding.

    An edited/reordered/merged conversation is not repaired by overwriting it.
    Legacy copies have no binding stamp, so verify every canonical source ref.
    """
    receipt = db.execute(select(ImportRecord.analysis_summary["extension_device"].as_string(),
            ImportRecord.analysis_summary["extension_result"]["action"].as_string())
        .where(ImportRecord.conversation_id == target.id, ImportRecord.owner_user_id == target.owner_user_id,
               ImportRecord.status == "committed")
        .order_by(ImportRecord.committed_at.desc(), ImportRecord.id.desc()).limit(1)).first()
    # Generic JSON can contain caller-supplied SourceRefs. Only a real committed
    # plugin operation (never imported provenance alone) can establish this origin.
    if not receipt or not receipt[0] or receipt[1] not in ("created", "separate_copy", "appended", "unchanged"):
        return None
    rows = db.execute(select(Message.id, Message.role, Message.order_key, Message.is_deleted,
            MessageVersion.version_number, MessageVersion.edit_type, SourceMessageRef.source_json_index,
            SourceMessageRef.source_conversation_id, SourceMessageRef.source_message_id,
            SourceMessageRef.raw_metadata["fingerprint"].as_string())
        .join(MessageVersion, Message.current_version_id == MessageVersion.id)
        .join(SourceMessageRef, SourceMessageRef.message_id == Message.id)
        .where(Message.conversation_id == target.id, SourceMessageRef.source_profile == PROFILE)
        .order_by(Message.order_key).execution_options(yield_per=64))
    total = db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == target.id))
    fingerprints, seen = [], set()
    for i, (mid, role, order, deleted, version, edit, index, origin, identity, fp) in enumerate(rows):
        if (mid in seen or deleted or version != 1 or edit != "imported"
                or origin != source_id or index != i or order != f"{i+1:08d}"
                or not isinstance(fp, str) or len(fp) != 64):
            return None
        seen.add(mid)
        fingerprints.append((fp, role, identity))
    if not fingerprints or len(fingerprints) != total:
        return None
    for a in db.scalars(select(Attachment).where(Attachment.conversation_id == target.id)):
        if (a.deleted_at or a.status != "available" or not a.asset_object_id
                or not (a.metadata_ or {}).get("archive_path")):
            return None
    return fingerprints


def proof_for(db, target, binding, device_id):
    from app.services.extension_import import canonical_stamp
    return hashlib.sha256(json.dumps([str(device_id), str(target.id), canonical_stamp(db, target.id),
        str(binding.id) if binding else None, binding.source_digest if binding else None], separators=(",", ":")).encode()).hexdigest()


def candidates(db, owner, source_id, binding, device_id):
    if binding and binding.conversation_id is not None:
        return []
    result = []
    for target in db.scalars(select(Conversation).where(Conversation.owner_user_id == owner,
            Conversation.external_source_id == source_id, Conversation.deleted_at.is_(None),
            Conversation.status == "active").order_by(Conversation.updated_at.desc(), Conversation.id)):
        refs = provenance(db, target, source_id)
        if refs:
            stamp = target.imported_at
            if stamp is not None and stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            result.append({"id": str(target.id), "title": target.display_title or target.title,
                           "messages": len(refs), "saved_at": stamp.isoformat() if stamp else None,
                           "proof": proof_for(db, target, binding, device_id)})
    return result


def source_matches(db, owner, source_id):
    return db.scalar(select(func.count()).select_from(Conversation).where(
        Conversation.owner_user_id == owner, Conversation.external_source_id == source_id,
        Conversation.deleted_at.is_(None), Conversation.status == "active"))


def selected(db, record, binding, path, *, lock=False):
    """Revalidate choice and the complete prefix on preview AND under the write lock."""
    choice = (record.analysis_summary or {}).get("extension_target")
    if not choice:
        return None
    from app.services.extension_import import canonical_stamp, source_summary
    try:
        cid = uuid.UUID(choice["target"])
        stmt = select(Conversation).where(Conversation.id == cid, Conversation.owner_user_id == record.owner_user_id)
        target = db.scalar(stmt.with_for_update() if lock else stmt)
        with zipfile.ZipFile(path) as z:
            head = package_header(z)
            if (not target or target.deleted_at or target.status != "active"
                    or target.external_source_id != head["source_id"] or head["lineage"] != "tree"
                    or binding and binding.conversation_id not in (None, target.id)):
                raise ValueError()
            # A retry after this choice committed uses the real binding normally.
            if binding and binding.conversation_id == target.id:
                if canonical_stamp(db, target.id) != binding.canonical_digest:
                    raise ValueError()
                return None
            if choice["proof"] != proof_for(db, target, binding, record.analysis_summary["extension_device"]):
                raise ValueError()
            refs = provenance(db, target, head["source_id"])
            if not refs:
                raise ValueError()
            roots = {a["path"]: a["root"] for a in head["assets"]}
            matched = 0
            with z.open(INDEX) as f:
                for r in index_rows(f):
                    if matched == len(refs):
                        break
                    fp = hashlib.sha256(json.dumps([r["id"], r["parent"], r["source_path"], r["role"], r["at"], r["sha256"],
                        [(p, roots[p]) for p in r["assets"]]], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                    if (fp, r["role"], r["id"]) != refs[matched]:
                        raise ValueError()
                    matched += 1
            if matched != len(refs):
                raise ValueError()
            # Provenance attests imported bytes; ensure the retained canonical
            # resources still are those bytes, not just same-named files.
            for attachment, asset in db.execute(select(Attachment, AssetObject).join(AssetObject,
                    Attachment.asset_object_id == AssetObject.id).where(Attachment.conversation_id == target.id)):
                member = (attachment.metadata_ or {}).get("archive_path")
                if member not in roots or asset.deleted_at or asset.storage_deleted_at:
                    raise ValueError()
                sha = hashlib.sha256()
                with z.open(member) as f:
                    for chunk in iter(lambda: f.read(256 * 1024), b""):
                        sha.update(chunk)
                if sha.hexdigest() != asset.sha256:
                    raise ValueError()
        _, count, prefix, digest = source_summary(path, matched)
        return target, matched, prefix, count, digest
    except (ValueError, KeyError, TypeError) as exc:
        from app.services.extension_access import extension_error
        raise extension_error(409, "The selected update target changed; choose again.") from exc
