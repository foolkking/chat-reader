"""Source-bound append. All comparisons and writes repeat inside the canonical transaction."""
import hashlib
import json
import uuid
import zipfile
import time
from datetime import datetime, timezone

from sqlalchemy import select, or_, text
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.models.attachment import Attachment
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.reader_extension import ExtensionDevice, ExtensionSource
from app.models.share import Share
from app.services.adaptive_import.reader_package import PROFILE, INDEX, package_header
from app.services.adaptive_import.archive_sources import _artifact_path, verify_archive_sources
from app.services.extension_access import alive, extension_error, principal_for
from app.services.extension_results import write_outcome


def canonical_stamp(db, cid):
    """Bound identity/current revision, order, deletion and local resource changes, not user notes."""
    h = hashlib.sha256()
    for statement in (
        select(Message.id, Message.role, Message.order_key, Message.current_version_id, Message.is_deleted)
          .where(Message.conversation_id == cid).order_by(Message.order_key),
        select(Attachment.id, Attachment.asset_object_id, Attachment.display_name, Attachment.deleted_at, Attachment.status)
          .where(Attachment.conversation_id == cid).order_by(Attachment.id),
    ):
        for row in db.execute(statement.execution_options(yield_per=64)):
            h.update(json.dumps(list(row), default=str, separators=(",",":")).encode() + b"\n")
    return h.hexdigest()


def source_summary(path, before=0):
    """Only called for a validated, retained staged source. Do not read media to check a prefix."""
    from app.services.adaptive_import.reader_package import index_rows
    with zipfile.ZipFile(path) as z:
        head = package_header(z)
        roots = {a["path"]:a["root"] for a in head["assets"]}
        sha = hashlib.sha256((head["lineage"] + "\n").encode())
        count, prefix = 0, sha.hexdigest()
        with z.open(INDEX) as f:
            for r in index_rows(f):
                sha.update(json.dumps([r["id"],r["parent"],r["source_path"],r["role"],r["at"],r["sha256"],
                           [(p, roots[p]) for p in r["assets"]]], ensure_ascii=False, separators=(",",":")).encode() + b"\n")
                count += 1
                if count == before:
                    prefix = sha.hexdigest()
        return head, count, prefix, sha.hexdigest()


def other_source_record(db, owner_id, source_id):
    return db.scalar(select(Conversation.id).where(
        Conversation.owner_user_id == owner_id, Conversation.external_source_id == source_id,
    ).limit(1)) is not None


def cleared_binding_proof(binding, device_id):
    if binding is None or binding.conversation_id is not None:
        return None
    # An incarnation is rotated on every rebind. Even a second deletion of
    # identical content cannot make an earlier user's click current again.
    return hashlib.sha256(f"{binding.id}:{binding.source_digest}:{device_id}".encode()).hexdigest()


def replacement_incarnation(binding, info):
    # Independently queued copies of the same decision can recognize its
    # successor, even if both workers inspected the same cleared original.
    return uuid.uuid5(binding.id, f"rebind:{binding.source_digest}:{info['project_id']}")


def cleared_generation(proof):
    # A read-only import preview can compare generations but cannot supply
    # the token obtained when the device checked the selected source.
    return hashlib.sha256(proof.encode()).hexdigest() if proof else None


class _TailMoved(Exception):
    pass


def inspect(db, record, *, lock=False):
    if not lock:
        return _inspect(db, record)
    # A local insertion can finish while the tail/conversation locks are being
    # acquired. Release this attempt's locks before trying the new tail; never
    # acquire a new message lock after the conversation lock.
    for attempt in range(3):
        try:
            with db.begin_nested():
                return _inspect(db, record, lock=True)
        except _TailMoved:
            pass
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "55P03":
                raise
        # All locks acquired inside the savepoint are released first. In
        # particular, let a structural editor holding Conversation finish.
        time.sleep(0.02 * (attempt + 1))
    if record.status == "processing":
        # Reuse the worker's durable bounded queue backoff. An occupied target
        # is temporary contention, not content ambiguity or fresh user consent.
        from app.services.uploads import UploadLimitError
        raise UploadLimitError("UPLOAD_QUEUE_FULL", "The destination is busy with another write.", status_code=429)
    raise extension_error(409, "The destination is being edited. Check it again.")


def _inspect(db, record, *, lock=False):
    from app.services.feature_policies import get_feature_policy
    grant_id = uuid.UUID(record.analysis_summary["extension_device"])
    stmt = select(ExtensionDevice).where(ExtensionDevice.id == grant_id)
    grant = db.scalar(stmt.with_for_update(read=True) if lock else stmt)
    owner = principal_for(db, grant)
    if owner.id != record.owner_user_id or not alive(grant.expires_at, datetime.now(timezone.utc)) or not get_feature_policy(db).allow_user_import:
        raise extension_error(403, "Import authorization expired.")
    archives = [a for a in record.artifacts if a.source_type == "adaptive_archive"]
    if len(archives) != 1 or not (archives[0].parsed_summary or {}).get("reader_profile") == PROFILE:
        raise extension_error(409, "Reader package was not recognized; nothing was imported.")
    p = _artifact_path(record, archives[0])
    with zipfile.ZipFile(p) as z:
        key = "chatgpt:" + package_header(z)["source_id"]
    if lock and db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key":int.from_bytes(
            hashlib.sha256(f"{owner.id}:{key}".encode()).digest()[:8], "big", signed=True)})
    stmt = select(ExtensionSource).where(ExtensionSource.owner_user_id == owner.id, ExtensionSource.source_key == key)
    binding = db.scalar((stmt.with_for_update() if lock else stmt).execution_options(populate_existing=True))
    head, count, prefix, digest = source_summary(p, binding.message_count if binding else 0)
    cid = binding.conversation_id if binding else None
    statement = select(Conversation).where(Conversation.id == cid, Conversation.owner_user_id == owner.id)
    tail_query = select(Message.id).where(Message.conversation_id == cid, Message.is_deleted.is_(False)
                                         ).order_by(Message.order_key.desc()).limit(1)
    # Match editing/selective append lock order: message before conversation.
    tail = db.scalar(tail_query.with_for_update(of=Message, key_share=True)) if lock and cid else None
    target = db.scalar((statement.with_for_update(nowait=True) if lock else statement)
                       .execution_options(populate_existing=True)) if cid else None
    if lock and cid and db.scalar(tail_query) != tail:
        raise _TailMoved()
    state, reason = "new", None
    if binding:
        if cid is None:
            state = "conflict"
            if other_source_record(db, owner.id, head["source_id"]):
                reason = "other_source_record"
            elif count != binding.message_count or digest != binding.source_digest:
                reason = "source_changed"
            else:
                reason = "cleared_target"
        elif not target or target.status != "active" or target.deleted_at:
            state, reason = "conflict", "target_unavailable"
        elif count == binding.message_count and digest == binding.source_digest:
            state = "unchanged"
        elif count <= binding.message_count or prefix != binding.source_digest or head["lineage"] != "tree":
            state, reason = "conflict", "source_changed"
        else:
            state = "append"
    elif other_source_record(db, owner.id, head["source_id"]):
        state, reason = "conflict", "other_source_record"
    from app.services.extension_targets import selected
    try:
        recovery = selected(db, record, binding, p, lock=lock)
    except StarletteHTTPException as exc:
        if exc.status_code != 409:
            raise
        # Observation must remain useful after a target is edited/deleted.
        # The write path uses the same conflict receipt: an old append fails,
        # but a NEW explicit separate-copy decision can still resolve the task.
        recovery = None
        state, reason = "conflict", "update_target_changed"
    previous = binding.message_count if binding else 0
    if recovery:
        target, previous, prefix, count, digest = recovery
        cid = target.id
        state, reason = ("unchanged" if count == previous else "append"), None
    if state == "append":
        from app.services.extension_append import counts
        _, changed = counts(db, cid, p, previous)
        if changed:
            state, reason = "conflict", "source_changed"
    shares = []
    if state == "append":
        shares = sorted(str(v) for v in db.scalars(select(Share.id).where(Share.conversation_id == cid,
            Share.scope == "conversation", Share.content_mode == "live", Share.revoked_at.is_(None),
            or_(Share.expires_at.is_(None), Share.expires_at > datetime.now(timezone.utc)))))
    summary = record.analysis_summary or {}
    destination = (summary.get("commit_options") or {}).get("project_id", summary.get("target_project_id"))
    source_proof = hashlib.sha256(json.dumps([key, digest, archives[0].sha256,
        (archives[0].parsed_summary or {}).get("classification_version"), destination]).encode()).hexdigest()
    review_inputs = [str(record.id), source_proof, state, str(cid),
                     binding.source_digest if binding else None, shares, head["partial"]]
    from app.services.adaptive_import.reentry import REVIEW_EPOCH
    if summary.get(REVIEW_EPOCH):
        review_inputs.append(summary[REVIEW_EPOCH])
    if recovery:
        review_inputs.append(summary["extension_target"])
    prior_decision = summary.get("extension_decision") or {}
    if reason and (not prior_decision or "rebind" in prior_decision):
        review_inputs.extend([reason, str(binding.id) if binding else None])
    receipt = hashlib.sha256(json.dumps(review_inputs).encode()).hexdigest()
    # The private binding still contributes to the receipt; it is not permission
    # to offer a link to a removed or no-longer-owned conversation.
    openable = target.id if target is not None and target.deleted_at is None else None
    source_key = hashlib.sha256(("Reader source v1\0" + head["source_id"]).encode()).hexdigest()
    targets = None
    if reason in ("other_source_record", "update_target_changed"):
        from app.services.extension_targets import candidates
        targets = candidates(db, owner.id, head["source_id"], binding, grant_id)
    return (dict(action=state, **({"reason": reason} if reason else {}), project_id=destination, source_key=source_key,
                 **({"targets": targets} if targets is not None else {}),
                 **({"cleared_generation": cleared_generation(cleared_binding_proof(binding, grant_id))} if reason == "cleared_target" else {}),
                 conversation_id=openable, live_share=bool(shares), partial=head["partial"],
                 **({"recovered_target": True, "target_proof": summary["extension_target"]["proof"]} if recovery else {}),
                 messages=count, previous=previous, receipt=receipt,
                 source_proof=source_proof), key, digest, binding, target)


def persist(db, record, artifacts, draft, progress, verified):
    from app.services.canonical import persistence as cp
    from app.services.conversation_revision import bump_offline_revision
    verify_archive_sources(record, verified)
    info, key, digest, binding, target = inspect(db, record, lock=True)
    record.analysis_summary = {**record.analysis_summary, "extension_source_digest": digest}
    decision = (record.analysis_summary or {}).get("extension_decision") or {}
    # Another worker may just have applied exactly this immutable source. This
    # transition writes nothing to the conversation; never substitute a new
    # target for a reviewed append or silently resolve a conflict/separate copy.
    if (info["action"] == "unchanged" and not decision.get("separate") and decision.get("receipt")
            and decision.get("source_proof") == info["source_proof"]
            and (decision.get("approved_action") == "new" or decision.get("approved_action") == "append"
                 and decision.get("approved_target") == str(target.id)
                 or decision.get("rebind") and decision.get("successor") == str(binding.id))
            and (not info["partial"] or decision.get("accept_partial"))):
        write_outcome(db, record, target, "unchanged", 0, info["partial"])
        return target, False, False
    if (decision.get("receipt") != info["receipt"] or info["partial"] and not decision.get("accept_partial")
            or info["live_share"] and not decision.get("accept_share")):
        raise cp.CommitImportError("Source, authorization or sharing changed. Review this import again.")
    copy = decision.get("separate") is True
    added = 0
    rebind = decision.get("rebind")
    if rebind and (copy or info.get("reason") != "cleared_target" or
                   rebind != cleared_binding_proof(binding, record.analysis_summary["extension_device"])):
        raise cp.CommitImportError("The cleared source or its destination has changed.")
    if (copy or bool(rebind)) != (info["action"] == "conflict"):
        raise cp.CommitImportError("The source no longer matches the reviewed save action.")
    if info.get("recovered_target"):
        if binding is None:
            binding = ExtensionSource(owner_user_id=record.owner_user_id, source_key=key)
        else:
            binding.id = uuid.uuid5(binding.id, "target:" + str(target.id))
        binding.conversation_id = target.id
    if info["action"] == "new" or copy or rebind:
        target = cp._persist_conversation(record, artifacts, draft, db, progress_callback=progress,
              total_messages=len(draft.messages), verified_archive_sources=verified)
        if rebind:
            binding.id = replacement_incarnation(binding, info)
            binding.conversation_id = target.id
        elif not copy:
            binding = ExtensionSource(owner_user_id=record.owner_user_id, source_key=key, conversation_id=target.id)
        attach_project = True
    elif info["action"] == "unchanged":
        if info.get("recovered_target"):
            binding.source_digest, binding.canonical_digest = digest, canonical_stamp(db, target.id)
            binding.message_count = info["messages"]
            db.add(binding)
        write_outcome(db, record, target, "unchanged", 0, info["partial"])
        return target, False, False
    else:
        from app.services.extension_append import append
        archive = next(a for a in record.artifacts if a.source_type == "adaptive_archive")
        added = append(db, record, target, draft, _artifact_path(record, archive),
                       info["previous"], progress, verified)
        if added:
            target.updated_at = datetime.now(timezone.utc)
            bump_offline_revision(target)
        attach_project = False
    if not copy:
        db.flush()
        binding.source_digest, binding.canonical_digest = digest, canonical_stamp(db, target.id)
        binding.message_count = info["messages"]
        db.add(binding)
    write_outcome(db, record, target, "separate_copy" if copy else "created" if attach_project else "appended" if added else "unchanged",
                  info["messages"] if attach_project else added, info["partial"])
    return target, attach_project, bool(attach_project or added)
