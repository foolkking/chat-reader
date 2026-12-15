import json
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.services.import_pipeline.canonical_draft import content_hash, normalize_text
from app.services.import_pipeline.exporter_json_parser import ExporterJsonMessage, extract_conversation_id

PAIRING_MAX_CANDIDATES = 5_000
PAIRING_MAX_MATCH_OPTIONS = 20_000
PAIRING_MAX_TRANSITIONS = 250_000
PAIRING_DEADLINE_SECONDS = 3.0


class ExporterMarkdownPairingError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code

SECTION_RE = re.compile(r"^##\s*(Prompt|Response)\s*:?\s*$", re.IGNORECASE)
METADATA_RE = re.compile(r"^(Created|Updated|Exported|Link):\s*(.*?)\s*$", re.IGNORECASE | re.MULTILINE)
TIME_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
    r"|\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)$"
)


@dataclass(frozen=True)
class ExporterMarkdownSection:
    role: str
    source_heading: str
    time: str | None
    markdown_text: str
    plain_text: str
    index: int
    content_hash: str
    is_empty: bool
    model: str | None = None


@dataclass(frozen=True)
class ExporterMarkdownParseResult:
    title: str | None
    metadata: dict[str, str]
    created_at: str | None
    updated_at: str | None
    exported_at: str | None
    link: str | None
    external_conversation_id: str | None
    sections: list[ExporterMarkdownSection]
    warnings: list[str] = field(default_factory=list)
    prompt_count: int = 0
    response_count: int = 0
    section_count: int = 0
    empty_message_count: int = 0


@dataclass(frozen=True)
class _SectionBoundary:
    start: int
    end: int
    heading: str


@dataclass(frozen=True)
class _MarkerSection:
    role: str
    heading: str
    time: str | None
    markdown_text: str


@dataclass(frozen=True)
class _HeadingCandidate:
    start: int
    end: int
    body_start: int
    heading: str
    role: str
    time: str | None


def parse_exporter_markdown(
    content: bytes | str,
    expected_messages: list[ExporterJsonMessage] | None = None,
) -> ExporterMarkdownParseResult:
    warnings: list[str] = []
    text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else content
    transcript = _read_transcript(text)
    if transcript is not None:
        sections = [ExporterMarkdownSection(
            role=item.role, source_heading="Prompt" if item.role == "user" else "Response",
            time=None if item.timestamp == "Unknown" else item.timestamp,
            markdown_text=item.body, plain_text=_plain_text(item.body), index=index,
            content_hash=content_hash(item.body, item.role), is_empty=False, model=item.model,
        ) for index, item in enumerate(transcript.messages)]
        metadata = transcript.metadata
        return ExporterMarkdownParseResult(
            title=transcript.title, metadata=metadata,
            created_at=metadata.get("created"), updated_at=metadata.get("updated"),
            exported_at=metadata.get("exported"), link=metadata.get("link"),
            external_conversation_id=extract_conversation_id(metadata.get("link")),
            sections=sections, prompt_count=sum(item.role == "user" for item in sections),
            response_count=sum(item.role == "assistant" for item in sections), section_count=len(sections))
    title = _extract_title(text)
    metadata = _extract_metadata(text)
    matches = _section_boundaries(text)
    marker_sections = _marker_message_sections(text)
    paired_sections: list[_MarkerSection] | None = None
    ignored_candidate_count = 0
    ignored_empty_section_count = 0
    if not marker_sections and expected_messages is not None:
        paired_sections, ignored_candidate_count, ignored_empty_section_count = _paired_message_sections(text, expected_messages)

    if not matches and not marker_sections and not paired_sections:
        warnings.append("No Prompt/Response sections found.")
    if paired_sections is not None and ignored_candidate_count:
        warnings.append(
            f"Ignored {ignored_candidate_count} embedded Prompt/Response heading candidates while reconstructing paired Markdown."
        )
    if ignored_empty_section_count:
        warnings.append(f"Ignored {ignored_empty_section_count} empty Markdown message sections.")

    sections: list[ExporterMarkdownSection] = []
    prompt_count = 0
    response_count = 0
    empty_count = 0

    raw_sections = marker_sections or paired_sections or [
        _MarkerSection(
            role=_map_heading(match.heading),
            heading=match.heading,
            time=None,
            markdown_text=text[match.end : matches[index + 1].start if index + 1 < len(matches) else len(text)].strip(),
        )
        for index, match in enumerate(matches)
    ]
    for index, raw_section in enumerate(raw_sections):
        source_heading = raw_section.heading
        section_time, markdown_body = (
            (raw_section.time, raw_section.markdown_text)
            if raw_section.time is not None
            else _split_time_from_body(raw_section.markdown_text)
        )
        plain_text = _plain_text(markdown_body)
        role = raw_section.role
        is_empty = normalize_text(plain_text) == ""

        if role == "user":
            prompt_count += 1
        elif role == "assistant":
            response_count += 1
        if is_empty:
            empty_count += 1

        sections.append(
            ExporterMarkdownSection(
                role=role,
                source_heading=source_heading,
                time=section_time,
                markdown_text=markdown_body,
                plain_text=plain_text,
                index=index,
                content_hash=content_hash(markdown_body, role),
                is_empty=is_empty,
            )
        )

    link = metadata.get("link")
    return ExporterMarkdownParseResult(
        title=title,
        metadata=metadata,
        created_at=metadata.get("created"),
        updated_at=metadata.get("updated"),
        exported_at=metadata.get("exported"),
        link=link,
        external_conversation_id=extract_conversation_id(link),
        sections=sections,
        warnings=warnings,
        prompt_count=prompt_count,
        response_count=response_count,
        section_count=len(sections),
        empty_message_count=empty_count + ignored_empty_section_count,
    )


def has_exporter_markdown_structure(
    content: bytes | str,
    expected_messages: list[ExporterJsonMessage] | None = None,
) -> bool:
    """Recognize exporter Markdown without requiring both conversation roles."""
    text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else content
    try:
        transcript = _read_transcript(text)
    except ExporterMarkdownPairingError:
        return False
    if transcript is not None:
        return bool(transcript.messages)
    marker_sections = _marker_message_sections(text)
    if marker_sections:
        return any(normalize_text(section.markdown_text) for section in marker_sections)

    boundaries = _section_boundaries(text)
    if not boundaries:
        return False
    parsed = parse_exporter_markdown(text)
    sections = [section for section in parsed.sections if not section.is_empty]
    if not sections:
        return False

    expected = [message for message in expected_messages or [] if not message.is_empty]
    if expected:
        for section in sections:
            for message in expected:
                if section.role != message.role:
                    continue
                if section.time and message.time and normalize_text(section.time) == normalize_text(message.time):
                    return True
                if _paired_section_is_reliable(message, section.markdown_text):
                    return True
        return False

    # Preserve the legacy two-role exporter profile even when an older export
    # omitted per-message timestamps. A single-role export requires the paired
    # JSON context above so dated notes do not become Markdown-only imports.
    roles = {section.role for section in sections}
    return roles == {"user", "assistant"}


def _paired_message_sections(
    text: str,
    expected_messages: list[ExporterJsonMessage],
    *, candidates=None, store=None,
) -> tuple[list[_MarkerSection] | None, int, int]:
    expected = [message for message in expected_messages if not message.is_empty]
    if not expected or any(message.time is None for message in expected):
        return None, 0, 0

    started = time.monotonic()
    if candidates is None:
        candidates = _all_heading_candidates(text)
    candidate_indexes: list[list[int]] = []
    by_identity = {}
    for index, candidate in enumerate(candidates):
        if candidate.time is not None:
            by_identity.setdefault((candidate.role, normalize_text(candidate.time)), []).append(index)

    # Match the ordered identity sequence with a monotonic cursor instead of
    # expanding every repeated timestamp into a per-message candidate list.
    # Choosing the earliest matching candidate is safe for an ordered
    # subsequence; per-identity cursors keep the walk linear in source size.
    direct_path: list[int] = []
    previous_candidate_index = -1
    identity_positions: dict[tuple[str, str], int] = {}
    for message in expected:
        identity = (message.role, normalize_text(message.time or ""))
        matches = by_identity.get(identity, ())
        match_position = identity_positions.get(identity, 0)
        while match_position < len(matches) and matches[match_position] <= previous_candidate_index:
            match_position += 1
        if match_position >= len(matches):
            return None, 0, 0
        previous_candidate_index = matches[match_position]
        direct_path.append(previous_candidate_index)
        identity_positions[identity] = match_position + 1

    # Exporter output normally gives every top-level message a unique
    # (role, timestamp) heading. Repeated timestamps are equally safe when
    # their ordered identity sequence consumes all timestamped candidates.
    selected_candidate_indexes = set(direct_path)
    unused_candidates = [
        candidate
        for index, candidate in enumerate(candidates)
        if index not in selected_candidate_indexes
    ]
    if (
        direct_path
        and all(candidate.time is None for candidate in unused_candidates)
    ):
        section_result = _sections_from_candidate_path(text, expected, candidates, direct_path, require_text_check=False, store=store)
        if section_result is not None:
            sections, ignored_empty_count = section_result
            return sections, len(candidates) - len(direct_path), ignored_empty_count

    # The limits below protect only the ambiguity-resolution algorithm. They
    # must not act as import-count limits for ordinary, uniquely timestamped
    # conversations, which are handled by the linear path above.
    if len(candidates) > PAIRING_MAX_CANDIDATES:
        raise ExporterMarkdownPairingError("pairing_candidate_limit", "Markdown contains too many ambiguous message heading candidates.")
    candidate_indexes: list[list[int]] = []
    for message in expected:
        matches = by_identity.get((message.role, normalize_text(message.time or "")), [])
        if not matches:
            return None, 0, 0
        candidate_indexes.append(matches)
    if sum(len(indexes) for indexes in candidate_indexes) > PAIRING_MAX_MATCH_OPTIONS:
        raise ExporterMarkdownPairingError("pairing_candidate_limit", "JSON/Markdown pairing has too many ambiguous candidates.")

    states: list[dict[int, tuple[int, int | None, int]]] = [{} for _ in expected]
    transitions = 0
    last_index = len(expected) - 1
    for candidate_index in candidate_indexes[last_index]:
        candidate = candidates[candidate_index]
        states[last_index][candidate_index] = (
            _paired_section_score(expected[last_index], text[candidate.body_start :]),
            None,
            1,
        )
    for message_index in range(last_index - 1, -1, -1):
        for candidate_index in candidate_indexes[message_index]:
            candidate = candidates[candidate_index]
            best_score: int | None = None
            best_next: int | None = None
            best_count = 0
            for next_candidate_index, tail in states[message_index + 1].items():
                transitions += 1
                if transitions > PAIRING_MAX_TRANSITIONS:
                    raise ExporterMarkdownPairingError("pairing_complexity_limit", "JSON/Markdown pairing exceeded its bounded comparison budget.")
                if time.monotonic() - started > PAIRING_DEADLINE_SECONDS:
                    raise ExporterMarkdownPairingError("pairing_timeout", "JSON/Markdown pairing exceeded the preview time budget.")
                if next_candidate_index <= candidate_index:
                    continue
                total_score = _paired_section_score(
                    expected[message_index],
                    text[candidate.body_start : candidates[next_candidate_index].start],
                ) + tail[0]
                if best_score is None or total_score > best_score:
                    best_score = total_score
                    best_next = next_candidate_index
                    best_count = tail[2]
                elif total_score == best_score:
                    best_count = min(2, best_count + tail[2])
            if best_score is not None:
                states[message_index][candidate_index] = (best_score, best_next, best_count)

    overall_score: int | None = None
    first_candidate: int | None = None
    overall_count = 0
    for candidate_index, result in states[0].items():
        if overall_score is None or result[0] > overall_score:
            overall_score = result[0]
            first_candidate = candidate_index
            overall_count = result[2]
        elif result[0] == overall_score:
            overall_count = min(2, overall_count + result[2])

    if overall_count != 1 and overall_score is not None:
        raise ExporterMarkdownPairingError("pairing_ambiguous", "JSON/Markdown pairing has multiple equally reliable solutions.")
    if overall_score is None or first_candidate is None:
        return None, 0, 0

    path: list[int] = []
    candidate_index: int | None = first_candidate
    for message_index in range(len(expected)):
        if candidate_index is None:
            return None, 0, 0
        path.append(candidate_index)
        candidate_index = states[message_index][candidate_index][1]

    section_result = _sections_from_candidate_path(text, expected, candidates, path, require_text_check=True, store=store)
    if section_result is None:
        return None, 0, 0
    sections, ignored_empty_count = section_result
    return sections, len(candidates) - len(path), ignored_empty_count


def _sections_from_candidate_path(
    text: str,
    expected: list[ExporterJsonMessage],
    candidates: list[_HeadingCandidate],
    path: list[int],
    *,
    require_text_check: bool,
    store=None,
) -> tuple[list[_MarkerSection], int] | None:
    sections: list[_MarkerSection] = []
    selected_candidates = set(path)
    ignored_empty_count = 0
    for index, candidate_index in enumerate(path):
        candidate = candidates[candidate_index]
        next_start = candidates[path[index + 1]].start if index + 1 < len(path) else len(text)
        markdown_text, removed_count = _remove_empty_unselected_candidate_ranges(
            text,
            candidate.body_start,
            next_start,
            candidates,
            selected_candidates,
        )
        ignored_empty_count += removed_count
        markdown_text = markdown_text.strip()
        if require_text_check and not _paired_section_is_reliable(expected[index], markdown_text):
            return None
        section = _MarkerSection(candidate.role, candidate.heading, candidate.time, markdown_text)
        sections.append(store(section, index) if store is not None else section)
    return sections, ignored_empty_count


def _remove_empty_unselected_candidate_ranges(
    text: str,
    start: int,
    end: int,
    candidates: list[_HeadingCandidate],
    selected_candidates: set[int],
) -> tuple[str, int]:
    removals: list[tuple[int, int]] = []
    from bisect import bisect_left
    for index in range(bisect_left(candidates, start, key=lambda item: item.start), len(candidates)):
        candidate = candidates[index]
        if candidate.start >= end:
            break
        if index in selected_candidates:
            continue
        candidate_end = min(candidates[index + 1].start if index + 1 < len(candidates) else len(text), end)
        if normalize_text(_plain_text(text[candidate.body_start:candidate_end])) == "":
            removals.append((candidate.start, candidate_end))

    # Offsets may be UTF-8 byte positions for a file-backed companion. Slice
    # the original source, never a decoded string at byte-relative offsets.
    pieces = []
    for removal_start, removal_end in removals:
        pieces.append(text[start:removal_start])
        start = removal_end
    pieces.append(text[start:end])
    result = "".join(pieces)
    return result, len(removals)


def _all_heading_candidates(text: str) -> list[_HeadingCandidate]:
    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)

    candidates: list[_HeadingCandidate] = []
    for index, line in enumerate(lines):
        match = SECTION_RE.match(line.strip())
        if match is None:
            continue
        time: str | None = None
        body_start = offsets[index] + len(line)
        for cursor in range(index + 1, min(index + 5, len(lines))):
            stripped = lines[cursor].strip()
            if not stripped:
                continue
            if TIME_RE.fullmatch(stripped):
                time = stripped
                body_start = offsets[cursor] + len(lines[cursor])
            break
        candidates.append(
            _HeadingCandidate(
                start=offsets[index],
                end=offsets[index] + len(line),
                body_start=body_start,
                heading=match.group(1),
                role=_map_heading(match.group(1)),
                time=time,
            )
        )
    return candidates


def _paired_section_score(message: ExporterJsonMessage, markdown_text: str) -> int:
    json_text, markdown_normalized = _paired_comparison_texts(message, markdown_text)
    if json_text == markdown_normalized:
        return 1_000_000

    prefix = 0
    for size, score in ((160, 300_000), (80, 200_000), (40, 120_000)):
        if len(json_text) >= size and len(markdown_normalized) >= size and json_text[:size] == markdown_normalized[:size]:
            prefix = score
            break
    comparison_length = 4_000
    similarity = SequenceMatcher(
        None,
        json_text[:comparison_length],
        markdown_normalized[:comparison_length],
        autojunk=False,
    ).ratio()
    length_penalty = min(100_000, abs(len(json_text) - len(markdown_normalized)) * 10)
    return prefix + round(similarity * 100_000) - length_penalty


def _paired_section_is_reliable(message: ExporterJsonMessage, markdown_text: str) -> bool:
    json_text, markdown_normalized = _paired_comparison_texts(message, markdown_text)
    if json_text == markdown_normalized:
        return True
    shorter = min(len(json_text), len(markdown_normalized))
    longer = max(len(json_text), len(markdown_normalized))
    if shorter == 0 or longer > shorter * 2.5:
        return False
    prefix_length = min(40, shorter)
    if prefix_length >= 16 and json_text[:prefix_length] == markdown_normalized[:prefix_length]:
        return True
    return SequenceMatcher(None, json_text[:4_000], markdown_normalized[:4_000], autojunk=False).ratio() >= 0.45


def _has_semantic_markdown_structure(markdown_text: str) -> bool:
    """Return whether a section carries exporter display structure absent from plain JSON.

    Some exporter versions keep a lossy plain-text fallback in JSON while the
    paired Markdown contains the authoritative heading/list/code structure.
    This signal is only used after role and timestamp identity have matched.
    """
    if re.search(r"(?m)^\s*(?:#{1,6}\s+|```|~~~|>|[-+*]\s+|\d+[.)]\s+)", markdown_text):
        return True
    if re.search(r"(?m)^\s*\|.*\|\s*$", markdown_text) and re.search(
        r"(?m)^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$",
        markdown_text,
    ):
        return True
    return bool(re.search(r"(?:!\[[^\]]*\]|\[[^\]]+\]\([^\s)]+\)|\*\*[^*]+\*\*|__[^_]+__)", markdown_text))


def _paired_comparison_texts(message: ExporterJsonMessage, markdown_text: str) -> tuple[str, str]:
    json_text = normalize_text(message.text)
    markdown_plain = _plain_text(markdown_text.strip())
    return json_text, normalize_text(markdown_plain)


def _extract_title(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or None
    return None


def _extract_metadata(text: str) -> dict[str, str]:
    metadata: dict[str, str] = {}
    boundaries = _section_boundaries(text)
    header = text[: boundaries[0].start] if boundaries else text[:2000]
    for match in METADATA_RE.finditer(header):
        metadata[match.group(1).lower()] = match.group(2).strip()
    return metadata


def _split_time_from_body(markdown_text: str) -> tuple[str | None, str]:
    lines = markdown_text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if TIME_RE.fullmatch(stripped):
            remaining = "\n".join(lines[index + 1 :]).strip()
            return stripped, remaining
        return None, markdown_text.strip()
    return None, ""


def _plain_text(markdown_text: str) -> str:
    lines = []
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            stripped = stripped[1:].strip()
        lines.append(stripped)
    return "\n".join(lines).strip()


def _map_heading(source_heading: str) -> str:
    normalized = source_heading.strip().lower()
    if normalized == "prompt":
        return "user"
    if normalized == "response":
        return "assistant"
    return "unknown"


def _section_boundaries(text: str) -> list[_SectionBoundary]:
    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)

    boundaries: list[_SectionBoundary] = []
    fence_character: str | None = None
    fence_length = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        match = SECTION_RE.match(stripped)
        if match is not None:
            next_content = next(
                (candidate.strip() for candidate in lines[index + 1 : index + 5] if candidate.strip()),
                "",
            )
            has_timestamp = TIME_RE.fullmatch(next_content) is not None
            if fence_character is None or has_timestamp:
                start = offsets[index]
                boundaries.append(_SectionBoundary(start, start + len(line), match.group(1)))
                fence_character = None
                fence_length = 0
                continue
        fence_character, fence_length, changed = _next_fence_state(
            stripped,
            fence_character,
            fence_length,
        )
        if changed:
            continue
    return boundaries


def _marker_message_sections(text: str) -> list[_MarkerSection]:
    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    sections: list[_MarkerSection] = []
    index = 0
    fence_character: str | None = None
    fence_length = 0
    while index < len(lines):
        stripped = lines[index].strip()
        fence_character, fence_length, changed = _next_fence_state(stripped, fence_character, fence_length)
        if changed:
            index += 1
            continue
        if fence_character is not None or stripped != "<!-- chat-reader-message":
            index += 1
            continue
        marker_end = index + 1
        metadata_lines: list[str] = []
        while marker_end < len(lines) and lines[marker_end].strip() != "-->":
            metadata_lines.append(lines[marker_end].strip())
            marker_end += 1
        if marker_end >= len(lines):
            break
        metadata = _marker_metadata(metadata_lines)
        body_start = offsets[marker_end] + len(lines[marker_end])
        cursor = marker_end + 1
        body_fence_character: str | None = None
        body_fence_length = 0
        while cursor < len(lines):
            body_stripped = lines[cursor].strip()
            body_fence_character, body_fence_length, fence_changed = _next_fence_state(
                body_stripped,
                body_fence_character,
                body_fence_length,
            )
            if not fence_changed and body_fence_character is None and body_stripped == "<!-- /chat-reader-message -->":
                break
            cursor += 1
        if cursor >= len(lines):
            break
        role = _marker_role(metadata.get("role"))
        body = _remove_generated_message_heading(
            text[body_start : offsets[cursor]].strip(),
            role,
            metadata.get("order_key"),
        )
        sections.append(
            _MarkerSection(
                role=role,
                heading=role,
                time=metadata.get("created_at"),
                markdown_text=body,
            )
        )
        index = cursor + 1
    return sections


def _next_fence_state(
    stripped: str,
    fence_character: str | None,
    fence_length: int,
) -> tuple[str | None, int, bool]:
    fence = re.match(r"^(`{3,}|~{3,})", stripped)
    if not fence:
        return fence_character, fence_length, False
    marker = fence.group(1)
    if fence_character is None:
        return marker[0], len(marker), True
    if marker[0] == fence_character and len(marker) >= fence_length:
        return None, 0, True
    return fence_character, fence_length, True


def _marker_metadata(lines: list[str]) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for line in lines:
        key, separator, raw_value = line.partition(":")
        if not separator or not key.strip():
            continue
        value = raw_value.strip()
        try:
            decoded = json.loads(value)
            if decoded is not None:
                metadata[key.strip()] = str(decoded)
        except json.JSONDecodeError:
            metadata[key.strip()] = value
    return metadata


def _marker_role(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if normalized in {"user", "prompt"}:
        return "user"
    if normalized in {"assistant", "response"}:
        return "assistant"
    return normalized or "unknown"


def _remove_generated_message_heading(body: str, role: str, order_key: str | None) -> str:
    lines = body.splitlines()
    first_content = next((index for index, line in enumerate(lines) if line.strip()), None)
    if first_content is None:
        return ""
    expected_role = role.title()
    expected_order = re.escape(order_key or "")
    heading_pattern = rf"^##\s+{re.escape(expected_role)}(?:\s*[·-]\s*{expected_order})?\s*$"
    if not re.match(heading_pattern, lines[first_content].strip(), re.IGNORECASE):
        return body
    remaining = lines[first_content + 1 :]
    while remaining and not remaining[0].strip():
        remaining.pop(0)
    return "\n".join(remaining).strip()


def _read_transcript(text: str):
    from app.services.import_pipeline.transcript_markdown import parse_transcript
    try:
        return parse_transcript(text)
    except ValueError as exc:
        raise ExporterMarkdownPairingError("transcript_invalid", "Transcript header or message structure is incomplete.") from exc
