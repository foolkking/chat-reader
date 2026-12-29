"""Owner-only notebook/description search, maintained in the writing transaction."""
import uuid

from sqlalchemy.orm import Session

from app.models.annotation import ConversationNotebook
from app.models.conversation import Conversation
from app.services.search.document_write import sync_text_document

NAMESPACE = uuid.UUID("0ccbbfa4-333e-440f-9734-8f507d826b9d")


def sync_personal_content(db: Session, conversation: Conversation) -> None:
    subject = str(conversation.owner_user_id) if conversation.owner_user_id else "local:default"
    notebook = db.query(ConversationNotebook).filter(
        ConversationNotebook.conversation_id == conversation.id,
        ConversationNotebook.subject_key == subject,
        ConversationNotebook.is_conflict.is_(False),
    ).first()
    notebook_text = "\n".join(
        [notebook.title or ""] + [str(block.get("markdown") or "") for block in notebook.blocks if isinstance(block, dict)]
    ) if notebook else ""
    for kind, body in (("description", conversation.description_markdown or ""), ("notebook", notebook_text)):
        document_id = uuid.uuid5(NAMESPACE, f"{conversation.id}:{kind}")
        if conversation.deleted_at or not body.strip():
            sync_text_document(db, document_id, kind, None)
            continue
        sync_text_document(db, document_id, kind, dict(
            conversation_id=conversation.id,
            title=conversation.display_title, plain_text=body, search_text=body,
            source_type=conversation.source_type, source_profile=conversation.source_profile,
            created_at=notebook.updated_at if kind == "notebook" and notebook else conversation.updated_at,
            metadata_={"subject_key": subject},
        ))
    db.flush()
