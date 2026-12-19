"""Rebuild only search documents on a newly provisioned recovery database."""
import os
import re
import sys

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.services.search.search_indexer import rebuild_search_documents_for_conversation


def rebuild(name):
    engine = create_engine(os.environ['DATABASE_URL'])
    if not (re.fullmatch(r'core_restore_[0-9a-f]{32}', name) and engine.url.database == name
            and engine.url.host in {'127.0.0.1', '::1', 'localhost'}):
        raise ValueError('A fresh, isolated restore database is required')
    with Session(engine) as db:
        if db.execute(text('SELECT current_database()')).scalar_one() != name:
            raise ValueError('Unexpected database')
        last = None
        while True:
            query = select(Conversation.id).where(Conversation.deleted_at.is_(None)).order_by(Conversation.id).limit(50)
            ids = db.scalars(query.where(Conversation.id > last) if last else query).all()
            if not ids:
                break
            for conversation_id in ids:
                rebuild_search_documents_for_conversation(db, conversation_id)
                db.commit()
            last = ids[-1]


if __name__ == '__main__':
    rebuild(sys.argv[1])
