"""Project a standalone UTF-8 HTML transcript into the existing Markdown reader."""
from __future__ import annotations

import re
import tempfile
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

from app.services.adaptive_import.bounded_io import (
    CHUNK_BYTES, MESSAGE_BYTES, checkpoint, release_file_cache, reraise_storage_failure,
)
from app.services.adaptive_import.contracts import CANONICAL_ROLES, AdaptiveImportError
from app.services.execution_control import business_progress
from app.services.uploads import UploadLimitError, require_analysis_memory_headroom


_BLOCK = {"article", "aside", "blockquote", "div", "footer", "header", "li", "main", "p", "section", "tr"}
_SKIP = {"head", "script", "style", "noscript", "template", "iframe", "object"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def _invalid():
    return AdaptiveImportError("HTML_TRANSCRIPT_INVALID", "No safe HTML transcript could be extracted.",
                               layer="file", action="replace_source")


def _destination(value: str) -> str:
    # Never resolve a browser URL, fetch an image, or activate an embedded
    # resource. Keep local relative references and ordinary web links.
    value = value.strip()
    if not value or value.startswith("/") or any(ord(c) < 32 or c in "<>\\" for c in value):
        return ""
    if ":" in value.split("/", 1)[0] and not value.lower().startswith(("https://", "http://")):
        return ""
    return f"<{value}>" if any(c in value for c in " ()") else value


def _label(text: str) -> str:
    return re.sub(r"([\\\[\]])", r"\\\1", text)


class _Transcript(HTMLParser):
    def __init__(self, out):
        super().__init__(convert_charrefs=True)
        self.out = out
        self.hidden = None
        self.hidden_depth = 0
        self.pending_breaks = 0
        self.started = False
        self.visible = False
        self.pre = None
        self.language = ""
        self.fence = 3
        self.backticks = 0
        self.link = ""

    def consume(self, chunk: str) -> None:
        # close() treats some unfinished tags and comments as visible text.
        # Never turn an incomplete hidden payload into a conversation.
        if not chunk and re.match(r"^<(?:[a-zA-Z!/?])", self.rawdata):
            raise _invalid()
        try:
            if chunk:
                self.feed(chunk)
            else:
                self.close()
        except (AdaptiveImportError, UploadLimitError):
            raise
        except (ValueError, AssertionError) as exc:
            raise _invalid() from exc
        # HTMLParser holds the entire body of an unfinished script, style
        # or comment. None contributes text. Keep only a possible terminator
        # split across reads, without altering the parser's mode.
        if len(self.rawdata) > CHUNK_BYTES:
            if getattr(self, "cdata_elem", None):
                self.rawdata = self.rawdata[-CHUNK_BYTES:]
            elif self.rawdata.startswith("<!--"):
                self.rawdata = "<!--" + self.rawdata[-CHUNK_BYTES:]
            elif len(self.rawdata) >= MESSAGE_BYTES:
                # A single unfinished tag (e.g. a long attribute) must be
                # parsed intact. Charge it to the live working set.
                require_analysis_memory_headroom(len(self.rawdata.encode("utf-8")))

    def write(self, text):
        if self.pending_breaks and self.started:
            self.out.write("\n" * self.pending_breaks)
        self.pending_breaks = 0
        self.out.write(text)
        self.started = True

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            if tag == self.hidden:
                self.hidden_depth += 1
            return
        attrs = {k: v or "" for k, v in attrs}
        if tag in _SKIP or "hidden" in attrs or attrs.get("aria-hidden", "").lower() == "true":
            if tag not in _VOID:
                self.hidden = tag
                self.hidden_depth = 1
            return
        if self.pre is not None:
            if tag == "code" and not self.language:
                self.language = self._language(attrs)
            elif tag == "br":
                self.handle_data("\n")
            return
        role = attrs.get("data-message-author-role", "").lower()
        if role in CANONICAL_ROLES:
            self.pending_breaks = 2
            self.write("## " + role.capitalize())
            self.pending_breaks = 2
        elif tag in _HEADINGS:
            self.pending_breaks = 2
            self.write("#" * int(tag[1]) + " ")
        elif tag == "pre":
            self.pending_breaks = 2
            self.pre = tempfile.SpooledTemporaryFile(
                mode="w+", dir=Path(self.out.name).parent, max_size=CHUNK_BYTES, encoding="utf-8", newline="\n",
            )
            self.language = self._language(attrs)
            self.fence, self.backticks = 3, 0
        elif tag == "code":
            self.write("`")
        elif "author" in attrs.get("class", "").split() and tag in {"div", "p", "span"}:
            self.pending_breaks = 2
            self.write("## ")
        elif tag in _BLOCK or tag == "br":
            self.pending_breaks = max(self.pending_breaks, 1 if tag == "br" else 2)
        elif tag == "a" and not self.link:
            self.link = _destination(attrs.get("href", ""))
            if self.link:
                self.write("[")
        elif tag == "img":
            label = attrs.get("alt") or "image"
            url = _destination(attrs.get("src", ""))
            if not url:
                raise _invalid()
            # Remote images are links, never auto-loaded by this conversion.
            marker = "" if url.lstrip("<").lower().startswith(("http://", "https://")) else "!"
            self.write(marker + "[" + _label(" ".join(label.splitlines())) + "](" + url + ")")
            self.visible = True

    @staticmethod
    def _language(attrs):
        match = re.search(r"(?:^|\s)(?:language-|lang-)([\w+#.-]+)", attrs.get("class", ""))
        return match[1] if match else ""

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden:
                self.hidden_depth -= 1
                if self.hidden_depth == 0:
                    self.hidden = None
            return
        if self.pre is not None:
            if tag == "pre":
                # A pasted example can contain its own fenced transcript.
                # Use a longer delimiter so headings inside it stay literal.
                fence = "`" * self.fence
                self.write(fence + self.language + "\n")
                self.pre.seek(0)
                newline = True
                while chunk := self.pre.read(CHUNK_BYTES):
                    self.write(chunk)
                    newline = chunk.endswith("\n")
                    checkpoint()
                self.write(("" if newline else "\n") + fence)
                self.pre.close()
                self.pre = None
                self.pending_breaks = 2
            return
        if tag == "code":
            self.write("`")
        elif tag == "a" and self.link:
            self.write("](" + self.link + ")")
            self.link = ""
        elif tag in _BLOCK or tag in _HEADINGS:
            self.pending_breaks = 2
        elif tag in {"td", "th"}:
            self.write("\t")

    def handle_data(self, data):
        if self.hidden or not data:
            return
        if self.pre is not None:
            for ticks in re.finditer(r"`+", data):
                run = ticks.end() - ticks.start() + (self.backticks if ticks.start() == 0 else 0)
                self.fence = max(self.fence, run + 1)
            tail = len(data) - len(data.rstrip("`"))
            self.backticks = tail + (self.backticks if tail == len(data) else 0)
            self.pre.write(data)
            self.visible |= bool(data.strip())
            return
        if self.pending_breaks or not self.started:
            data = data.lstrip()
            if not data:
                return
        self.visible |= bool(data.strip())
        self.write(_label(data) if self.link else data)


@contextmanager
def markdown_projection(path: Path):
    """Keep the projection inside the owning source unit, including on rollback."""
    with path.open("r", encoding="utf-8-sig") as source:
        tmp = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".html-", suffix=".md",
                                          encoding="utf-8", newline="\n", delete=False)
        projected = Path(tmp.name)
        try:
            with tmp:
                parser = _Transcript(tmp)
                try:
                    since_release = 0
                    while chunk := source.read(CHUNK_BYTES):
                        parser.consume(chunk)
                        size = len(chunk.encode("utf-8"))
                        business_progress(byte_count=size)
                        since_release += size
                        if since_release >= MESSAGE_BYTES:
                            release_file_cache(source)
                            checkpoint()
                            since_release = 0
                    parser.consume("")
                    release_file_cache(source)
                    checkpoint()
                except UnicodeDecodeError as exc:
                    raise AdaptiveImportError("MARKDOWN_ENCODING_INVALID", "Expected UTF-8.", layer="file") from exc
                finally:
                    if parser.pre is not None:
                        parser.pre.close()
                if parser.hidden or parser.pre or parser.link or not parser.visible:
                    raise _invalid()
        except OSError as exc:
            reraise_storage_failure(exc)
            raise
        else:
            yield projected
        finally:
            projected.unlink(missing_ok=True)
