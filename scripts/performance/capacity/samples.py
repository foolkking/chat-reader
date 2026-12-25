"""Small synthetic wire examples only. Expected rows are authored independently of verifier methods."""

import io
import json
import uuid
import zipfile
import hashlib
from truth import Spec, Truth


def h(data):
    return hashlib.sha256(data).hexdigest()


def ident(i):
    return str(uuid.UUID(int=i + 100))


def js(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def jsonl(rows):
    return b"".join(js(r) + b"\n" for r in rows)


def info(data):
    return dict(byte_size=len(data), sha256=h(data))


def frag(b, n=17):
    for i in range(0, len(b), n):
        yield b[i : i + n]


def zipped(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", allowZip64=True) as z:
        for name, data in entries:
            item = zipfile.ZipInfo(name)
            item.compress_type = zipfile.ZIP_STORED
            with z.open(item, "w", force_zip64=True) as f:
                f.write(data)
    return out.getvalue()


class Sample:
    def __init__(self, revision=4, project=True, title=None):
        self.source = b"synthetic only fixture"
        self.data = [b"AAA-01", b"BBB-02", b"CCC-03"]
        self.spec = Spec("synthetic", tuple(map(h, self.data)), 6, len(self.source), h(self.source))
        self.sid = ident(1)
        self.zipid = ident(2)
        self.cid = ident(3)
        self.title = title or "合成 🧪"
        self.rev = revision
        self.pid = ident(4) if project else None
        self.name = "测试" if project else None
        self.counts = dict(
            conversations=1,
            messages=6,
            versions=6,
            source_refs=6,
            links=3,
            attachments=3,
            objects=3,
            project_links=1,
            headings=0,
        )
        self.summary = dict(
            id=self.cid,
            display_title=self.title,
            project_id=self.pid,
            project_name=self.name,
            message_count=6,
            turn_count=3,
            offline_revision=revision,
        )
        doc = str(uuid.uuid5(uuid.UUID(self.zipid), "conversation.md"))
        self.doc = doc
        self.rows = []
        self.api = []
        self.messages = []
        self.canon = []
        self.off = []
        self.refs = []
        self.links = []
        self.aa = []
        self.pre = []
        self.docs = [
            dict(document_type="conversation", message_id=None, message_version_id=None, title=self.title)
        ]
        self.profile = "conversation-zip-markdown-v1"
        self.md = (
            "---\n"
            + self.tags(
                dict(
                    format="chat-reader-markdown-export",
                    version=2,
                    conversation_id=self.cid,
                    title=self.title,
                    message_count=6,
                    content_scope="current_versions",
                    source_profile=self.profile,
                    exported_at="2026-12-25T00:00:00Z",
                )
            )
            + "---\n\n# "
            + self.title
            + "\n\n"
        )
        for k in range(6):
            i = k // 2
            user = k % 2 == 0
            role = "user" if user else "assistant"
            mid = ident(10 + k)
            vid = ident(40 - k)
            aid = ident(60 + i)
            oid = ident(70 + i)
            bid = ident(80 + i)
            fn = f"attachment-0000{i}.bin"
            member = str(uuid.uuid5(uuid.UUID(self.zipid), "assets/" + fn))
            prompt = f"Synthetic prompt {i}." if user else f"Synthetic response {i}."
            body = prompt + (f"\n\n[Attachment {i}](cr-asset://{aid})" if user else "")
            self.pre.append(dict(role=role, content=body.replace(aid, member), content_truncated=False))
            plain = body.replace("\n\n", " ")
            content = h(("markdown-normalizer-v2\n" + role + "\n" + body).encode())
            common = dict(id=mid, order_key=f"0000000{k + 1}", turn_index=k, role=role)
            origin = dict(
                source_type="adaptive_archive",
                source_profile=self.profile,
                source_message_id=f"archive:{doc}:message:{k + 1}",
                source_index=k,
            )
            sr = dict(record_type="source_ref", message_id=mid, **origin)
            self.refs.append(sr)
            row = dict(
                **common,
                **origin,
                conversation_id=self.cid,
                version_id=vid,
                version_owner=mid,
                current_version_id=vid,
                version_number=1,
                plain_text=plain,
                display_text=body,
                content_hash=content,
                message_hash=content,
                is_deleted=False,
                normalizer_version="markdown-normalizer-v2",
            )
            self.docs.append(
                dict(
                    message_id=mid,
                    message_version_id=vid,
                    document_type="message",
                    role=role,
                    order_key=row["order_key"],
                    turn_index=k,
                    title=self.title,
                    plain_text=plain,
                    search_text=role + " " + plain,
                )
            )
            blocks = [
                dict(id=ident(100 + k), block_index=0, plain_text=prompt, data={}, block_type="paragraph")
            ]
            if user:
                obj = info(self.data[i])
                occ = f"{doc}:{k}:1:{member}:0"
                link = dict(
                    message_id=mid,
                    message_version_id=vid,
                    occurrence_key=occ,
                    placement="inline",
                    block_index=1,
                )
                ext = dict(**link, relation_type="file", display_order=0, display_mode="card")
                a = dict(
                    id=aid,
                    conversation_id=self.cid,
                    original_filename=fn,
                    display_name=fn,
                    status="available",
                    source_type="adaptive_zip",
                    source_attachment_id=member,
                )
                row.update(
                    **ext,
                    attachment_id=aid,
                    object_id=oid,
                    render_block_id=bid,
                    **obj,
                    original_filename=fn,
                    display_name=fn,
                    attachment_source="adaptive_zip",
                    source_attachment_id=member,
                    attachment_conversation=self.cid,
                    block_attachment=aid,
                    resolution_status="resolved",
                    asset_status="available",
                    attachment_status="available",
                    attachment_deleted=False,
                    asset_deleted=False,
                )
                self.links.append(dict(record_type="attachment_ref", attachment_id=aid, **ext))
                self.api.append(
                    dict(
                        **a,
                        resolution_status="resolved",
                        occurrence_count=1,
                        current_occurrence_count=1,
                        message_count=1,
                        is_used=True,
                        asset_object=dict(id=oid, status="available", **obj),
                        occurrences=[
                            dict(
                                **link,
                                is_current_version=True,
                                message_role="user",
                                version_number=1,
                                message_order_key=row["order_key"],
                                render_block_id=bid,
                            )
                        ],
                    )
                )
                self.off.append(
                    dict(
                        **a,
                        **obj,
                        resolution_status="resolved",
                        message_id=mid,
                        message_version_id=vid,
                        downloadable=True,
                        occurrences=[dict(**ext, render_block_id=bid)],
                        content_path="assets/objects/" + oid,
                    )
                )
                self.aa.append(
                    dict(record_type="attachment", **a, resolution_status="not_included", asset_object=obj)
                )
                blocks.append(
                    dict(
                        id=bid,
                        block_index=1,
                        block_type="attachment",
                        data=dict(
                            attachmentId=aid,
                            attachmentOccurrences=[
                                dict(
                                    attachmentId=aid,
                                    messageVersionId=vid,
                                    occurrenceKey=occ,
                                    blockIndex=1,
                                    renderBlockId=bid,
                                    displayOrder=0,
                                    displayMode="card",
                                    relationType="file",
                                )
                            ],
                        ),
                    )
                )
                self.docs.append(
                    dict(
                        message_id=mid,
                        message_version_id=vid,
                        document_type="attachment",
                        role=role,
                        order_key=row["order_key"],
                        turn_index=k,
                        title=fn,
                        plain_text=fn,
                        search_text=fn + " " + fn,
                        metadata=dict(attachment_id=aid),
                    )
                )
            else:
                row.update(attachment_id=None, object_id=None, occurrence_key=None)
            self.rows.append(row)
            self.messages.append(
                dict(
                    **common,
                    conversation_id=self.cid,
                    current_version=dict(
                        id=vid, version_number=1, plain_text=plain, display_text=body, content_hash=content
                    ),
                    annotation_versions=[],
                    source_refs=[sr],
                    render_blocks=blocks,
                )
            )
            self.canon.append(
                dict(
                    record_type="message",
                    **common,
                    seq=k + 1,
                    current_version=dict(
                        id=vid,
                        number=1,
                        content_markdown=body,
                        content_hash=content,
                        normalizer_version="markdown-normalizer-v2",
                        based_on_version_id=None,
                    ),
                )
            )
            self.md += (
                "<!-- chat-reader-message\n"
                + self.tags(dict(id=mid, role=role, order_key=row["order_key"], created_at=None))
                + "-->\n\n"
            )
            self.md += "## " + role.title() + " · " + row["order_key"] + "\n\n" + prompt
            if user:
                self.md += "\n\nAttachment: " + fn + " (file not included in this export)"
            self.md += "\n\n<!-- /chat-reader-message -->\n\n"
        self.md = self.md.encode()

    def tags(self, obj):
        return "".join(k + ": " + json.dumps(v, ensure_ascii=False) + "\n" for k, v in obj.items())

    def truth(self, bind=True):
        t = Truth(self.spec, self.zipid, self.cid, self.title, self.pid, self.name, self.rev)
        if bind:
            t.bind(self.rows, self.counts)
        return t

    def records(self, mode="direct"):
        context = mode == "context"
        head = dict(
            record_type="manifest",
            format="chat-reader-canonical-jsonl",
            version=2,
            conversation=dict(id=self.cid, display_title=self.title, source_profile=self.profile),
            selection=dict(scope="all_current_messages", message_count=6),
            content=dict(
                format="markdown",
                versions="current_only",
                attachments="metadata_and_objects" if context else "metadata_only",
            ),
        )
        out = [head]
        if context:
            head.update(package_id=ident(122), conversation_revision=self.rev)
            head["selection"].update(first_message_seq=1, last_message_seq=6)
            if self.pid:
                out.append(
                    dict(
                        record_type="project_context",
                        project_id=self.pid,
                        name=self.name,
                        conversation_role="member",
                    )
                )
        for k, m in enumerate(self.canon):
            out.append(m)
            if not context:
                out.append(self.refs[k])
            elif k % 2 == 0:
                out.append(self.links[k // 2])
        if context:
            out.extend(self.refs[::-1])
        for a in self.aa:
            x = dict(a)
            obj = a["asset_object"]
            d = obj["sha256"]
            if mode in ("bundle", "context"):
                x.update(
                    resolution_status="available", object=dict(path=f"assets/objects/{d[:2]}/{d}", **obj)
                )
            if context:
                x.update(
                    resolution_status="resolved",
                    relation_status="active",
                    source=dict(
                        source_type=x.pop("source_type"), source_attachment_id=x.pop("source_attachment_id")
                    ),
                )
                del x["asset_object"], x["conversation_id"]
            out.append(x)
        if not context:
            out.extend(self.links[::-1])
        out.append(dict(record_type="end", record_count=len(out) + 1, message_count=6))
        return out

    def package(self, known=None, position=None):
        projects = [dict(id=self.pid, name=self.name, conversation_ids=[self.cid])] if self.pid else []
        item = dict(
            **self.summary,
            messages=self.messages,
            attachments=self.off[::-1],
            headings=[],
            search_documents=self.docs,
            reading_position=position,
        )
        return dict(
            format="chat-reader-offline-package",
            version=3,
            update_mode="conversation-delta",
            scope="conversation",
            scope_id=self.cid,
            catalog_revision="rev",
            projects=projects,
            asset_mode="all",
            base_revisions={} if known is None else {self.cid: known},
            conversations=[item] if known != self.rev else [],
        )

    def entries(self, known=None, position=None):
        return [("package.json", js(self.package(known, position)))] + (
            [(a["content_path"], b) for a, b in zip(self.off, self.data)] if known != self.rev else []
        )

    def bundle(self, context=False):
        rows = self.records("context" if context else "bundle")
        assets = [
            (a["object"]["path"], self.data[i])
            for i, a in enumerate(r for r in rows if r["record_type"] == "attachment")
        ]
        files = [("conversation.canjsonl", jsonl(rows))] + assets
        if context:
            files += [("annotations.md", "# 批注导出\n\n批注数：0\n".encode())]
        meta = dict(
            format="chat-reader-context-package",
            format_version="1.1",
            entrypoint="conversation.canjsonl",
            conversation_completeness="complete",
            asset_completeness="complete",
            files={k: info(b) for k, b in files},
            conversation=dict(
                id=self.cid,
                title=self.title,
                message_count=6,
                conversation_revision=self.rev,
                current_versions_only=True,
            ),
            attachments=dict(
                requested=True,
                metadata_included=True,
                binary_objects_included=True,
                record_count=3,
                reference_count=3,
                resolved_attachment_count=3,
                physical_object_count=3,
                available_object_count=3,
                missing_object_count=0,
                excluded_object_count=0,
                completeness="complete",
            ),
        )
        if context:
            meta.update(
                package_id=ident(122),
                assets=dict(total_available_bytes=18),
                scope=dict(
                    kind="full_conversation",
                    conversation_id=self.cid,
                    conversation_revision=self.rev,
                    first_message_seq=1,
                    last_message_seq=6,
                    is_complete_conversation=True,
                ),
                extensions={"chat_reader_continuation_export": dict(status="omitted_by_request")},
            )
        else:
            meta["attachments"]["total_available_bytes"] = 18
        return [("manifest.json", js(meta))] + files

    def cr(self, position=None):
        files = [
            (
                "conversation.json",
                js(
                    dict(
                        id=self.cid,
                        display_title=self.title,
                        message_count=6,
                        turn_count=3,
                        source_profile=self.profile,
                        project=dict(name=self.name) if self.pid else None,
                        reading_position=position,
                    )
                ),
            )
        ]
        rows = dict(
            messages=[],
            versions=[],
            blocks=[],
            source_refs=[],
            attachments=[],
            attachment_refs=[],
            search_documents=self.docs,
            headings=[],
            events=[],
        )
        for k, r in enumerate(self.rows):
            rows["messages"].append(
                {
                    f: r[f]
                    for f in (
                        "id",
                        "order_key",
                        "role",
                        "turn_index",
                        "current_version_id",
                        "content_hash",
                        "is_deleted",
                    )
                }
            )
            rows["versions"].insert(0, dict(**self.messages[k]["current_version"], message_id=r["id"]))
            rows["blocks"].extend(
                dict(**b, message_version_id=r["version_id"]) for b in self.messages[k]["render_blocks"]
            )
            rows["source_refs"].append(
                dict(
                    message_id=r["id"],
                    source_type=r["source_type"],
                    source_profile=r["source_profile"],
                    source_message_id=r["source_message_id"],
                    source_json_index=k,
                )
            )
        for i, a in enumerate(self.off):
            oid = ident(70 + i)
            files.append((a["content_path"], self.data[i]))
            rows["attachments"].append(
                dict(record_type="asset_object", id=oid, path=a["content_path"], **info(self.data[i]))
            )
            rows["attachments"].append(
                dict(
                    record_type="attachment",
                    id=a["id"],
                    asset_object_id=oid,
                    original_filename=a["original_filename"],
                    display_name=a["display_name"],
                    source_attachment_id=a["source_attachment_id"],
                )
            )
            rows["attachment_refs"].append(
                {
                    k: self.links[i][k]
                    for k in (
                        "attachment_id",
                        "message_version_id",
                        "relation_type",
                        "display_order",
                        "block_index",
                        "display_mode",
                    )
                }
            )
        files.extend((name + ".jsonl", jsonl(data)) for name, data in rows.items())
        counts = {k: len(v) for k, v in rows.items()}
        counts.update(attachments=3, asset_objects=3)
        entries = {
            k: dict(sha256=h(b), bytes=len(b), records=len(rows[k[:-6]]) if k.endswith(".jsonl") else 1)
            for k, b in files
        }
        return [
            (
                "manifest.json",
                js(
                    dict(
                        format="chat-reader-archive",
                        version=3,
                        scope="conversation",
                        canonical_schema_version=1,
                        summary=counts,
                        entries=entries,
                    )
                ),
            )
        ] + files

    def backup(self, mode, position=None):
        pid = self.pid or ident(400)
        data = dict(
            projects=[dict(id=pid, name=self.name, is_default=self.pid is None, is_archived=False)],
            conversations=[self.summary],
            project_conversations=[dict(project_id=pid, conversation_id=self.cid)],
            messages=[],
            message_versions=[],
            source_refs=[],
            attachments=[],
            asset_objects=[],
            attachment_occurrences=[],
            reading_positions=[position] if position else [],
            annotations=[],
            notebooks=[],
        )
        files = []
        for k, r in enumerate(self.rows):
            data["messages"].append(
                {
                    f: r[f]
                    for f in (
                        "id",
                        "conversation_id",
                        "order_key",
                        "role",
                        "turn_index",
                        "current_version_id",
                        "content_hash",
                        "is_deleted",
                    )
                }
            )
            data["message_versions"].insert(
                0, dict(**self.messages[k]["current_version"], message_id=r["id"])
            )
            data["source_refs"].append(
                dict(
                    message_id=r["id"],
                    source_type=r["source_type"],
                    source_profile=r["source_profile"],
                    source_message_id=r["source_message_id"],
                    source_json_index=k,
                )
            )
        for i, a in enumerate(self.off):
            oid = ident(70 + i)
            b = self.data[i]
            d = h(b)
            path = f"assets/objects/{d[:2]}/{d}"
            files.append((path, b))
            data["asset_objects"].append(dict(id=oid, archive_path=path, status="available", **info(b)))
            data["attachments"].append(dict(**a, asset_object_id=oid))
            data["attachment_occurrences"].append(self.links[i])
        personal = mode == "personal_cr"
        entries = []
        if not personal:
            data["users"] = []
        for k, v in data.items():
            b = jsonl(v)
            key = "data/" + k + ".jsonl"
            files.append((key, b))
            entries.append(dict(path=key, record_count=len(v), **info(b)))
        meta = dict(
            format="chat-reader-personal-archive" if personal else "chat-reader-system-archive",
            version=1 if personal else 5,
            canonical_entries=entries,
            assets=dict(
                attachment_records=3,
                physical_object_records=3,
                included_objects=3,
                missing_objects=0,
                missing_attachments=0,
                unbacked_attachments=0,
                complete=True,
            ),
        )
        return [("manifest.json", js(meta))] + files
