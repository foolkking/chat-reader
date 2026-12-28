"""Measured work for the current import attempt. Message counts stay canonical."""
from collections.abc import Callable


class CommitProgress:
    """Adapt the existing four-argument writer callback for worker telemetry."""

    def __init__(self, publish: Callable):
        self.publish = publish

    def __call__(self, phase: str, percent: int, processed: int, total: int) -> None:
        self.publish(phase, percent, processed, total)

    def checking_draft(self, done: int, total: int) -> None:
        if 0 <= done <= total:
            self.publish("checking_draft", 4 + 3 * done // max(1, total), 0, total, (done, total))

    def source_counter(self, size: int, messages: int):
        read = 0

        def advance(count: int) -> None:
            nonlocal read
            read += count
            if 0 <= read <= size:
                self.publish("checking_sources", 7 + 3 * read // max(1, size), 0, messages, (read, size))

        advance(0)
        return advance


def commit_units(record):
    """Only expose counts produced by this attempt, never arbitrary draft metadata."""
    if record.status != "processing" or record.session_state != "IMPORTING":
        return None
    if getattr(record, "phase", None) not in ("checking_sources", "checking_draft", "saving_attachments", "search"):
        return None
    summary = getattr(record, "draft_summary", None)
    data = summary.get("commit_units") if isinstance(summary, dict) else None
    if (not isinstance(data, dict) or type(data.get("attempt")) is not int
            or data["attempt"] != getattr(record, "attempt_count", None) or data.get("phase") != record.phase):
        return None
    done, total = data.get("done"), data.get("total")
    if record.phase == "search":
        # Each message may yield multiple documents. No second full scan just
        # to determine a denominator before indexing.
        return {"stage": "search", "done": done} if total is None and type(done) is int and 0 < done < 2**53 else None
    if type(done) is not int or type(total) is not int or not 0 <= done <= total <= 2**53 - 1 or total == 0:
        return None
    return {"stage": record.phase, "done": done, "total": total}
