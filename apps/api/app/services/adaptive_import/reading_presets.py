"""Portable, synthetic structural presets. Never reference accounts, samples or grants."""
from __future__ import annotations

from itertools import islice
from io import BytesIO

from .analysis import default_mapping
from .contracts import AdaptiveImportError

# mode, case-folded role labels, boundary, has title, contains a fenced example,
# keep preamble. Fence signatures differentiate reviewed structures from loose prose.
PRESETS = {
    "builtin:ordered-chat-pair-v1": ("JSON_MARKDOWN", ("you", "chatgpt"), "HEADING", True, True, False),
    "builtin:you-chatgpt-headings-v1": ("MARKDOWN", ("you", "chatgpt"), "HEADING", True, True, False),
    "builtin:user-assistant-headings-v1": ("MARKDOWN", ("user", "assistant"), "HEADING", True, False, False),
    "builtin:wo-chatgpt-headings-v1": ("MARKDOWN", ("我", "chatgpt"), "HEADING", True, True, False),
    "builtin:chinese-dialogue-labels-v1": ("MARKDOWN", ("用户", "ai助手"), "LINE_LABEL", False, True, True),
}
NAMES = ("双轨对话 · 顺序配对", "ChatGPT 英文问答", "User / Assistant 轮次", "我与 ChatGPT", "中文行首问答")


def _title_only_preamble(analysis, documents):
    md = next((d for d in documents if d.extension in {".md", ".markdown"}), None)
    candidates = analysis.mapping_candidates.get("markdown", analysis.mapping_candidates).get("boundaries", [])
    if md is None or not candidates:
        return False
    # Keep arbitrary introductory prose out of an IGNORE policy; no private
    # text is added to the signature, database or diagnostics.
    head = candidates[0].get("first_line", 0)
    if not 1 <= head <= 64:
        return False
    with (md.path.open("rb") if md.path is not None else BytesIO(md.content)) as stream:
        preamble = [line.strip().removeprefix(b"\xef\xbb\xbf") for line in islice(stream, head - 1) if line.strip()]
    return len(preamble) == 1 and preamble[0].startswith(b"# ")


def match_preset(analysis, documents):
    if analysis.diagnostics or analysis.mode not in {"MARKDOWN", "JSON_MARKDOWN"}:
        return None
    md = analysis.signature.get("markdown", analysis.signature)
    roles = {str(role).casefold() for role in md.get("role_labels", [])}
    for key, (mode, labels, kind, title, fences, _) in PRESETS.items():
        if (analysis.mode != mode or roles != set(labels) or md.get("boundary") != {
                "kind": kind, "level": 2 if kind == "HEADING" else None} or md.get("has_title") is not title
                or bool(md.get("fence_styles")) != fences):
            continue
        if key == "builtin:user-assistant-headings-v1" and set(md.get("role_labels", [])) != {"user", "assistant"}:
            continue  # Capitalized generic headings also occur in ambiguous document ZIPs.
        if title and not _title_only_preamble(analysis, documents):
            continue
        if mode == "JSON_MARKDOWN":
            js = default_mapping(analysis)["json"]
            spec = js.get("messages", {})
            if (js.get("conversation", {}).get("title") != "$.title" or spec.get("locator") != "$.messages[*]"
                    or spec.get("role") != "$.role" or spec.get("content") != "$.content"
                    or spec.get("timestamp") != "$.timestamp" or spec.get("external_id") is not None
                    or js.get("role_mapping") != {"user": "user", "assistant": "assistant"}):
                continue
        return key
    return None


def mapping_for(key, analysis, documents):
    if match_preset(analysis, documents) != key:
        raise AdaptiveImportError("FORMAT_CHANGED", "The source structure changed. Review the mapping.", layer="normalization")
    mapping = default_mapping(analysis)
    md = mapping.get("markdown", mapping)
    md["noise_rules"] = [{"region": "PREAMBLE", "action": "KEEP" if PRESETS[key][-1] else "IGNORE"}]
    return mapping
