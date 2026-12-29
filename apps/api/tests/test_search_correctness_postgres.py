"""Literal-query correctness on the real PostgreSQL candidate branch."""
import os
import uuid
import time
import tracemalloc

import pytest
from sqlalchemy.orm import Session
from sqlalchemy import event, text

from app.models.conversation import Conversation
from app.models.search_document import SearchDocument
from app.services.ownership import LEGACY_OWNER_USER_ID
from app.services.search.search_service import search
from test_import_profile_postgres import isolated_schema  # noqa: F401

pytestmark = pytest.mark.skipif(
    os.environ.get("SETTINGS_POSTGRES_INTEGRATION") != "1",
    reason="requires explicitly selected disposable PostgreSQL",
)


def test_personal_and_annotation_vectors_are_written_once_and_repaired_on_demand(isolated_schema):
    from app.models.annotation import ConversationAnnotation, ConversationNotebook
    from app.services.search.annotation_indexer import sync_annotation_document
    from app.services.search.personal_content_indexer import sync_personal_content

    engine, migrate = isolated_schema
    migrate("head")
    writes = []

    @event.listens_for(engine, "after_cursor_execute")
    def count_writes(connection, cursor, statement, parameters, context, many):
        sql = " ".join(statement.lower().split())
        if sql.startswith(("insert into search_documents", "update search_documents", "delete from search_documents")):
            writes.append((cursor.rowcount, "to_tsvector" in sql))

    with Session(engine, autoflush=False) as db:
        conversation = Conversation(owner_user_id=LEGACY_OWNER_USER_ID, title="Synthetic", display_title="Synthetic",
            source_type="manual", source_profile="manual", parser_version="test", description_markdown="descriptionfirst")
        db.add(conversation)
        db.flush()
        notebook = ConversationNotebook(conversation_id=conversation.id, subject_key=str(LEGACY_OWNER_USER_ID),
            title="Notebook", blocks=[{"markdown": "notebookfirst"}])
        annotation = ConversationAnnotation(conversation_id=conversation.id, subject_key=str(LEGACY_OWNER_USER_ID),
            comment_markdown="commentfirst", quote="selected")
        db.add_all([notebook, annotation])
        db.flush()
        sync_personal_content(db, conversation)
        assert sync_annotation_document(db, annotation) == "created"
        db.commit()
        assert writes == [(1, True)] * 3
        writes.clear()
        sync_personal_content(db, conversation)
        assert sync_annotation_document(db, annotation) == "skipped"
        assert not writes

        annotation.color = "blue"
        assert sync_annotation_document(db, annotation) == "updated"
        assert writes == [(1, False)]
        writes.clear()
        annotation.comment_markdown = "commentsecond"
        notebook.blocks = [{"markdown": "notebooksecond"}]
        db.flush()
        sync_personal_content(db, conversation)
        assert sync_annotation_document(db, annotation) == "updated"
        assert writes == [(1, True)] * 2
        vectors = text("SELECT document_type FROM search_documents "
                       "WHERE search_tsv @@ plainto_tsquery('simple', :word)")
        for term, kind in (("notebooksecond", "notebook"), ("commentsecond", "annotation"),
                           ("descriptionfirst", "description"), ("selected", "annotation")):
            assert db.scalars(vectors, {"word": term}).all() == [kind]
        for term in ("notebookfirst", "commentfirst"):
            assert not db.scalars(vectors, {"word": term}).all()

        db.execute(text("UPDATE search_documents SET search_tsv = NULL WHERE document_type <> 'notebook'"))
        writes.clear()
        sync_personal_content(db, conversation)
        assert sync_annotation_document(db, annotation) == "updated"
        assert writes == [(1, True)] * 2
        assert db.scalar(text("SELECT count(*) FROM search_documents WHERE search_tsv IS NOT NULL")) == 3
        annotation.is_deleted = True
        conversation.description_markdown = None
        sync_personal_content(db, conversation)
        assert sync_annotation_document(db, annotation) == "deleted"
        assert db.scalars(text("SELECT document_type FROM search_documents")).all() == ["notebook"]
        db.rollback()
        assert db.scalars(vectors, {"word": "commentfirst"}).all() == ["annotation"]
        assert db.scalars(vectors, {"word": "notebookfirst"}).all() == ["notebook"]
        assert db.scalars(vectors, {"word": "descriptionfirst"}).all() == ["description"]


def test_rename_updates_each_changed_row_once_and_preserves_attachment_names(isolated_schema):
    from app.services.search.document_write import sync_conversation_title

    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        conversation = Conversation(owner_user_id=LEGACY_OWNER_USER_ID, title="Old", display_title="Old",
            first_user_message="preamble", summary="synopsis", source_type="manual",
            source_profile="manual", parser_version="test")
        db.add(conversation)
        db.flush()
        for kind, title in (("conversation", "Old"), ("message", None), ("attachment", "file.pdf"),
                            ("heading", "NewTitle")):
            db.add(SearchDocument(conversation_id=conversation.id, document_type=kind, title=title,
                                  plain_text=kind, search_text=kind))
        db.flush()
        writes = []

        @event.listens_for(engine, "after_cursor_execute")
        def track(connection, cursor, statement, parameters, context, many):
            if statement.lower().startswith("update search_documents"):
                writes.append(cursor.rowcount)

        conversation.title = conversation.display_title = "NewTitle"
        sync_conversation_title(db, conversation)
        assert writes == [1, 1]
        writes.clear()
        sync_conversation_title(db, conversation)
        assert sum(writes) == 0
        db.commit()
        assert dict(db.execute(text("SELECT document_type, title FROM search_documents")).all()) == {
            "conversation": "NewTitle", "message": "NewTitle", "heading": "NewTitle", "attachment": "file.pdf",
        }
        assert db.scalar(text("SELECT count(*) FROM search_documents WHERE document_type = 'conversation' "
                              "AND search_tsv @@ to_tsquery('simple', 'newtitle & preamble & synopsis')")) == 1
        assert db.scalar(text("SELECT search_text FROM search_documents WHERE document_type = 'message'")) == "message"


def test_literal_wildcards_do_not_expand_through_postgres_fts_or_like(isolated_schema) -> None:
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        conversation = Conversation(
            owner_user_id=LEGACY_OWNER_USER_ID,
            title="Synthetic literal-query corpus",
            display_title="Synthetic literal-query corpus",
            source_type="manual",
            source_profile="manual",
            parser_version="synthetic-search-correctness",
        )
        db.add(conversation)
        db.flush()
        literals = [
            ("token_under_score", "tokenXunderXscore"),
            ("37%", "37x"),
            (r"left\right", "leftXright"),
        ]
        expected_ids = {}
        for literal, decoy in literals:
            for text in (literal, decoy):
                document_id = uuid.uuid4()
                db.add(SearchDocument(
                    id=document_id,
                    conversation_id=conversation.id,
                    document_type="message",
                    plain_text=text,
                    search_text=text,
                    metadata_={},
                ))
                if text == literal:
                    expected_ids[literal] = document_id
        db.commit()

        for query, document_id in expected_ids.items():
            page = search(
                db, query, conversation_id=conversation.id, document_type="message", limit=20, offset=0,
            )
            assert page.total == 1
            assert [item.document_id for item in page.items] == [document_id]


def test_search_page_materializes_only_page_bodies(isolated_schema):
    engine, migrate = isolated_schema
    migrate("head")
    with Session(engine) as db:
        conversation = Conversation(owner_user_id=LEGACY_OWNER_USER_ID, title="Synthetic",
            display_title="Synthetic", source_type="manual", source_profile="manual", parser_version="test")
        db.add(conversation)
        db.flush()
        db.bulk_insert_mappings(SearchDocument, [{
            "id": uuid.uuid4(), "conversation_id": conversation.id, "document_type": "message",
            "plain_text": "boundedneedle " + "synthetic " * 2048,
            "search_text": "boundedneedle", "metadata_": {},
        } for _ in range(1000)])
        db.commit()
    loaded = []
    def observe(_session, row):
        if isinstance(row, SearchDocument):
            loaded.append(row.id)
    with Session(engine) as db:
        event.listen(db, "loaded_as_persistent", observe)
        tracemalloc.start()
        started = time.perf_counter()
        try:
            result = search(db, "boundedneedle", limit=20, offset=20)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert result.total == 1000 and result.has_more
        assert len(result.items) == 20 and len(loaded) == 20
        print(f"Synthetic search: candidates=1000 loaded_bodies={len(loaded)} "
              f"elapsed_ms={(time.perf_counter() - started)*1000:.1f} python_peak_bytes={peak}")
