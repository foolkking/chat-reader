"""Dependency proofs for the existing two fenced execution slots.

Unknown work remains serial. This is not parser permission: only the original
checksummed small-plugin proof may bypass the parser's exclusive admission.
"""
from dataclasses import dataclass
import uuid

from sqlalchemy import func, text

from app.models.conversation import Conversation
from app.models.message import Message
from app.services import extension_parallel as plugin

MIB = 1024**2


@dataclass(frozen=True)
class Footprint:
    task_id: uuid.UUID
    owner_id: uuid.UUID | None
    reads: frozenset
    writes: frozenset
    workspace: int


def signature(db, kind, task):
    proven = plugin.signature(db, kind, task)
    if proven is not None:
        return proven
    if kind != 'job' or (task.payload or {}).get('parallel_disabled'):
        return None
    payload = task.payload or {}
    job_type = task.job_type
    if job_type not in {'conversation_export', 'conversation_derived_rebuild', 'toc_refresh'}:
        return None
    try:
        cid = uuid.UUID(str(payload.get('conversation_id')))
    except ValueError:
        return None
    conversation = db.query(Conversation.id).filter(Conversation.id == cid,
        Conversation.owner_user_id == task.owner_user_id, Conversation.deleted_at.is_(None)).first()
    if conversation is None:
        return None
    canonical, indexes = ('canonical', cid), ('indexes', cid)
    reads, writes = {canonical}, set()
    if job_type == 'conversation_export':
        # Context serializes canonical messages and its own repeatable-read
        # snapshot. CR/offline exports also consume derived structures: keep
        # them serial until their separate consistency proof is established.
        if payload.get('export_format') != 'context_package':
            return None
    elif job_type == 'conversation_derived_rebuild':
        if payload.get('rebuild_versions', True):
            return None
        writes.add(indexes)
        if task.phase != 'rebuilding_indexes':
            writes.add(canonical)  # statistics are committed before this phase
    else:
        if payload.get('section_scope', 'current_conversation') != 'current_conversation':
            return None
        writes.add(indexes)
    largest, total = db.query(func.max(Message.char_count), func.sum(Message.char_count)).filter(
        Message.conversation_id == cid, Message.is_deleted.is_(False)).one()
    # Planning is metadata-only. Allow for Unicode/JSON and one bounded read
    # batch, without pretending a large export can never exhaust the machine.
    workspace = 64*MIB + min(int(total or 0), 8*int(largest or 0))*8
    return Footprint(task.id, task.owner_user_id, frozenset(reads), frozenset(writes), workspace)


def independent(left, right):
    if not isinstance(left, Footprint) or not isinstance(right, Footprint):
        return bool(left and right and not isinstance(left, Footprint)
                    and not isinstance(right, Footprint) and plugin.independent(left, right))
    return (left.task_id != right.task_id and not left.writes.intersection(right.reads | right.writes)
            and not right.writes.intersection(left.reads | left.writes))


def has_headroom(left, right):
    if not isinstance(left, Footprint) or not isinstance(right, Footprint):
        return plugin.has_headroom()
    available, total = plugin.available_memory_bytes(), plugin.effective_total_memory_bytes()
    # The running interpreter is already charged to available memory; reserve
    # only its potential workspace growth, plus the new interpreter and safety.
    required = 128*MIB + 96*MIB + left.workspace + right.workspace
    return total is not None and total >= 640*MIB and available is not None and available >= required


def under_pressure():
    available = plugin.available_memory_bytes()
    return available is not None and available < 128*MIB


def can_defer(task):
    """Only replayable derived work / unpublished exports may yield a slot."""
    payload = task.payload or {}
    return (task.job_type == 'conversation_export' and payload.get('export_format') == 'context_package'
            or task.job_type == 'conversation_derived_rebuild' and payload.get('rebuild_versions') is False
            or task.job_type == 'toc_refresh' and payload.get('section_scope', 'current_conversation') == 'current_conversation')


def host_allows_parallel(db):
    # Query scalar columns, not the settings service's full mapper closure, in
    # the idle supervisor. A missing row uses the documented fresh default.
    return db.scalar(text('SELECT maximum_background_tasks FROM instance_feature_policies WHERE id=1')) != 1


def policy_allows(db, left, right):
    owners = {getattr(left, 'owner_id', left[1] if isinstance(left, tuple) else None),
              getattr(right, 'owner_id', right[1] if isinstance(right, tuple) else None)}
    if not host_allows_parallel(db):
        return False  # the host-wide cap applies even to two different owners
    if len(owners) > 1:
        return True
    owner = next(iter(owners))
    override = db.scalar(text('SELECT background_tasks FROM user_limit_overrides WHERE user_id=:owner'),
                         {'owner': owner.hex if db.get_bind().dialect.name == 'sqlite' else owner}) if owner else None
    return override != 1
