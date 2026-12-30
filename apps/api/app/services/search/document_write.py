"""Keep small, individually edited search rows in sync in one write per row."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import bindparam, case, func, literal_column, or_
from sqlalchemy.orm import Session, defer, load_only
from sqlalchemy.sql.elements import ColumnElement

from app.models.conversation import Conversation
from app.models.import_record import utc_now
from app.models.search_document import SearchDocument


def _vector(body: str | ColumnElement[str]):
    return func.to_tsvector(literal_column("'pg_catalog.simple'::regconfig"), body)


def _same_value(old, new) -> bool:
    # SQLite drops tzinfo on round trip. Application timestamps are UTC.
    if isinstance(old, datetime) and isinstance(new, datetime):
        if old.tzinfo is None:
            old = old.replace(tzinfo=timezone.utc)
        if new.tzinfo is None:
            new = new.replace(tzinfo=timezone.utc)
    return old == new


def sync_text_document(db: Session, document_id: uuid.UUID, kind: str, values: dict | None) -> str:
    """The caller owns flush/rollback. Avoid reading a potentially large vector."""
    if values is None:
        row = db.get(SearchDocument, document_id, options=[load_only(SearchDocument.document_type)])
        if row is None or row.document_type != kind:
            return "skipped"
        db.delete(row)
        return "deleted"

    result = db.query(SearchDocument, SearchDocument.search_tsv.is_(None)).options(
        defer(SearchDocument.search_tsv),
    ).filter(SearchDocument.id == document_id).one_or_none()
    postgres = db.get_bind().dialect.name == "postgresql"
    if result is None:
        row = SearchDocument(id=document_id, document_type=kind)
        db.add(row)
        refresh = postgres
        action = "created"
    else:
        row, missing_vector = result
        if row.document_type != kind:
            raise ValueError(f"Search document id collision for {kind}")
        refresh = postgres and (missing_vector or row.search_text != values["search_text"])
        if not refresh and all(_same_value(getattr(row, key), value) for key, value in values.items()):
            return "skipped"
        action = "updated"
    for name, value in values.items():
        setattr(row, name, value)
    if refresh:
        row.search_tsv = _vector(values["search_text"])
    row.indexed_at = utc_now()
    return action


def sync_conversation_title(db: Session, conversation: Conversation) -> None:
    """Both the conversation and headings embed the title in their search text."""
    documents = db.query(SearchDocument).filter(SearchDocument.conversation_id == conversation.id)
    title = conversation.display_title
    changed_title = SearchDocument.title.is_distinct_from(title)
    heading = SearchDocument.document_type == "heading"
    heading_body = func.trim(SearchDocument.plain_text + " " + title)
    updates = {
        SearchDocument.title: title,
        SearchDocument.search_text: case((heading, heading_body), else_=SearchDocument.search_text),
    }
    if db.get_bind().dialect.name == "postgresql":
        updates[SearchDocument.search_tsv] = case((heading, _vector(heading_body)), else_=SearchDocument.search_tsv)
    documents.filter(
        SearchDocument.document_type.notin_(("attachment", "conversation")), changed_title,
    ).update(updates, synchronize_session=False)
    title_text = " ".join(part for part in (
        conversation.title, title, conversation.first_user_message, conversation.summary,
    ) if part)
    # The first user message can be large. Reuse its bound parameter in the
    # comparison, both text columns and the vector expression.
    body = bindparam("title_document_text", title_text)
    values = {SearchDocument.title: title, SearchDocument.plain_text: body, SearchDocument.search_text: body}
    changed = [changed_title, SearchDocument.search_text != body, SearchDocument.plain_text != body]
    if db.get_bind().dialect.name == "postgresql":
        values[SearchDocument.search_tsv] = _vector(body)
        changed.append(SearchDocument.search_tsv.is_(None))
    documents.filter(SearchDocument.document_type == "conversation", or_(*changed)).update(
        values, synchronize_session=False,
    )
