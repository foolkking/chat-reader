"""Fixed-fixture v2 export and v3 offline package readers, independent of service serializers."""

import os
import re
import zipfile
import zlib
from hashlib import sha256
from truth import check, Reject, loads, fields, one, uid, key, role, phrase, filename, Seen, PROFILE
from wire import blocks, lines, StreamJSON, Count, measure


def pull(it, label, i=None):
    value = next(it, None)
    check(value is not None, label, i)
    return value


def markdown(t, it):
    src = lines(it)

    def line(text, k=None):
        check(pull(src, "md.truncated", k) == text.encode(), "md.line", k)

    def header(stop):
        obj = {}
        while True:
            row = pull(src, "md.truncated")
            if row == stop:
                return obj
            name, sep, val = row.partition(b": ")
            name = name.decode()
            check(sep and name not in obj, "md.header")
            obj[name] = loads(val)

    line("---")
    head = header(b"---")
    fields(
        head,
        dict(
            format="chat-reader-markdown-export",
            version=2,
            conversation_id=t.cid,
            title=t.title,
            message_count=t.s.count,
            content_scope="current_versions",
            source_profile=PROFILE,
        ),
        "md.header",
    )
    check(
        set(head)
        == {
            "format",
            "version",
            "conversation_id",
            "title",
            "message_count",
            "content_scope",
            "source_profile",
            "exported_at",
        }
        and head["exported_at"],
        "md.keys",
    )
    line("")
    line("# " + t.title)
    line("")
    for k in range(t.s.count):
        line("<!-- chat-reader-message", k)
        marker = header(b"-->")
        fields(marker, dict(id=t.mid[k], role=role(k), order_key=key(k), created_at=None), "md.marker", k)
        check(len(marker) == 4, "md.marker.keys", k)
        line("", k)
        line(f"## {role(k).title()} · {key(k)}", k)
        line("", k)
        line(phrase(k), k)
        if not k % 2:
            line("", k)
            line(f"Attachment: {filename(k // 2)} (file not included in this export)", k)
        line("", k)
        line("<!-- /chat-reader-message -->", k)
        line("", k)
    check(next(src, None) is None, "md.trailing")
    return dict(messages=t.s.count, placeholders=t.s.n)


def canonical(t, it, mode="direct", package=None):
    check(mode in ("direct", "batch", "bundle", "context"), "can.mode")
    context = mode == "context"
    binary = mode in ("bundle", "context")
    records = 0
    src = lines(it)

    def row(kind, i=None):
        nonlocal records
        r = loads(pull(src, "can.truncated", i))
        records += 1
        fields(r, dict(record_type=kind), "can.order", i)
        return r

    h = row("manifest")
    fields(h, dict(format="chat-reader-canonical-jsonl", version=2), "can.header")
    fields(
        h["conversation"], dict(id=t.cid, display_title=t.title, source_profile=PROFILE), "can.conversation"
    )
    fields(h["selection"], dict(scope="all_current_messages", message_count=t.s.count), "can.scope")
    fields(
        h["content"],
        dict(
            format="markdown",
            versions="current_only",
            attachments="metadata_and_objects" if context else "metadata_only",
        ),
        "can.content",
    )
    if context:
        fields(h, dict(package_id=str(uid(package)), conversation_revision=t.rev), "can.package")
        fields(h["selection"], dict(first_message_seq=1, last_message_seq=t.s.count), "can.selection")
        if t.project:
            fields(
                row("project_context"),
                dict(project_id=t.project, name=t.project_name, conversation_role="member"),
                "can.project",
            )
    refs = Seen(t.s.n, "can.ref")
    assets = Seen(t.s.n, "can.asset")

    def link(r, i):
        fields(r, dict(**t.extended(i), attachment_id=t.aid[i]), "can.ref", i)
        refs.add(i)

    for k in range(t.s.count):
        m = row("message", k)
        fields(m, dict(**t.common(k), seq=k + 1), "can.message", k)
        fields(
            m["current_version"],
            dict(
                id=t.vid[k],
                number=1,
                content_markdown=t.body(k),
                content_hash=t.hash(k),
                normalizer_version="markdown-normalizer-v2",
                based_on_version_id=None,
            ),
            "can.version",
            k,
        )
        if context:
            if not k % 2:
                link(row("attachment_ref", k), k // 2)
        else:
            fields(row("source_ref", k), t.ref(k), "can.source", k)
    if context:
        seen = Seen(t.s.count, "can.source")
        for j in range(t.s.count):
            r = row("source_ref", j)
            k = t.mid.lookup(r["message_id"], "can.source", j)
            seen.add(k)
            fields(r, t.ref(k), "can.source", k)
        seen.finish()
    for j in range(t.s.n):
        a = row("attachment", j)
        i = t.aid.lookup(a["id"], "can.attachment", j)
        assets.add(i)
        if context:
            fields(
                a,
                dict(
                    status="available",
                    display_name=filename(i),
                    original_filename=filename(i),
                    relation_status="active",
                    resolution_status="resolved",
                ),
                "context.attachment",
                i,
            )
            fields(
                a["source"],
                dict(source_type="adaptive_zip", source_attachment_id=t.member(i)),
                "context.source",
                i,
            )
        else:
            fields(
                a,
                dict(**t.attachment(i), resolution_status="available" if binary else "not_included"),
                "can.attachment",
                i,
            )
            fields(a["asset_object"], t.object(i), "can.object", i)
        if binary:
            fields(a["object"], dict(**t.object(i), path=t.bundle_path(i)), "can.path", i)
        else:
            check("object" not in a, "can.unexpected_binary", i)
    if not context:
        prev = None
        for j in range(t.s.n):
            r = row("attachment_ref", j)
            i = t.aid.lookup(r["attachment_id"], "can.link", j)
            link(r, i)
            check(prev is None or prev < r["message_version_id"], "can.ref_order", j)
            prev = r["message_version_id"]
    refs.finish()
    assets.finish()
    end = row("end")
    fields(end, dict(record_count=records, message_count=t.s.count), "can.end")
    check(next(src, None) is None, "can.trailing")
    return dict(messages=t.s.count, attachments=t.s.n, references=t.s.n, records=records)


def directory(t, it):
    seen = Seen(t.s.n, "api.attachment")
    root = StreamJSON(it).read({"items": lambda parser: parser.array(lambda a, j: t.item(a, seen, j))})
    seen.finish()
    fields(root, dict(items=t.s.n), "api.attachment")
    return dict(attachments=t.s.n, references=t.s.n)


class SearchDocs:
    def __init__(self, t):
        self.t = t
        self.messages = Seen(t.s.count, "search.message")
        self.assets = Seen(t.s.n, "search.asset")
        self.header = Seen(1, "search.header")

    def row(self, r, j):
        t = self.t
        kind = r["document_type"]
        if kind == "conversation":
            fields(r, dict(title=t.title, message_id=None, message_version_id=None), "search.conversation", j)
            self.header.add(0)
            return
        k = t.mid.lookup(r["message_id"], "search.message", j)
        fields(
            r,
            dict(message_version_id=t.vid[k], role=role(k), order_key=key(k), turn_index=k),
            "search.version",
            k,
        )
        if kind == "message":
            self.messages.add(k)
            fields(
                r,
                dict(plain_text=t.plain(k), title=t.title, search_text=role(k) + " " + t.plain(k)),
                "search.body",
                k,
            )
        else:
            check(kind == "attachment" and not k % 2, "search.kind", k)
            i = k // 2
            self.assets.add(i)
            fields(
                r,
                dict(title=filename(i), plain_text=filename(i), search_text=filename(i) + " " + filename(i)),
                "search.attachment",
                i,
            )
            fields(r["metadata"], dict(attachment_id=t.aid[i]), "search.owner", i)

    def finish(self):
        self.messages.finish()
        self.assets.finish()
        self.header.finish()


def offline_json(t, it, catalog, known, position):
    check(known is None or type(known) is int and 0 <= known <= t.rev, "offline.base")
    changed = known != t.rev
    assets = Seen(t.s.n, "offline.asset")
    search = SearchDocs(t)

    def msg(row, k):
        check(k < t.s.count, "offline.message.extra", k)
        t.message(row, k, True)

    def conv(c, j):
        check(changed and j == 0, "offline.extra", j)
        fields(
            c,
            dict(
                **t.summary(),
                messages=t.s.count,
                attachments=t.s.n,
                headings=[],
                search_documents=t.s.count + t.s.n + 1,
            ),
            "offline.conversation",
            j,
        )
        if position is None:
            fields(c, dict(reading_position=None), "offline.position")
        else:
            fields(c["reading_position"], position, "offline.position")
        assets.finish()
        search.finish()

    handlers = {
        "messages": lambda p: p.array(msg),
        "attachments": lambda p: p.array(lambda r, j: t.item(r, assets, j, True)),
        "search_documents": lambda p: p.array(search.row),
    }
    meta = StreamJSON(it).read({"conversations": lambda p: p.array(conv, handlers)})
    fields(
        meta,
        dict(
            format="chat-reader-offline-package",
            version=3,
            update_mode="conversation-delta",
            scope="conversation",
            scope_id=t.cid,
            asset_mode="all",
            catalog_revision=catalog,
            base_revisions={} if known is None else {t.cid: known},
            conversations=int(changed),
        ),
        "offline",
    )
    linked = [p for p in meta["projects"] if t.cid in p["conversation_ids"]]
    if t.project:
        fields(
            one(linked, "offline.project.count"),
            dict(id=t.project, name=t.project_name, conversation_ids=[t.cid]),
            "offline.project",
        )
    else:
        check(not linked, "offline.unexpected_project")
    return dict(
        conversations=int(changed), messages=t.s.count * changed, revision=t.rev, references=t.s.n * changed
    )


def _member(z, name, fn, expected=None):
    with z.open(name) as f:
        c = Count()
        out = fn(c.wrap(blocks(f)))
        actual = c.finish(expected, "zip.member")
        check(z.getinfo(name).file_size == actual["byte_size"], "zip.member.size")
    return out


def _objects(t, z, names, path, emit):
    h = sha256()
    for i in range(t.s.n):
        name = path(i)
        check(name in names, "zip.object.missing", i)
        names.remove(name)
        check(z.getinfo(name).file_size == t.s.each, "zip.object.size", i)
        try:
            with z.open(name) as f:
                result = measure(blocks(f), t.object(i), "zip.object", i)
        except (zipfile.BadZipFile, zlib.error, EOFError):
            raise Reject("zip.object.crc", i) from None
        h.update(f"{i}\t{result['byte_size']}\t{result['sha256']}\n".encode())
        if (i + 1) % 256 == 0 or i + 1 == t.s.n:
            emit(
                channel="zip_objects",
                objects=i + 1,
                byte_size=(i + 1) * t.s.each,
                prefix_sha256=h.hexdigest(),
            )


def _bundle(t, z, names, context, emit):
    names.remove("manifest.json")
    m = _member(z, "manifest.json", lambda it: StreamJSON(it).read())
    n = t.s.n
    fields(
        m,
        dict(
            format="chat-reader-context-package",
            format_version="1.1",
            entrypoint="conversation.canjsonl",
            conversation_completeness="complete",
            asset_completeness="complete",
        ),
        "bundle",
    )
    fields(
        m["conversation"],
        dict(
            id=t.cid,
            title=t.title,
            message_count=t.s.count,
            conversation_revision=t.rev,
            current_versions_only=True,
        ),
        "bundle.conversation",
    )
    fields(
        m["attachments"],
        dict(
            requested=True,
            metadata_included=True,
            binary_objects_included=True,
            record_count=n,
            reference_count=n,
            resolved_attachment_count=n,
            physical_object_count=n,
            available_object_count=n,
            missing_object_count=0,
            excluded_object_count=0,
            completeness="complete",
        ),
        "bundle.counts",
    )
    files = m["files"]
    check(set(files) == names, "bundle.files")
    if context:
        fields(
            m["scope"],
            dict(
                kind="full_conversation",
                conversation_id=t.cid,
                conversation_revision=t.rev,
                first_message_seq=1,
                last_message_seq=t.s.count,
                is_complete_conversation=True,
            ),
            "context.scope",
        )
        fields(m["assets"], dict(total_available_bytes=n * t.s.each), "context.bytes")
        fields(
            m["extensions"]["chat_reader_continuation_export"],
            dict(status="omitted_by_request"),
            "context.scope",
        )
        names.remove("annotations.md")

        def notes(it):
            body = b"".join(it).decode()
            check(body.startswith("# 批注导出\n") and "\n批注数：0\n" in body, "context.annotations")

        _member(z, "annotations.md", notes, files["annotations.md"])
    else:
        fields(m["attachments"], dict(total_available_bytes=n * t.s.each), "bundle.bytes")
    names.remove("conversation.canjsonl")
    package_id = m.get("package_id")
    result = _member(
        z,
        "conversation.canjsonl",
        lambda it: canonical(t, it, "context" if context else "bundle", package_id),
        files["conversation.canjsonl"],
    )
    for i in range(n):
        fields(files.get(t.bundle_path(i)), t.object(i), "bundle.object", i)
    del files, m
    _objects(t, z, names, t.bundle_path, emit)
    return result


def _signature(f):
    try:
        st = os.fstat(f.fileno())
    except (AttributeError, OSError):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


class WatchedFile:
    def __init__(self, file, guard):
        self.file = file
        self.guard = guard

    def read(self, *a):
        self.guard()
        return self.file.read(*a)

    def __getattr__(self, key):
        return getattr(self.file, key)


def reopen(t, f, wire, mode, *, catalog=None, known=None, position=None, emit=lambda **kw: None, guard=None):
    """Require the same digest as the completed download, hold this descriptor until all checks finish."""
    check(t.ready, "db.not_bound")
    check(set(wire) == {"byte_size", "sha256"}, "zip.identity")
    if guard:
        f = WatchedFile(f, guard)
    initial = _signature(f)
    f.seek(0)
    measure(blocks(f), wire, "zip.identity")
    check(wire["byte_size"] >= 22, "zip.short")
    f.seek(-22, 2)
    tail = f.read(22)
    check(tail[:4] == b"PK\x05\x06" and tail[-2:] == b"\x00\x00", "zip.trailing")
    f.seek(0)
    check(f.read(4) == b"PK\x03\x04", "zip.prefix")
    try:
        with zipfile.ZipFile(f, "r", allowZip64=True) as z:
            names = set()
            for j, m in enumerate(z.infolist()):
                name = m.filename
                check(
                    name == m.orig_filename
                    and name not in names
                    and not (m.flag_bits & 1)
                    and "\\" not in name
                    and ":" not in name
                    and not set(name.split("/")) & {"", ".", ".."}
                    and (m.external_attr >> 16) & 0o170000 in (0, 0o100000),
                    "zip.member_name",
                    j,
                )
                names.add(name)
            if mode == "offline":
                check(catalog and "package.json" in names, "offline.package")
                names.remove("package.json")
                result = _member(z, "package.json", lambda it: offline_json(t, it, catalog, known, position))
                if known != t.rev:
                    _objects(t, z, names, t.path, emit)
            elif mode == "batch":
                safe = (
                    re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", t.title))
                    .strip()[:80]
                    .encode()[:180]
                    .decode("utf8", "ignore")
                    .rstrip(" .")
                    or "conversation"
                )
                entry = "001-" + safe + ".canonical.jsonl"
                check(names == {entry}, "batch.entries")
                names.remove(entry)
                result = _member(z, entry, lambda it: canonical(t, it, "batch"))
            elif mode in ("context", "bundle"):
                result = _bundle(t, z, names, mode == "context", emit)
            elif mode == "conversation_cr":
                result = conversation_cr(t, z, names, position, emit)
            elif mode in ("personal_cr", "system_cr"):
                result = data_cr(t, z, names, mode, position, emit)
            else:
                raise Reject("zip.mode")
            check(not names, "zip.extra")
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise Reject("zip.integrity") from None
    except KeyError:
        raise Reject("zip.missing_field_or_member") from None
    check(_signature(f) == initial, "zip.changed")
    if initial is None:
        f.seek(0)
        measure(blocks(f), wire, "zip.changed")
    return dict(
        **result, objects=t.s.n if mode != "batch" and not (mode == "offline" and known == t.rev) else 0
    )


def conversation_cr(t, z, names, position, emit):
    names.remove("manifest.json")
    m = _member(z, "manifest.json", lambda it: StreamJSON(it).read())
    n = t.s.n
    fields(
        m,
        dict(format="chat-reader-archive", version=3, canonical_schema_version=1, scope="conversation"),
        "cr",
    )
    sizes = dict(
        messages=2 * n,
        versions=2 * n,
        blocks=3 * n,
        headings=0,
        search_documents=3 * n + 1,
        source_refs=2 * n,
        attachments=n,
        asset_objects=n,
        attachment_refs=n,
    )
    fields(m["summary"], sizes, "cr.summary")
    entries = m["entries"]
    check(names == set(entries), "cr.members")
    sizes["events"] = m["summary"]["events"]
    sizes["attachments"] = 2 * n

    def member(path, fn):
        names.remove(path)
        meta = entries[path]
        return _member(z, path, fn, dict(sha256=meta["sha256"], byte_size=meta["bytes"]))

    conv = member("conversation.json", lambda it: loads(b"".join(it)))
    fields(
        conv,
        dict(id=t.cid, display_title=t.title, message_count=2 * n, turn_count=n, source_profile=PROFILE),
        "cr.conversation",
    )
    if t.project:
        fields(conv["project"], dict(name=t.project_name), "cr.project")
    else:
        check(conv["project"] is None, "cr.project")
    if position is not None:
        fields(
            conv["reading_position"],
            {k: position[k] for k in ("message_id", "block_index", "scroll_offset", "anchor_data")},
            "cr.position",
        )
    else:
        check(conv["reading_position"] is None, "cr.position")
    seen = {
        k: Seen(v, "cr." + k)
        for k, v in sizes.items()
        if k not in ("search_documents", "events", "messages", "headings")
    }
    search = SearchDocs(t)

    def scan(it, kind):
        count = 0
        for j, r in enumerate(map(loads, lines(it))):
            count = j + 1
            check(j < sizes[kind] and isinstance(r, dict), "cr.extra", j)
            if kind == "messages":
                fields(
                    r,
                    dict(
                        **t.common(j), current_version_id=t.vid[j], content_hash=t.hash(j), is_deleted=False
                    ),
                    "cr.message",
                    j,
                )
            elif kind == "versions":
                k = t.mid.lookup(r["message_id"], "cr.message", j)
                seen[kind].add(k)
                fields(r, t.version(k), "cr.version", k)
            elif kind == "source_refs":
                k = t.mid.lookup(r["message_id"], "cr.source", j)
                seen[kind].add(k)
                fields(
                    r,
                    dict(
                        source_type="adaptive_archive",
                        source_profile=PROFILE,
                        source_message_id=t.source(k),
                        source_json_index=k,
                    ),
                    "cr.source",
                    k,
                )
            elif kind == "blocks":
                k = t.vid.lookup(r["message_version_id"], "cr.version", j)
                off = r["block_index"]
                check(type(off) is int and 0 <= off < 2 - k % 2, "cr.block", k)
                seen[kind].add(3 * (k // 2) + 2 * (k % 2) + off)
                if off == 1:
                    fields(r, dict(id=t.block[k // 2], block_type="attachment"), "cr.block", k)
                    fields(r["data"], dict(attachmentId=t.aid[k // 2]), "cr.block.asset", k)
                else:
                    fields(r, dict(plain_text=phrase(k)), "cr.block.text", k)
            elif kind == "attachments":
                if r["record_type"] == "asset_object":
                    i = t.oid.lookup(r["id"], "cr.object", j)
                    seen[kind].add(i)
                    seen["asset_objects"].add(i)
                    fields(r, dict(path=t.path(i), **t.object(i)), "cr.object", i)
                else:
                    i = t.aid.lookup(r["id"], "cr.attachment", j)
                    seen[kind].add(n + i)
                    fields(
                        r,
                        dict(
                            record_type="attachment",
                            asset_object_id=t.oid[i],
                            source_attachment_id=t.member(i),
                            original_filename=filename(i),
                            display_name=filename(i),
                        ),
                        "cr.attachment",
                        i,
                    )
            elif kind == "attachment_refs":
                i = t.aid.lookup(r["attachment_id"], "cr.ref", j)
                seen[kind].add(i)
                fields(
                    r,
                    dict(
                        message_version_id=t.vid[2 * i],
                        display_order=0,
                        relation_type="file",
                        block_index=1,
                        display_mode="card",
                    ),
                    "cr.ref",
                    i,
                )
            elif kind == "search_documents":
                search.row(r, j)
        check(
            count == sizes[kind] and count == entries[kind + ".jsonl"]["records"], "cr.count." + kind, count
        )

    for kind in sizes:
        if kind != "asset_objects":
            member(kind + ".jsonl", lambda it: scan(it, kind))
    for s in seen.values():
        s.finish()
    search.finish()
    for i in range(n):
        fields(entries.get(t.path(i)), dict(bytes=t.s.each, sha256=t.s.hashes[i], records=1), "cr.asset", i)
    _objects(t, z, names, t.path, emit)
    return dict(messages=2 * n, references=n, versions=2 * n)


def data_cr(t, z, names, mode, position, emit):
    """Isolated personal v1 / system v5 export, no restore and no credential or environment fields."""
    names.remove("manifest.json")
    m = _member(z, "manifest.json", lambda it: StreamJSON(it).read())
    n = t.s.n
    personal = mode == "personal_cr"
    fields(
        m,
        dict(
            format="chat-reader-personal-archive" if personal else "chat-reader-system-archive",
            version=1 if personal else 5,
        ),
        "backup",
    )
    fields(
        m["assets"],
        dict(
            attachment_records=n,
            physical_object_records=n,
            included_objects=n,
            missing_objects=0,
            missing_attachments=0,
            unbacked_attachments=0,
            complete=True,
        ),
        "backup.assets",
    )
    required = dict(
        conversations=1,
        project_conversations=1,
        messages=2 * n,
        message_versions=2 * n,
        source_refs=2 * n,
        attachments=n,
        asset_objects=n,
        attachment_occurrences=n,
        reading_positions=int(position is not None),
        annotations=0,
        notebooks=0,
    )
    tables = {}
    for entry in m["canonical_entries"]:
        path = entry["path"]
        match = re.fullmatch(r"data/([a-z0-9_]+)\.jsonl", path)
        check(match and path in names and match[1] not in tables, "backup.table")
        tables[match[1]] = entry
    check(set(required) | {"projects"} <= tables.keys(), "backup.missing_table")
    seen = {
        k: Seen(required[k], "backup." + k)
        for k in ("message_versions", "source_refs", "attachments", "asset_objects", "attachment_occurrences")
    }
    linked = []
    projects = {}

    def scan(it, kind, count):
        if kind in required:
            check(required[kind] == count, "backup.count." + kind)
        actual = 0
        for j, r in enumerate(map(loads, lines(it))):
            check(j < count and isinstance(r, dict), "backup.row", j)
            actual += 1
            if kind == "messages":
                fields(
                    r,
                    dict(
                        **t.common(j),
                        conversation_id=t.cid,
                        current_version_id=t.vid[j],
                        content_hash=t.hash(j),
                        is_deleted=False,
                    ),
                    "backup.message",
                    j,
                )
            elif kind == "message_versions":
                k = t.mid.lookup(r["message_id"], "backup.message", j)
                seen[kind].add(k)
                fields(r, t.version(k), "backup.version", k)
            elif kind == "source_refs":
                k = t.mid.lookup(r["message_id"], "backup.source", j)
                seen[kind].add(k)
                fields(
                    r,
                    dict(
                        source_type="adaptive_archive",
                        source_profile=PROFILE,
                        source_message_id=t.source(k),
                        source_json_index=k,
                    ),
                    "backup.source",
                    k,
                )
            elif kind == "asset_objects":
                i = t.oid.lookup(r["id"], "backup.object", j)
                seen[kind].add(i)
                fields(
                    r,
                    dict(**t.object(i), archive_path=t.bundle_path(i), status="available"),
                    "backup.object",
                    i,
                )
            elif kind == "attachments":
                i = t.aid.lookup(r["id"], "backup.attachment", j)
                seen[kind].add(i)
                fields(
                    r,
                    dict(**t.attachment(i), asset_object_id=t.oid[i], resolution_status="resolved"),
                    "backup.attachment",
                    i,
                )
            elif kind == "attachment_occurrences":
                i = t.aid.lookup(r["attachment_id"], "backup.ref", j)
                seen[kind].add(i)
                expected = t.extended(i)
                del expected["message_id"]
                fields(r, expected, "backup.ref", i)
            elif kind == "conversations":
                fields(
                    r,
                    dict(
                        id=t.cid,
                        display_title=t.title,
                        message_count=2 * n,
                        turn_count=n,
                        offline_revision=t.rev,
                    ),
                    "backup.conversation",
                )
            elif kind == "project_conversations":
                fields(r, dict(conversation_id=t.cid), "backup.project_ref")
                linked.append(r["project_id"])
            elif kind == "projects":
                check(r["id"] not in projects, "backup.project.duplicate", j)
                projects[r["id"]] = (r["name"], r["is_default"], r["is_archived"])
            elif kind == "reading_positions":
                fields(r, position, "backup.position")
        check(actual == count, "backup.record_count")

    for kind, entry in tables.items():
        name = entry["path"]
        names.remove(name)
        _member(
            z,
            name,
            lambda it: scan(it, kind, entry["record_count"]),
            dict(sha256=entry["sha256"], byte_size=entry["byte_size"]),
        )
    for group in seen.values():
        group.finish()
    pid = one(linked, "backup.project_count")
    check(pid in projects, "backup.project.unknown")
    if t.project:
        check(pid == t.project and projects[pid] == (t.project_name, False, False), "backup.project")
    else:
        check(projects[pid][1:] == (True, False), "backup.default")
    _objects(t, z, names, t.bundle_path, emit)
    return dict(messages=2 * n, references=n, versions=2 * n, tables=len(tables))
