"""No private samples: only independently generated construction/negative controls."""
import json

import pytest

from app.services.adaptive_import.analysis import analyze_documents
from app.services.adaptive_import.contracts import AdaptiveImportError, SourceDocument
from app.services.adaptive_import.profiles import normalize_builtin
from app.services.adaptive_import.reading_presets import PRESETS, match_preset


@pytest.mark.parametrize("key", PRESETS)
def test_portable_recipe_preserves_content_and_roles(key):
    mode, labels, kind, title, fence, keep = PRESETS[key]
    roles = {"you": "You", "chatgpt": "ChatGPT", "ai助手": "AI助手"}
    a, b = (roles.get(r, r) for r in labels)
    fmt = lambda r: "## " + r if kind == "HEADING" else r + ":"
    prose = "# Synthetic" if title else "Retain this introduction"
    sample = f"{prose}\n\n{fmt(a)}\nQuestion\n{fmt(b)}\nAnswer" + ("\n```txt\n## User\n```" if fence else "")
    docs = [SourceDocument("md", "synthetic.md", ".md", sample.encode())]
    if mode == "JSON_MARKDOWN":
        data = {"title": "Synthetic", "messages": [{"role": role, "content": "mirror", "timestamp": "2026-01-01T00:00:00Z"} for role in ("user", "assistant")]}
        docs.append(SourceDocument("json", "synthetic.json", ".json", json.dumps(data).encode()))
    assert match_preset(analyze_documents(docs), docs) == key
    conv, = normalize_builtin(key, docs)
    assert [m.role for m in conv.messages] == ["user", "assistant"]
    assert "Question" in conv.messages[0].display_text and "Answer" in conv.messages[1].display_text
    assert (prose in conv.messages[0].display_text) == keep
    if fence:
        assert "## User" in conv.messages[1].display_text
    if mode == "JSON_MARKDOWN":
        data["messages"].pop(); docs[1] = SourceDocument("json", "synthetic.json", ".json", json.dumps(data).encode())
        with pytest.raises(AdaptiveImportError):
            normalize_builtin(key, docs)


@pytest.mark.parametrize("intro,user,assistant", [("# Synthetic\nUser-authored notes", "user", "assistant"), ("# Synthetic", "User", "Assistant")])
def test_generic_or_meaningful_preamble_does_not_auto_classify(intro,user,assistant):
    docs = [SourceDocument("md", "synthetic.md", ".md", f"{intro}\n## {user}\nOne\n## {assistant}\nTwo".encode())]
    assert match_preset(analyze_documents(docs), docs) is None
