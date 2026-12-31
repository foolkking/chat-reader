from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.import_profile import ImportProfile, ImportProfileRevision
from app.services.adaptive_import.profile_access import available_revisions, canonical_profile_id, grant_revision, personal_name, visible_profile
from app.services.adaptive_import.profile_identity import configuration_digest_v1, normalize_mapping_v1, verification_summary_v1
from app.services.adaptive_import.reading_presets import NAMES, PRESETS, mapping_for, match_preset
from app.services.adaptive_import.analysis import default_mapping, analyze_documents
from app.services.adaptive_import.normalization import _draft_conversation, _draft_message
from app.services.adaptive_import.contracts import AdaptiveImportError, AnalysisResult, MatchResult, SourceDocument
from app.schemas.source_profile import SourceProfile

MATCHER_VERSION = "adaptive-matcher-v1"

_FORMAT_EXPORTS = {
    "CanJsonParseError": "app.services.import_pipeline.canjson_parser",
    "parse_canjson_v1": "app.services.import_pipeline.canjson_parser",
    "parse_canjson_v2": "app.services.import_pipeline.canjson_parser",
    "align_exporter_sources": "app.services.import_pipeline.exporter_aligner",
    "ExporterJsonParseError": "app.services.import_pipeline.exporter_json_parser",
    "parse_exporter_json": "app.services.import_pipeline.exporter_json_parser",
    "ExporterMarkdownPairingError": "app.services.import_pipeline.exporter_markdown_parser",
    "parse_exporter_markdown": "app.services.import_pipeline.exporter_markdown_parser",
    "detect_source_profile": "app.services.import_pipeline.source_detector",
}


def __getattr__(name: str):
    # ZIP profile selection needs no unselected legacy parser implementation.
    if name in _FORMAT_EXPORTS:
        from importlib import import_module

        value = getattr(import_module(_FORMAT_EXPORTS[name]), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass(frozen=True)
class BuiltinProfile:
    key: str
    name: str
    source_mode: str
    description: str


BUILTINS = (
    BuiltinProfile("builtin:single-assistant-markdown-v1", "识谱 · Single Markdown message", "MARKDOWN", "Markdown without reliable message boundaries, preserved as one assistant message."),
    BuiltinProfile("builtin:conversation-zip-markdown-v1", "识谱 · Conversation export ZIP", "MARKDOWN", "Markdown transcript selected from a validated conversation export ZIP."),
    BuiltinProfile("builtin:chatgpt-markdown-transcript-v1", "识谱 · ChatGPT Markdown Transcript Profile v1", "MARKDOWN", "Normalizer transcript interchange."),
    BuiltinProfile("builtin:chat-reader-exporter", "识谱 · Chat Reader Native JSON / Markdown", "JSON_MARKDOWN", "Chat Reader exporter JSON with optional Markdown body."),
    BuiltinProfile("builtin:chat-reader-markdown-v2", "识谱 · Chat Reader Native Markdown Export v2", "MARKDOWN", "Chat Reader canonical Markdown export, version 2."),
    BuiltinProfile("builtin:canjson-v1", "识谱 · CanJSON v1", "JSON", "CanJSON compatibility document, version 1."),
    BuiltinProfile("builtin:canjson-v2", "识谱 · CanJSON v2", "JSON", "CanJSON compatibility document, version 2."),
    BuiltinProfile("builtin:context-package-v1", "识谱 · Context 对话包", "JSON", "Restore verified Context content into a new conversation; not an account backup."),
    BuiltinProfile("builtin:chat-reader-markdown", "识谱 · Chat Reader Prompt / Response Markdown", "MARKDOWN", "Prompt and Response Markdown conversation."),
) + tuple(BuiltinProfile(key, "识谱 · " + name, spec[0], "Verified structural dialogue pattern; no personal samples.")
          for (key, spec), name in zip(PRESETS.items(), NAMES, strict=True))


def match_profile(
    db: Session,
    analysis: AnalysisResult,
    documents: list[SourceDocument],
    *,
    owner_user_id: uuid.UUID | None = None,
    admitted_revision_ids: tuple[uuid.UUID, ...] = (),
) -> MatchResult:
    builtin = match_builtin(analysis, documents)
    if builtin is not None:
        return MatchResult(
            status="EXACT_MATCH", profile_key=builtin.key, profile_id=None, revision_id=None,
            profile_name=builtin.name, evidence={"matcher": MATCHER_VERSION, "kind": "BUILTIN"},
        )
    candidates: list[tuple[int, str, ImportProfile, ImportProfileRevision, dict[str, Any]]] = []
    for profile, revision in available_revisions(db, owner_user_id, admitted_revision_ids=admitted_revision_ids):
        if profile.source_mode != analysis.mode:
            continue
        status, score, evidence = _revision_match(analysis, revision)
        if status != "NO_MATCH":
            candidates.append((score, status, profile, revision, evidence))
    candidates = _best_revision_per_profile(candidates)
    exact = [item for item in candidates if item[1] == "EXACT_MATCH"]
    compatible = [item for item in candidates if item[1] == "COMPATIBLE"]
    ranked = exact or compatible
    if ranked:
        best_score = max(item[0] for item in ranked)
        best = [item for item in ranked if item[0] == best_score]
        if len(best) > 1:
            return MatchResult(
                status="AMBIGUOUS", profile_key=None, profile_id=None, revision_id=None, profile_name=None,
                evidence={"candidates": [{**_candidate_evidence(item), "name": personal_name(db, owner_user_id, item[2])} for item in best]},
            )
        _, status, profile, revision, evidence = best[0]
        return MatchResult(
            status=status, profile_key=None, profile_id=str(profile.id), revision_id=str(revision.id),
            profile_name=personal_name(db, owner_user_id, profile), evidence=evidence,
        )
    drifted = [item for item in candidates if item[1] == "DRIFTED"]
    if drifted:
        drifted.sort(key=lambda item: item[0], reverse=True)
        _, _, profile, revision, evidence = drifted[0]
        return MatchResult(
            status="DRIFTED", profile_key=None, profile_id=str(profile.id), revision_id=str(revision.id),
            profile_name=personal_name(db, owner_user_id, profile), evidence=evidence,
        )
    # Explicit learned mappings, conflicts and drift take precedence over generic shapes.
    preset = match_preset(analysis, documents)
    if preset:
        return MatchResult(status="EXACT_MATCH", profile_key=preset, profile_id=None, revision_id=None,
                           profile_name=_builtin(preset).name, evidence={"matcher": MATCHER_VERSION, "kind": "BUILTIN"})
    return MatchResult(status="UNKNOWN", profile_key=None, profile_id=None, revision_id=None, profile_name=None)


def match_builtin(analysis: AnalysisResult, documents: list[SourceDocument]) -> BuiltinProfile | None:
    if len(documents) == 1 and documents[0].context_manifest is not None:
        return _builtin("builtin:context-package-v1")
    builtin_signature = analysis.signature.get("builtin")
    json_signature = analysis.signature.get("json")
    json_builtin = json_signature.get("builtin") if isinstance(json_signature, dict) else builtin_signature
    if analysis.mode == "JSON_MARKDOWN" and json_builtin in {"canjson-v1", "canjson-v2"}:
        raise AdaptiveImportError("GROUP_AMBIGUOUS", "CanJSON must be imported by itself.", layer="grouping", action="open_group_resolver")
    if json_builtin == "canjson-v1":
        return _builtin("builtin:canjson-v1")
    if json_builtin == "chatgpt-exporter-json":
        return _builtin("builtin:chat-reader-exporter")
    if builtin_signature == "canjson-v2":
        return _builtin("builtin:canjson-v2")
    if builtin_signature == "chatgpt-exporter-json":
        return _builtin("builtin:chat-reader-exporter")
    if analysis.signature.get("builtin") == "single-assistant-markdown-v1":
        return _builtin("builtin:single-assistant-markdown-v1")
    if analysis.signature.get("builtin") == "chatgpt-markdown-transcript-v1":
        return _builtin("builtin:chatgpt-markdown-transcript-v1")
    if analysis.signature.get("builtin") == "chat-reader-markdown-v2":
        return _builtin("builtin:chat-reader-markdown-v2")
    json_doc = next((item for item in documents if item.extension in {".json", ".jsonl", ".gz"}), None)
    markdown_doc = next((item for item in documents if item.extension in {".md", ".markdown"}), None)
    if json_doc:
        from app.services.import_pipeline.source_detector import detect_source_profile

        detection = detect_source_profile(json_doc.filename, json_doc.content)
        if detection.source_profile == SourceProfile.chat_reader_canjson_v1:
            return _builtin("builtin:canjson-v1")
        if detection.source_profile == SourceProfile.chat_reader_canjson_v2:
            return _builtin("builtin:canjson-v2")
        if detection.source_profile == SourceProfile.chatgpt_exporter_json:
            if markdown_doc:
                from app.services.import_pipeline.exporter_json_parser import ExporterJsonParseError, parse_exporter_json
                from app.services.import_pipeline.exporter_markdown_parser import ExporterMarkdownPairingError, parse_exporter_markdown

                try:
                    parsed = parse_exporter_json(json_doc.content)
                    parse_exporter_markdown(markdown_doc.content, parsed.messages)
                except (ExporterJsonParseError, ExporterMarkdownPairingError):
                    return None
            return _builtin("builtin:chat-reader-exporter")
    if markdown_doc and not json_doc:
        if markdown_doc.path is not None:
            boundary = analysis.signature.get("boundary") or {}
            roles = {str(value).casefold() for value in analysis.signature.get("role_labels", [])}
            return _builtin("builtin:chat-reader-markdown") if boundary == {"kind": "HEADING", "level": 2} and roles <= {"prompt", "response"} else None
        from app.services.import_pipeline.exporter_markdown_parser import ExporterMarkdownPairingError, parse_exporter_markdown

        try:
            parsed = parse_exporter_markdown(markdown_doc.content)
        except ExporterMarkdownPairingError:
            return None
        if parsed.sections:
            return _builtin("builtin:chat-reader-markdown")
    return None


def normalize_builtin(key: str, documents: list[SourceDocument]):
    if key == "builtin:context-package-v1":
        from app.services.import_pipeline.canjson_parser import CanJsonParseError, parse_canjson_v2

        try:
            if documents[0].path is not None:
                from app.services.import_pipeline.context_canjson_stream import parse_context_canjson_v2_path
                from app.services.adaptive_import.normalization_cache import cached_normalization
                from app.services.processing_quotas import get_settings, processing_quota
                import hashlib
                import json

                document = documents[0]
                limits = get_settings()
                digest = hashlib.sha256()
                for token in json.JSONEncoder(sort_keys=True, separators=(",", ":")).iterencode(document.context_manifest):
                    digest.update(token.encode())
                rules = [digest.hexdigest(), limits.canjson_max_messages, limits.canjson_max_line_bytes,
                         limits.canjson_max_json_depth, processing_quota("spool_record_mb")]
                return cached_normalization(
                    document, rules, key, key,
                    lambda: [parse_context_canjson_v2_path(document.path, document.context_manifest).conversation],
                    parser_key="context-canjson-v2", header_limit=processing_quota("archive_catalog_mb") * 1024**2,
                )
            else:
                parsed = parse_canjson_v2(
                    documents[0].content, context_manifest=documents[0].context_manifest
                )
            return [parsed.conversation]
        except CanJsonParseError as exc:
            raise AdaptiveImportError(
                "CONTEXT_PACKAGE_INVALID",
                "Context 正文与清单不一致或包含无效引用；请重新导出后替换文件。",
                layer="archive",
            ) from exc
    if key in PRESETS:
        from app.services.adaptive_import.normalization import normalize_group
        return normalize_group(documents, mapping_for(key, analyze_documents(documents), documents), _builtin(key).name)

    if len(documents) == 1 and documents[0].reader_archive is not None:
        # _enrich_archive_drafts replaces this template from the verified index.
        return [_draft_conversation("Reader indexed source", [], "Conversation export ZIP", source_type="adaptive_markdown")]
    json_doc = next((item for item in documents if item.extension in {".json", ".jsonl", ".gz"}), None)
    markdown_doc = next((item for item in documents if item.extension in {".md", ".markdown"}), None)
    if (
        markdown_doc is not None
        and markdown_doc.path is not None
        and json_doc is None
    ):
        from app.services.adaptive_import.stream_markdown import normalize_path
        return normalize_path(markdown_doc, {}, key, builtin_key=key)
    if key == "builtin:single-assistant-markdown-v1" and markdown_doc:
        from app.services.adaptive_import.bounded_io import message_limit_bytes, unit_too_large

        if len(markdown_doc.content) > message_limit_bytes():
            raise unit_too_large()
        try:
            text = markdown_doc.content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Markdown must be UTF-8.") from exc
        if not text.strip():
            raise ValueError("Markdown file is empty.")
        from app.services.adaptive_import.normalization import _markdown_title
        title = _markdown_title(text) or markdown_doc.filename.rsplit(".", 1)[0]
        message = _draft_message("assistant", text, 0, None, None, source_markdown_index=0)
        return [_draft_conversation(title, [message], "Single Markdown message", source_type="adaptive_markdown")]
    if key == "builtin:conversation-zip-markdown-v1" and markdown_doc:
        from app.services.adaptive_import.analysis import analyze_markdown
        from app.services.adaptive_import.normalization import normalize_group
        analysis = analyze_markdown(markdown_doc.content)
        mapping = default_mapping(analysis)
        return normalize_group(documents, mapping, "Conversation export ZIP")
    if key == "builtin:chatgpt-markdown-transcript-v1" and markdown_doc:
        from app.services.import_pipeline.transcript_markdown import parse_transcript
        from app.services.import_pipeline.exporter_json_parser import extract_conversation_id
        parsed = parse_transcript(markdown_doc.content)
        if parsed is None:
            raise ValueError("Transcript profile no longer matches.")
        messages = [_draft_message(item.role, item.body, index,
            None if item.timestamp == "Unknown" else item.timestamp, f"transcript:{index + 1}", source_markdown_index=index)
            for index, item in enumerate(parsed.messages)]
        draft = _draft_conversation(parsed.title, messages, "ChatGPT Markdown Transcript Profile v1", source_type="adaptive_markdown")
        refs = [{"message_id": f"transcript:{index + 1}", "source_message_id": f"transcript:{index + 1}",
                 "source_index": index, "source_type": "adaptive_markdown",
                 "source_profile": "chatgpt-markdown-transcript-v1",
                 "source_metadata": {"timestamp_display": item.timestamp, "model": item.model,
                     "locator_kind": "transcript_order", **({"conversation": parsed.metadata} if index == 0 else {})}}
                for index, item in enumerate(parsed.messages)]
        return [replace(draft, created_at=parsed.metadata.get("created"), updated_at=parsed.metadata.get("updated"),
                        external_source_id=extract_conversation_id(parsed.metadata.get("link")), source_refs=refs)]
    if key == "builtin:canjson-v1" and json_doc:
        from app.services.import_pipeline.canjson_parser import CanJsonParseError, parse_canjson_v1

        try:
            if json_doc.path is not None:
                from app.services.import_pipeline.canjson_v1_stream import parse_canjson_v1_path
                parsed = parse_canjson_v1_path(json_doc.path)
            else:
                parsed = parse_canjson_v1(json_doc.content)
            return [parsed.conversation]
        except CanJsonParseError as exc:
            raise ValueError(str(exc)) from exc
    if key == "builtin:canjson-v2" and json_doc:
        from app.services.import_pipeline.canjson_parser import CanJsonParseError, parse_canjson_v2

        try:
            if json_doc.path is not None:
                from app.services.import_pipeline.context_canjson_stream import parse_canjson_v2_path
                if json_doc.canjson_batch_member:
                    # Full validation and preview generation consume the same
                    # member. Reuse its verified spool only under identical limits.
                    from app.services.adaptive_import.normalization_cache import cached_normalization
                    from app.services.processing_quotas import get_settings, processing_quota

                    limits = get_settings()
                    rules = [limits.canjson_max_messages, limits.canjson_max_line_bytes,
                             limits.canjson_max_json_depth, processing_quota("spool_record_mb")]
                    return cached_normalization(
                        json_doc, rules, key, key,
                        lambda: [parse_canjson_v2_path(json_doc.path).conversation],
                        parser_key="batch-canjson-v2",
                    )
                parsed = parse_canjson_v2_path(
                    json_doc.path,
                    compressed=json_doc.filename.casefold().endswith(".gz"),
                )
            else:
                parsed = parse_canjson_v2(
                    json_doc.content, compressed=json_doc.filename.casefold().endswith(".gz")
                )
            return [parsed.conversation]
        except CanJsonParseError as exc:
            if json_doc.canjson_batch_member:
                raise AdaptiveImportError(
                    "CANJSON_BATCH_INVALID", "A conversation in the batch export failed CanJSON validation.",
                    layer="archive", action="replace_source",
                ) from exc
            raise ValueError(str(exc)) from exc
    if key == "builtin:chat-reader-markdown-v2" and markdown_doc:
        from app.services.import_pipeline.exporter_markdown_parser import ExporterMarkdownPairingError, parse_exporter_markdown

        try:
            parsed = parse_exporter_markdown(markdown_doc.content)
        except ExporterMarkdownPairingError as exc:
            raise ValueError(str(exc)) from exc
        messages = [
            _draft_message(
                section.role,
                section.markdown_text,
                index,
                section.time,
                None,
                source_markdown_index=section.index,
            )
            for index, section in enumerate(parsed.sections)
            if section.role in {"user", "assistant", "system", "developer", "tool"}
        ]
        if not messages:
            raise ValueError("Native Markdown export contains no canonical messages.")
        title = parsed.title or markdown_doc.filename.rsplit(".", 1)[0]
        return [_draft_conversation(title, messages, "Chat Reader Native Markdown Export v2", source_type="adaptive_markdown")]
    if key == "builtin:chat-reader-exporter" and json_doc:
        if json_doc.path is not None:
            from app.services.adaptive_import.bounded_io import file_hash
            from app.services.adaptive_import.normalization_cache import cached_normalization
            from app.services.import_pipeline.exporter_json_stream import normalize_exporter_json_path

            if markdown_doc is not None and markdown_doc.path is None:
                raise ValueError("The Markdown companion must be staged with its JSON source.")
            companion = markdown_doc.path if markdown_doc else None
            name = _builtin(key).name
            return cached_normalization(
                json_doc, {"markdown": file_hash(companion) if companion else None}, name, key,
                lambda: [normalize_exporter_json_path(json_doc.path, name, markdown_path=companion)],
                # Older projections could drop private records before spooling.
                parser_key="exporter-indexed-v3",
            )
        from app.services.import_pipeline.exporter_json_parser import parse_exporter_json
        from app.services.import_pipeline.exporter_markdown_parser import parse_exporter_markdown
        from app.services.import_pipeline.exporter_aligner import align_exporter_sources

        parsed_json = parse_exporter_json(json_doc.content)
        parsed_markdown = parse_exporter_markdown(markdown_doc.content, parsed_json.messages) if markdown_doc else None
        aligned = align_exporter_sources(parsed_json, parsed_markdown)
        if aligned.conversation is None:
            raise ValueError("Chat Reader native sources could not be aligned.")
        return [aligned.conversation]
    if key == "builtin:chat-reader-markdown" and markdown_doc:
        from app.services.adaptive_import.normalization import normalize_group
        from app.services.adaptive_import.analysis import analyze_markdown
        analysis = analyze_markdown(markdown_doc.content)
        mapping = default_mapping(analysis)
        return normalize_group(documents, mapping, "builtin:chat-reader-markdown")
    raise ValueError("Built-in profile does not match this input group.")


def create_verified_revision(
    db: Session,
    *,
    analysis: AnalysisResult,
    mapping_spec: dict[str, Any],
    validation_spec: dict[str, Any],
    verification_summary: dict[str, Any],
    name: str,
    existing_profile_id: uuid.UUID | None = None,
    owner_user_id: uuid.UUID | None = None,
) -> tuple[ImportProfile, ImportProfileRevision]:
    now = datetime.now(timezone.utc)
    mapping_spec = normalize_mapping_v1(mapping_spec)
    match_spec = _match_spec(analysis, mapping_spec)
    digest = configuration_digest_v1(source_mode=analysis.mode, source_signature=analysis.signature,
        match_spec=match_spec, mapping_spec=mapping_spec, validation_spec=validation_spec,
        matcher_version=MATCHER_VERSION, normalizer_version="adaptive-normalizer-v1")
    if db.bind.dialect.name == "postgresql":
        # Equal simultaneous learning requests serialize before finding/creating
        # their identity. The lock contains only a configuration hash, no content.
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(digest[:16], 16) - (1 << 63)})
    profile = visible_profile(db, owner_user_id, existing_profile_id) if existing_profile_id else None
    if existing_profile_id and (profile is None or profile.kind != "LEARNED"):
        raise ValueError("Learned import profile not found.")
    for candidate in db.query(ImportProfileRevision).join(ImportProfile, ImportProfile.id == ImportProfileRevision.profile_id).filter(
        ImportProfile.source_mode == analysis.mode,
        ImportProfileRevision.status.in_(("VERIFIED", "SUPERSEDED")),
        or_(ImportProfileRevision.configuration_digest == digest, ImportProfileRevision.configuration_digest.is_(None)),
    ).order_by(ImportProfileRevision.created_at, ImportProfileRevision.id):
        existing_digest = candidate.configuration_digest or configuration_digest_v1(source_mode=analysis.mode,
            **{key: getattr(candidate, key) for key in ("source_signature", "match_spec", "mapping_spec", "validation_spec", "matcher_version", "normalizer_version")})
        if existing_digest == digest:
            existing = db.get(ImportProfile, canonical_profile_id(db, candidate.profile_id))
            grant_revision(db, owner_user_id, candidate, reason="LEARNED", display_name=name)
            return existing, candidate
    if profile is not None:
        profile = db.query(ImportProfile).filter_by(id=profile.id).with_for_update().one()
        previous = db.query(ImportProfileRevision).filter_by(profile_id=profile.id).order_by(ImportProfileRevision.revision.desc()).first()
        revision_number = (previous.revision if previous else 0) + 1
    else:
        profile = ImportProfile(name=name, kind="LEARNED", source_mode=analysis.mode, status="ACTIVE", owner_user_id=owner_user_id)
        db.add(profile)
        db.flush()
        previous = None
        revision_number = 1
    revision = ImportProfileRevision(
        profile_id=profile.id, revision=revision_number, matcher_version=MATCHER_VERSION,
        normalizer_version="adaptive-normalizer-v1", match_spec=match_spec, mapping_spec=mapping_spec,
        validation_spec=validation_spec, source_signature=analysis.signature, signature_digest=analysis.signature_digest,
        configuration_digest=digest, created_by_user_id=owner_user_id, status="VERIFIED",
        supersedes_revision_id=previous.id if previous else None,
        verification_summary=verification_summary_v1(verification_summary), verified_at=now,
    )
    db.add(revision)
    db.flush()
    if previous and previous.status == "VERIFIED":
        previous.status = "SUPERSEDED"
    profile.current_revision_id = revision.id
    profile.updated_at = now
    profile.last_used_at = now
    grant_revision(db, owner_user_id, revision, reason="LEARNED", display_name=name)
    return profile, revision


def builtin_payload(item: BuiltinProfile) -> dict[str, Any]:
    return {
        "id": None, "key": item.key, "name": item.name, "kind": "BUILTIN", "source_mode": item.source_mode,
        "status": "ACTIVE", "current_revision": None, "current_revision_id": None, "revision_count": None,
        "last_used_at": None, "updated_at": None, "description": item.description,
    }


def _revision_match(analysis: AnalysisResult, revision: ImportProfileRevision) -> tuple[str, int, dict[str, Any]]:
    if analysis.signature_digest == revision.signature_digest:
        if not _semantic_guards_pass(analysis, revision.match_spec):
            return "DRIFTED", 80, {"reason": "semantic_guard_failed", "revision": revision.revision}
        return "EXACT_MATCH", 100, {"reason": "exact_structure", "revision": revision.revision}
    old_paths = _signature_paths(revision.source_signature)
    new_paths = _signature_paths(analysis.signature)
    overlap = len(old_paths & new_paths) / max(1, len(old_paths | new_paths))
    # Compatibility is intentionally one-way: new optional structure may be
    # added, but a path observed by the verified revision may not disappear.
    compatible = old_paths <= new_paths and _semantic_guards_pass(analysis, revision.match_spec)
    if compatible:
        return "COMPATIBLE", 90, {"reason": "required_structure_preserved", "similarity": overlap, "revision": revision.revision}
    if overlap >= 0.55:
        return "DRIFTED", int(overlap * 80), {"reason": "related_structure_changed", "similarity": overlap, "revision": revision.revision}
    return "NO_MATCH", 0, {"similarity": overlap}


def _match_spec(analysis: AnalysisResult, mapping_spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_mode": analysis.mode,
        "required_paths": sorted(_required_paths(mapping_spec)),
        "role_values": sorted(_role_values(analysis)),
        "role_mapping": _role_mapping(mapping_spec),
    }


def _required_paths(mapping: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    for key, value in mapping.items():
        if key in {"locator", "role", "content", "title", "timestamp", "external_id"} and isinstance(value, str) and value.startswith("$"):
            paths.add(value)
        elif isinstance(value, dict):
            paths |= _required_paths(value)
    return paths


def _signature_paths(signature: dict[str, Any]) -> set[str]:
    if signature.get("mode") == "JSON_MARKDOWN":
        return {f"json:{item}" for item in _signature_paths(signature["json"])} | {f"markdown:{item}" for item in _signature_paths(signature["markdown"])}
    if signature.get("mode") == "MARKDOWN":
        boundary = signature.get("boundary", {})
        return {f"boundary:{boundary.get('kind')}:{boundary.get('level')}", *[f"role:{item}" for item in signature.get("role_labels", [])]}
    return {item["path"] for item in signature.get("paths", [])}


def _semantic_guards_pass(analysis: AnalysisResult, match_spec: dict[str, Any]) -> bool:
    observed = _role_values(analysis)
    mapping = match_spec.get("role_mapping", {})
    return all(value.casefold() in {key.casefold() for key in mapping} for value in observed)


def _role_values(analysis: AnalysisResult) -> set[str]:
    if analysis.mode == "JSON_MARKDOWN":
        return set(analysis.semantic.get("json", {}).get("role_values", [])) | set(analysis.semantic.get("markdown", {}).get("role_values", []))
    return set(analysis.semantic.get("role_values", []))


def _role_mapping(mapping: dict[str, Any]) -> dict[str, str]:
    result = dict(mapping.get("role_mapping") or {})
    for key in ("json", "markdown"):
        if isinstance(mapping.get(key), dict):
            result.update(_role_mapping(mapping[key]))
    return result


def _candidate_evidence(item: tuple[int, str, ImportProfile, ImportProfileRevision, dict[str, Any]]) -> dict[str, Any]:
    score, status, profile, revision, evidence = item
    return {"profile_id": str(profile.id), "revision_id": str(revision.id), "status": status, "score": score, **evidence}


def _best_revision_per_profile(
    candidates: list[tuple[int, str, ImportProfile, ImportProfileRevision, dict[str, Any]]],
) -> list[tuple[int, str, ImportProfile, ImportProfileRevision, dict[str, Any]]]:
    by_profile: dict[uuid.UUID, list[tuple[int, str, ImportProfile, ImportProfileRevision, dict[str, Any]]]] = {}
    for candidate in candidates:
        by_profile.setdefault(candidate[2].id, []).append(candidate)
    status_rank = {"EXACT_MATCH": 3, "COMPATIBLE": 2, "DRIFTED": 1}
    return [
        max(
            profile_candidates,
            key=lambda item: (
                status_rank[item[1]],
                item[0],
                item[3].id == item[2].current_revision_id,
                item[3].revision,
            ),
        )
        for profile_candidates in by_profile.values()
    ]


def _builtin(key: str) -> BuiltinProfile:
    return next(item for item in BUILTINS if item.key == key)
