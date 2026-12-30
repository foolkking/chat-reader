"""Compare the current reading projection with its searchable rows, without writing.

The append path compares message bodies in the database and verifies anchors
against the original blocks. A deep pass also checks vectors and text extracts.
Never return conversation content in the diagnostic result.
"""
from collections import Counter
from dataclasses import dataclass, field
import uuid

from sqlalchemy import Text, and_, func, or_, text
from sqlalchemy.orm import aliased, defer

from app.models.attachment import Attachment, MessageVersionAttachment
from app.models.conversation import Conversation
from app.models.heading import Heading
from app.models.message import Message
from app.models.message_version import MessageVersion
from app.models.render_block import RenderBlock
from app.models.search_document import SearchDocument as Document
from app.services.adaptive_import.disk_counter import heading_counts
from app.services.assets.asset_store import LocalAssetStore
from app.services.search.document_write import _vector
from app.services.toc.toc_builder import _heading_level, _heading_source_rows, _heading_text, _unique_slug


@dataclass
class Differences:
    counts: Counter = field(default_factory=Counter)
    messages: set[uuid.UUID] = field(default_factory=set, repr=False)
    whole: bool = False
    headings: bool = False
    invalid_source: bool = False

    def add(self, category, message_id=None):
        self.counts[category] += 1
        self.headings |= category.startswith('toc.')
        self.invalid_source |= category.startswith('source.')
        if message_id is None or len(self.messages) >= 256 and message_id not in self.messages:
            # This bounds the repair plan, never the number of messages inspected.
            self.whole = True
        elif not self.whole:
            self.messages.add(message_id)


# Match str.strip() for Markdown containing tabs, newlines and Unicode spaces.
_SPACE = ' \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000' + ''.join(
    chr(i) for i in range(0x2000, 0x200b))


def _trim(db, value):
    trim = func.btrim if db.get_bind().dialect.name == 'postgresql' else func.trim
    return trim(value, _SPACE)


def _messages(db, conversation, through, result):
    """An absent version, missing document, duplicate and wrong text are distinct faults."""
    cid = conversation.id
    version = MessageVersion
    scope = [Message.conversation_id == cid, Message.is_deleted.is_(False)]
    if through is not None:
        scope.append(Message.order_key <= through)
    postgres = db.get_bind().dialect.name == "postgresql"
    message, doc = Message, Document
    if postgres:
        # A just-published conversation is absent from planner statistics.
        # A pair of left joins can then rescan its entire document range once
        # per message. Compare the two scoped sets in a single full join, so
        # missing rows on either side and duplicate occurrences remain visible.
        message = aliased(Message, db.query(Message).filter(*scope).subquery())
        documents = db.query(Document, func.row_number().over(
            partition_by=Document.message_id).label('occurrence')).filter(
                Document.conversation_id == cid, Document.document_type == 'message').subquery()
        doc = aliased(Document, documents)
    canonical = func.coalesce(func.nullif(_trim(db, version.plain_text), ''), _trim(db, version.display_text))
    body = _trim(db, message.role + ' ' + canonical)
    wrong_text = or_(doc.plain_text.is_distinct_from(version.plain_text),
                     doc.search_text.is_distinct_from(body))
    wrong_position = or_(doc.order_key.is_distinct_from(message.order_key),
                         doc.turn_index.is_distinct_from(message.turn_index),
                         doc.message_version_id.is_distinct_from(version.id),
                         doc.role.is_distinct_from(message.role),
                         doc.created_at.is_distinct_from(message.created_at),
                         doc.title.is_distinct_from(conversation.display_title),
                         doc.source_type.is_distinct_from(conversation.source_type),
                         doc.source_profile.is_distinct_from(conversation.source_profile),
                         doc.metadata_['block_count'].as_string().cast(Text).is_distinct_from(
                             message.block_count.cast(Text)),
                         doc.metadata_['char_count'].as_string().cast(Text).is_distinct_from(
                             message.char_count.cast(Text)))
    if postgres:
        bad = or_(version.id.is_(None), doc.id.is_(None), wrong_text, wrong_position)
        rows = (db.query(message.id, version.id, doc.id, doc.message_id, wrong_text, bad, documents.c.occurrence)
                .select_from(message)
                .outerjoin(version, and_(version.id == message.current_version_id, version.message_id == message.id))
                .outerjoin(doc, doc.message_id == message.id, full=True)
                .filter(or_(message.id.is_(None), bad, documents.c.occurrence > 1)))
        for mid, vid, did, origin, changed, invalid, occurrence in rows.yield_per(128):
            if mid is None:
                result.add('message.extra', origin)
                continue
            if occurrence and occurrence > 1:
                result.add('message.duplicate', mid)
            if invalid:
                result.add('source.current_version' if not vid else 'message.missing' if not did
                           else 'message.content' if changed else 'message.navigation', mid)
        return
    # SQLite's json_extract returns native numbers, PostgreSQL's ->> returns text.
    rows = (db.query(Message.id, version.id, Document.id, wrong_text)
            .select_from(Message)
            .outerjoin(version, and_(version.id == Message.current_version_id, version.message_id == Message.id))
            .outerjoin(Document, and_(Document.conversation_id == cid, Document.message_id == Message.id,
                                      Document.document_type == 'message'))
            .filter(*scope, or_(version.id.is_(None), Document.id.is_(None), wrong_text, wrong_position)))
    for mid, vid, did, changed in rows.yield_per(128):
        result.add('source.current_version' if not vid else 'message.missing' if not did
                   else 'message.content' if changed else 'message.navigation', mid)
    extras = (db.query(Document.message_id, func.count(Document.id), Message.id)
              .outerjoin(Message, and_(Message.id == Document.message_id, *scope))
              .filter(Document.conversation_id == cid, Document.document_type == 'message')
              .group_by(Document.message_id, Message.id)
              .having(or_(Message.id.is_(None), func.count(Document.id) > 1)))
    for mid, count, current in extras.yield_per(128):
        for _ in range(count - int(current is not None)):
            result.add('message.duplicate' if current else 'message.extra', mid)


def _merge(result, kind, expected, actual):
    """Ordered multiset comparison. Repeated uses of one file are intentional."""
    expected, actual = iter(expected), iter(actual)
    left, right = next(expected, None), next(actual, None)
    previous = None
    while left or right:
        if not right or left and left[0] < right[0]:
            result.add(kind + '.missing', left[1])
            left = next(expected, None)
        elif not left or right[0] < left[0]:
            result.add(kind + ('.duplicate' if right[0] == previous else '.extra'), right[1])
            previous = right[0]
            right = next(actual, None)
        else:
            if left[2] != right[2]:
                result.add(kind + '.content', left[1])
            if left[3] != right[3]:
                result.add(kind + '.navigation', left[1])
            previous = right[0]
            left, right = next(expected, None), next(actual, None)


def _postgres_toc(db, cid, through, result):
    """Compare by block identity, not locale-dependent Python string order.

    Keep the ordinal of every block for the legacy symbol-only fallback, even
    when a preceding empty heading produced no TOC row.
    """
    rows = db.execute(text("""
        SELECT b.mid, b.vid, b.pos, b.idx, b.title, b.level, b.ordinal,
               h.message_id, h.message_version_id, h.order_key, h.block_index,
               h.text, h.level, h.heading_index, h.slug, h.legacy
        FROM (
            SELECT m.id mid,m.current_version_id vid,m.order_key pos,r.id,r.block_index idx,
                   coalesce(nullif(r.data->>'title',''),r.plain_text,'') AS title,
                   r.data->'level' AS level,
                   row_number() OVER (ORDER BY m.order_key,r.block_index)-1 AS ordinal
            FROM messages m JOIN render_blocks r ON r.message_version_id=m.current_version_id
            WHERE m.conversation_id=:cid AND NOT m.is_deleted AND r.block_type='heading'
              AND (CAST(:through AS text) IS NULL OR m.order_key<=:through)
        ) b FULL OUTER JOIN (
            SELECT h.*, h.render_block_id IS NULL AND v.block_builder_version LIKE 'legacy%' AS legacy
            FROM headings h JOIN message_versions v ON v.id=h.message_version_id
            WHERE h.conversation_id=:cid
        ) h
          ON h.render_block_id=b.id
        ORDER BY coalesce(b.pos,h.order_key), coalesce(b.idx,h.block_index), h.heading_index
    """), dict(cid=cid, through=through), execution_options={'yield_per': 64})
    seen = -1
    ordinal = 0
    with heading_counts() as counts:
        for mid, vid, pos, idx, raw, level, index, hmid, hvid, hpos, hidx, body, depth, rank, slug, legacy in rows:
            title = (raw or '').strip()
            if not title or index == seen:
                if legacy and through is not None:
                    # Keep standalone legacy anchors during an ordinary
                    # suffix append. A deep repair cannot reconstruct these.
                    ordinal += 1
                    continue
                if hmid is not None:
                    result.add('source.legacy_heading' if legacy else
                               'toc.duplicate' if index == seen else 'toc.extra', hmid)
                continue
            seen = index
            expected = _unique_slug(title, index, counts)
            if hmid is None:
                result.add('toc.missing', mid)
            else:
                if title != body:
                    result.add('toc.content', mid)
                if (mid, vid, pos, idx, _heading_level({'level': level}), ordinal, expected) != (
                        hmid, hvid, hpos, hidx, depth, rank, slug):
                    result.add('toc.navigation', mid)
                    if hmid != mid:
                        result.add('toc.misplaced', hmid)
            ordinal += 1


def _toc(db, cid, through, result):
    if db.get_bind().dialect.name == 'postgresql':
        return _postgres_toc(db, cid, through, result)

    def source():
        rows = _heading_source_rows(db, cid)
        if through is not None:
            rows = rows.filter(Message.order_key <= through)
        ordinal = 0
        with heading_counts() as counts:
            for index, row in enumerate(rows.yield_per(16)):
                title = _heading_text(row.data, row.plain_text)
                if not title:
                    continue
                slug = _unique_slug(title, index, counts)
                yield ((row.order_key, row.block_index), row.message_id, title,
                       (row.message_id, row.message_version_id, row.render_block_id, ordinal,
                        _heading_level(row.data), slug))
                ordinal += 1

    headings = (db.query(Heading).filter_by(conversation_id=cid)
                .order_by(Heading.order_key, Heading.block_index, Heading.id))
    _merge(result, 'toc', source(), (
        ((h.order_key, h.block_index), h.message_id, h.text,
         (h.message_id, h.message_version_id, h.render_block_id, h.heading_index, h.level,
          h.slug)) for h in headings.yield_per(16)))


def _blocks(db, conversation, through, kind, deep, result, selected=None):
    from app.services.search.search_indexer import _attachment_excerpt, _attachment_rows, _code_text

    cid = conversation.id
    if kind == 'heading':
        rows = db.query(Heading).filter_by(conversation_id=cid).order_by(Heading.message_id, Heading.render_block_id)
        if selected is not None:
            rows = rows.filter(Heading.message_id.in_(selected))
        for h in rows.yield_per(16):
            meta = dict(heading_index=h.heading_index, block_index=h.block_index,
                        render_block_id=str(h.render_block_id) if h.render_block_id else None, slug=h.slug)
            yield ((str(h.message_id), str(h.render_block_id or '')), h.message_id,
                   (conversation.display_title, h.text, f'{h.text} {conversation.display_title}'.strip()),
                   (h.message_version_id, h.order_key, None, None, None, meta))
        return
    if kind == 'code':
        rows = (db.query(Message.id, Message.current_version_id, Message.order_key, Message.turn_index,
                         Message.role, Message.created_at, RenderBlock.id, RenderBlock.block_index,
                         RenderBlock.plain_text, RenderBlock.data)
                .join(RenderBlock, RenderBlock.message_version_id == Message.current_version_id)
                .filter(Message.conversation_id == cid, Message.is_deleted.is_(False), RenderBlock.block_type == 'code')
                .order_by(Message.id, RenderBlock.id))
        if through is not None:
            rows = rows.filter(Message.order_key <= through)
        if selected is not None:
            rows = rows.filter(Message.id.in_(selected))
        for mid, vid, order, turn, role, created, bid, index, plain, data in rows.yield_per(4):
            data = data if isinstance(data, dict) else {}
            code = _code_text(data, plain)
            if code:
                language = str(data.get('language') or 'text')
                meta = dict(block_index=index, render_block_id=str(bid), language=language)
                yield ((str(mid), str(bid)), mid, (conversation.display_title, code, f'{language} {code}'),
                       (vid, order, turn, role, created, meta))
        return
    rows = _attachment_rows(db, cid).order_by(None).order_by(Message.id, Attachment.id, MessageVersionAttachment.id)
    if through is not None:
        rows = rows.filter(Message.order_key <= through)
    if selected is not None:
        rows = rows.filter(Message.id.in_(selected))
    store = LocalAssetStore(initialize=False) if deep else None
    for row in rows:
        try:
            extracted = _attachment_excerpt(row, store=store) if deep else ''
        except (OSError, ValueError):
            result.add('source.unreadable_extract', row.message_id)
            extracted = ''
        body = ' '.join(v for v in (row.display_name, row.original_filename, extracted) if v).strip()
        if not body:
            continue
        meta = dict(attachment_id=str(row.attachment_id), mime_type=row.mime_type)
        if deep:
            meta['derivative_type'] = 'text_extract' if extracted else None
        yield ((str(row.message_id), str(row.attachment_id)), row.message_id,
               (row.display_name, extracted or row.display_name, body),
               (row.message_version_id, row.order_key, row.turn_index, row.role, row.created_at, meta))


def _documents(db, conversation, kind, result, deep, selected=None):
    key = 'attachment_id' if kind == 'attachment' else 'render_block_id'
    rows = (db.query(Document).options(defer(Document.search_tsv))
            .filter_by(conversation_id=conversation.id, document_type=kind)
            .order_by(Document.message_id.asc().nulls_first(),
                      Document.metadata_[key].as_string().asc().nulls_first(), Document.id))
    if selected is not None:
        rows = rows.filter(Document.message_id.in_(selected))
    for row in rows.yield_per(32 if kind == 'heading' else 4):
        meta = dict(row.metadata_) if isinstance(row.metadata_, dict) else {}
        body, plain = row.search_text, row.plain_text
        if kind == 'attachment' and not deep and meta.pop('derivative_type', None) == 'text_extract':
            # A prefix check never reopens the original or the derivative.
            body, plain = body.removesuffix(plain.strip()).rstrip(), row.title
        if (row.source_type, row.source_profile) != (conversation.source_type, conversation.source_profile):
            result.add(kind + '.filter', row.message_id)
        yield ((str(row.message_id or ''), str(meta.get(key) or '')), row.message_id, (row.title, plain, body),
               (row.message_version_id, row.order_key, row.turn_index, row.role, row.created_at, meta))


def heading_search_changed(db, conversation):
    result = Differences()
    _merge(result, 'heading', _blocks(db, conversation, None, 'heading', True, result),
           _documents(db, conversation, 'heading', result, True))
    if result.counts:
        return True
    if db.get_bind().dialect.name != 'postgresql':
        return False
    return db.query(Document.id).filter(
        Document.conversation_id == conversation.id, Document.document_type == 'heading',
        Document.search_tsv.is_distinct_from(_vector(Document.search_text))).first() is not None


def _postgres_candidates(db, conversation, through, *, deep):
    """Keep clean prefixes on the database side. Return only affected message keys.

    A signed multiset preserves duplicate attachment occurrences. The separate
    TOC rows compare blocks to anchors, including anchors with no document.
    Text extracts are checked from the asset store only during a deep review.
    """
    rows = db.execute(text("""
        SELECT DISTINCT mid,kind FROM (
        WITH m AS (
            SELECT id, current_version_id AS vid, role, order_key, turn_index,created_at FROM messages
            WHERE conversation_id=:cid AND NOT is_deleted
              AND (CAST(:through AS text) IS NULL OR order_key<=:through)
        ), b AS (
            SELECT m.*, r.id AS block, r.block_index AS idx,
                   btrim(coalesce(nullif(r.plain_text,''), r.data->>'text', ''), :space) AS body,
                   coalesce(nullif(r.data->>'language',''),'text') AS lang
            FROM m JOIN render_blocks r ON r.message_version_id=m.vid
            WHERE r.block_type='code'
        ), h AS (
            SELECT * FROM headings WHERE conversation_id=:cid
        ), balance(mid, vid, kind, position, turn, role, created, title, plain, body, meta, weight) AS (
            SELECT message_id,message_version_id,'heading',order_key,NULL::integer,NULL::text,NULL::timestamptz,:title,text,
                   btrim(text || ' ' || :title,:space),
                   jsonb_build_object('render_block_id',render_block_id,'block_index',block_index,
                                      'heading_index',heading_index,'slug',slug),1 FROM h
            UNION ALL
            SELECT id,vid,'code',order_key,turn_index,role,created_at,:title,body,lang || ' ' || body,
                   jsonb_build_object('render_block_id',block,'block_index',idx,'language',lang),1
            FROM b WHERE body<>''
            UNION ALL
            SELECT m.id,m.vid,'attachment',m.order_key,m.turn_index,m.role,m.created_at,a.display_name,a.display_name,
                   btrim(concat_ws(' ',nullif(a.display_name,''),nullif(a.original_filename,'')),:space),
                   jsonb_build_object('attachment_id',a.id,'mime_type',o.detected_mime_type)
                     || CASE WHEN :deep THEN jsonb_build_object('derivative_type',NULL) ELSE '{}'::jsonb END,1
            FROM m JOIN message_version_attachments x ON x.message_version_id=m.vid
            JOIN attachments a ON a.id=x.attachment_id AND a.conversation_id=:cid AND a.deleted_at IS NULL
            JOIN asset_objects o ON o.id=a.asset_object_id
            WHERE btrim(a.display_name || a.original_filename,:space)<>''
            UNION ALL
            SELECT message_id,message_version_id,document_type,order_key,turn_index,role,created_at,title,
                   CASE WHEN NOT :deep AND document_type='attachment' AND metadata->>'derivative_type'='text_extract'
                        THEN title ELSE plain_text END,
                   CASE WHEN NOT :deep AND document_type='attachment' AND metadata->>'derivative_type'='text_extract'
                        AND right(search_text,length(btrim(plain_text,:space)))=btrim(plain_text,:space)
                        THEN rtrim(left(search_text,length(search_text)-length(btrim(plain_text,:space))),:space)
                        ELSE search_text END,
                   CASE WHEN NOT :deep AND document_type='attachment' THEN CAST(metadata AS jsonb)-'derivative_type'
                        ELSE CAST(metadata AS jsonb) END,-1
            FROM search_documents WHERE conversation_id=:cid AND document_type IN ('heading','code','attachment')
        )
        SELECT mid,kind FROM balance
        GROUP BY mid,vid,kind,position,turn,role,created,title,plain,body,meta HAVING sum(weight)<>0
        UNION ALL
        SELECT m.id,'attachment' FROM m
          JOIN message_version_attachments x ON x.message_version_id=m.vid
          JOIN attachments a ON a.id=x.attachment_id AND a.conversation_id=:cid AND a.deleted_at IS NULL
          JOIN asset_derivatives e ON e.source_asset_object_id=a.asset_object_id
        WHERE :deep AND e.derivative_type='text_extract' AND e.status='ready'
        UNION ALL
        SELECT message_id,document_type FROM search_documents
        WHERE conversation_id=:cid AND document_type IN ('message','heading','code','attachment')
          AND ((NOT :deep AND search_tsv IS NULL) OR source_type IS DISTINCT FROM :source OR source_profile IS DISTINCT FROM :profile)
        ) AS changed
    """), dict(cid=conversation.id, through=through, space=_SPACE, title=conversation.display_title, deep=deep,
               source=conversation.source_type, profile=conversation.source_profile),
        execution_options={'yield_per': 128})
    yield from rows


def inspect_projection(db, cid, *, through=None, deep=True):
    result = Differences()
    conversation = db.get(Conversation, cid)
    if not conversation or conversation.deleted_at:
        raise ValueError('Conversation unavailable.')
    _messages(db, conversation, through, result)
    if result.invalid_source:
        return result
    _toc(db, cid, through, result)
    candidates = {}
    postgres = db.get_bind().dialect.name == 'postgresql'
    if postgres:
        for mid, kind in _postgres_candidates(db, conversation, through, deep=deep):
            if not deep:
                result.add(kind + '.changed', mid)
                continue
            selected = candidates.setdefault(kind, set())
            if selected is not None:
                if mid is None or len(selected) >= 256:
                    candidates[kind] = None
                else:
                    selected.add(mid)
        if not deep:
            return result
    for kind in ('heading', 'code', 'attachment'):
        if postgres and kind not in candidates:
            continue
        selected = candidates.get(kind)
        _merge(result, kind, _blocks(db, conversation, through, kind, deep, result, selected),
               _documents(db, conversation, kind, result, deep, selected))
    if deep:
        title = ' '.join(v for v in (conversation.title, conversation.display_title,
                                      conversation.first_user_message, conversation.summary) if v)
        rows = db.query(Document).filter_by(conversation_id=cid, document_type='conversation').yield_per(1)
        count = 0
        for row in rows:
            count += 1
            if (row.title, row.plain_text, row.search_text) != (conversation.display_title, title, title):
                result.add('conversation.content')
            if (row.source_type, row.source_profile, row.created_at, row.message_id, row.message_version_id,
                    row.order_key, row.turn_index, row.role, row.metadata_) != (
                    conversation.source_type, conversation.source_profile,
                    conversation.created_at or conversation.imported_at, None, None, None, None, None, {}):
                result.add('conversation.filter')
        if count != int(bool(title.strip())):
            result.add('conversation.count')
    if db.get_bind().dialect.name == 'postgresql':
        bad_vector = (Document.search_tsv.is_distinct_from(_vector(Document.search_text))
                      if deep else Document.search_tsv.is_(None))
        rows = db.query(Document.message_id, Document.document_type).filter(
            Document.conversation_id == cid,
            Document.document_type.in_(('message', 'heading', 'code', 'attachment', 'conversation')
                                       if deep else ('message', 'heading', 'code', 'attachment')), bad_vector)
        for mid, kind in rows.yield_per(128):
            result.add(kind + '.vector', mid)
    return result
