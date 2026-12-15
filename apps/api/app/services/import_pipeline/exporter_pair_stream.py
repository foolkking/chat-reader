"""Indexed Markdown companion for Exporter JSON. Alignment keeps only locators.

Heading offsets refer to the retained UTF-8 source. Final cleaned section bodies
use a task-owned scratch stream (including CRLF and embedded-heading repairs).
Neither the traceback nor the alignment path owns the full source text.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryFile

from app.services.adaptive_import.bounded_io import (
    CHUNK_BYTES, checkpoint, message_limit_bytes, reraise_storage_failure, text_lines, unit_too_large,
)
from app.services.import_pipeline import exporter_markdown_parser as md
from app.services.import_pipeline.canonical_draft import normalize_text
from app.services.import_pipeline.exporter_json_parser import extract_conversation_id


@dataclass(frozen=True, slots=True)
class MessageRef:
    role: str
    time: str | None
    index: int
    is_empty: bool
    read: Callable
    locator: object

    @property
    def text(self):
        return self.read(self.locator)

    @property
    def markdown_text(self):
        return self.text

    @property
    def plain_text(self):
        return md._plain_text(self.text)


class _FileText:
    """Slice by known UTF-8 boundaries only, never read the entire source for detection."""

    def __init__(self, stream):
        self.stream = stream
        self.size = stream.seek(0, 2)
        stream.seek(0)
        self.start = 3 if stream.read(3) == b"\xef\xbb\xbf" else 0

    def __len__(self):
        return self.size

    def __getitem__(self, span):
        start = span.start or 0
        end = self.size if span.stop is None else span.stop
        remaining = end - start
        if remaining > message_limit_bytes():
            raise unit_too_large()
        if start < 0 or end > self.size or remaining < 0:
            raise ValueError("Invalid Markdown boundary.")
        self.stream.seek(start)
        body = bytearray()
        while remaining:
            chunk = self.stream.read(min(remaining, CHUNK_BYTES))
            if not chunk:
                raise ValueError("Markdown changed during alignment.")
            body.extend(chunk)
            remaining -= len(chunk)
            if remaining:
                checkpoint()
        return body.decode("utf-8")


def _scan(path, text):
    # Resolve timestamp lookahead by updating pending headings; no lookahead
    # buffer of potentially huge lines. A timestamp may be four lines away.
    candidates, boundaries = [], []
    metadata, short_header, header = {}, [], []
    fence, length = None, 0
    offset, pending, title, marker = text.start, None, None, False
    short_remaining = 2000
    number = 0
    for number, line in enumerate(text_lines(path, preserve_newlines=True), 1):
        start = offset
        offset += len(line.encode("utf-8"))
        stripped = line.strip()
        if short_remaining:
            short_header.append(line[:short_remaining])
            short_remaining -= len(short_header[-1])
        if number <= 3:
            header.append(line.rstrip("\r\n")[:16])
        if title is None and stripped.startswith("# "):
            title = stripped[2:].strip()
        if pending is not None and (stripped or number - pending[0] >= 4):
            _, inside = pending
            if md.TIME_RE.fullmatch(stripped):
                previous = candidates[-1]
                candidates[-1] = md._HeadingCandidate(previous.start, previous.end, offset,
                                                       previous.heading, previous.role, stripped)
                if inside:
                    boundaries.append(md._SectionBoundary(previous.start, previous.end, previous.heading))
                    fence, length = None, 0
            pending = None
        match = md.SECTION_RE.match(stripped)
        if match:
            heading = match[1]
            candidates.append(md._HeadingCandidate(start, offset, offset, heading, md._map_heading(heading), None))
            pending = (number, fence is not None)
            if fence is None:
                boundaries.append(md._SectionBoundary(start, offset, heading))
                continue
        if not boundaries and (entry := md.METADATA_RE.match(line)):
            metadata[entry[1].lower()] = entry[2].strip()
        marker |= fence is None and stripped == "<!-- chat-reader-message"
        fence, length, _ = md._next_fence_state(stripped, fence, length)
    if not boundaries:
        metadata = {m[1].lower(): m[2].strip() for m in md.METADATA_RE.finditer("".join(short_header))}
    transcript = (len(header) == 3 and header[0].startswith("# ") and not header[1]
                  and header[2].startswith("**User:** ") and number >= 7)
    return title, metadata, candidates, boundaries, marker, transcript


def _sections(path: Path, text, scratch, expected, *, require_structure):
    from app.services.adaptive_import.stream_native_markdown import _native, _transcript

    title, metadata, candidates, boundaries, marker, transcript = _scan(path, text)
    warnings = []
    ignored = empty = 0

    @lru_cache(maxsize=1)
    def read(locator):
        start, size = locator
        scratch.seek(start)
        result = scratch.read(size)
        if len(result) != size:
            raise ValueError("Incomplete Markdown section.")
        return result.decode("utf-8")

    def store(section, index):
        timestamp, body = section.time, section.markdown_text
        if timestamp is None and not transcript:
            timestamp, body = md._split_time_from_body(body)
        start = scratch.seek(0, 2)
        encoded = body.encode("utf-8")
        if len(encoded) > message_limit_bytes():
            raise unit_too_large()
        scratch.write(encoded)
        checkpoint()
        return MessageRef(section.role, timestamp, index, not normalize_text(md._plain_text(body)),
                          read, (start, len(encoded)))

    if transcript or marker:
        info = {}
        try:
            source = _transcript(path, info) if transcript else _native(path, info)
            sections = [store(md._MarkerSection(role, role, time, body), index)
                        for index, (role, body, time, _) in enumerate(source)]
        except ValueError as exc:
            if hasattr(exc, "code"):
                raise
            raise md.ExporterMarkdownPairingError("transcript_invalid", "Invalid Markdown message structure.") from exc
        if transcript:
            title, metadata = info["title"], info["conversation"]
        recognized = any(not section.is_empty for section in sections)
    else:
        sections, ignored, empty = md._paired_message_sections(text, expected, candidates=candidates, store=store)
        if ignored:
            warnings.append(f"Ignored {ignored} embedded Prompt/Response heading candidates while reconstructing paired Markdown.")
        if empty:
            warnings.append(f"Ignored {empty} empty Markdown message sections.")
        if sections is None:
            sections = []
            for index, boundary in enumerate(boundaries):
                end = boundaries[index + 1].start if index + 1 < len(boundaries) else len(text)
                raw = md._MarkerSection(md._map_heading(boundary.heading), boundary.heading, None,
                                        text[boundary.end:end].strip())
                sections.append(store(raw, index))
        roles = {section.role for section in sections if not section.is_empty}
        recognized = roles == {"user", "assistant"}
        if require_structure and not recognized and roles:
            recognized = any(
                section.role == message.role and (
                    (section.time and message.time and normalize_text(section.time) == normalize_text(message.time))
                    or md._paired_section_is_reliable(message, section.markdown_text)
                )
                for section in sections if not section.is_empty for message in expected if not message.is_empty
            )
    if require_structure and not recognized:
        raise md.ExporterMarkdownPairingError("unsupported_source_profile", "Unrecognized Markdown companion.")
    if not sections:
        warnings.append("No Prompt/Response sections found.")
    return md.ExporterMarkdownParseResult(
        title=title, metadata=metadata, created_at=metadata.get("created"), updated_at=metadata.get("updated"),
        exported_at=metadata.get("exported"), link=metadata.get("link"),
        external_conversation_id=extract_conversation_id(metadata.get("link")), sections=sections, warnings=warnings,
        prompt_count=sum(item.role == "user" for item in sections),
        response_count=sum(item.role == "assistant" for item in sections), section_count=len(sections),
        empty_message_count=empty + sum(item.is_empty for item in sections),
    )


def align_paths(json_result, markdown_path: Path, directory: Path, *, require_structure=False):
    from app.services.import_pipeline.exporter_aligner import align_exporter_sources
    try:
        with markdown_path.open("rb") as source, TemporaryFile(dir=directory) as scratch:
            parsed = _sections(markdown_path, _FileText(source), scratch, json_result.messages,
                               require_structure=require_structure)
            return align_exporter_sources(json_result, parsed, spool_directory=directory).conversation
    except OSError as exc:
        reraise_storage_failure(exc)
        raise


def check_markdown_only(path: Path):
    # The legacy route requires JSON even if the companion is recognizable.
    with path.open("rb") as source, TemporaryFile(dir=path.parent) as scratch:
        _sections(path, _FileText(source), scratch, [], require_structure=True)
