"""Streaming equivalent of the Reader's complete-turn grouping."""

from app.models.message import STANDALONE_ANSWER

QUESTION_ROLES = {"user", "human", "prompt"}


class TurnCounter:
    """Track both grouping rules until we know if the stream has a question."""

    __slots__ = ("_by_question", "_by_index", "_has_question", "_previous_index", "_standalone")

    def __init__(self):
        self._by_question = self._by_index = 0
        self._has_question = self._standalone = False
        self._previous_index = None

    def add(self, message, *, new_source=False) -> int:
        """Return the one-based ordinal for newly authored question/answer rows."""
        question = message.role.lower() in QUESTION_ROLES
        standalone = message.role == "assistant" and message.author_label == STANDALONE_ANSWER
        boundary = not self._by_question or standalone or self._standalone
        if question or boundary:
            self._by_question += 1
        index = message.turn_index
        if boundary or new_source or index is None or index != self._previous_index:
            self._by_index += 1
        self._has_question |= question
        self._previous_index = index
        self._standalone = standalone
        return self._by_question

    @property
    def count(self) -> int:
        return self._by_question if self._has_question else self._by_index


def count_turns(messages) -> int:
    counter = TurnCounter()
    for message in messages:
        counter.add(message)
    return counter.count


def renumbered_turns(messages):
    """Reindex an existing sequence without losing answer-only boundaries.

    Unlike a spool, the edit/merge plan is already materialized. Look ahead
    before assigning the first index because a later prompt changes the rule.
    Original indices are local to each source of a merge.
    """
    by_question = any(m.role.lower() in QUESTION_ROLES for m in messages)
    counter = TurnCounter()
    previous_source = None
    for message in messages:
        source = getattr(message, "source_conversation_id", None)
        ordinal = counter.add(message, new_source=source != previous_source)
        previous_source = source
        if not by_question:
            yield counter.count
        else:
            yield ordinal if message.role in {"user", "assistant"} else None
