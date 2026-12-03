"""Nested append parsing must recheck memory without acquiring its own slot."""
from contextlib import contextmanager
from types import SimpleNamespace
import uuid
import pytest
from app.services.adaptive_import import memory_budget as budget
from app.services import uploads


@pytest.mark.parametrize("case", ["same", "low_memory", "different_record", "different_session", "different_stage"])
def test_normal_append_admission_is_scoped_and_rechecks_headroom(monkeypatch, case):
    record = SimpleNamespace(id=uuid.uuid4(), artifacts=[])
    db, other = object(), SimpleNamespace(id=uuid.uuid4(), artifacts=[])
    calls, checks = [], []
    for name in ("bounded_markdown_session", "bounded_zip_session"):
        monkeypatch.setattr(budget, name, lambda _: False)
    monkeypatch.setattr(budget, "process_resident_memory_bytes", lambda: None)
    monkeypatch.setattr(uploads, "available_memory_bytes", lambda: 1024**3)
    @contextmanager
    def acquire(sizes, **kwargs):
        calls.append((list(sizes), kwargs))
        yield
    monkeypatch.setattr(uploads, "bounded_analysis_admission_sync", acquire)
    monkeypatch.setattr(uploads, "_memory_is_available", lambda amount: checks.append(amount) is None and case != "low_memory")
    with budget.import_analysis_admission(db, record, stage="commit", force_memory_check=True, sizes=[1]):
        nested = budget.import_analysis_admission(
            object() if case == "different_session" else db, other if case == "different_record" else record,
            stage="analysis" if case == "different_stage" else "commit", force_memory_check=True, sizes=[2])
        if case == "low_memory":
            with pytest.raises(uploads.UploadLimitError):
                with nested:
                    pytest.fail("Parsing entered after failed memory admission")
        else:
            with nested:
                pass
    assert len(calls) == (1 if case in {"same", "low_memory"} else 2)
    assert len(checks) == (1 if case in {"same", "low_memory"} else 0)
    if checks:
        assert checks[0] == uploads._required_analysis_memory_bytes([2], budget.get_settings())
    assert budget._normal_admission.get() is None
