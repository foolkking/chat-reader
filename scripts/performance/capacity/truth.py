"""Independent truth for release-d-reader-capacity-v1. No importer or replay code is imported."""

from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
from uuid import UUID, uuid5
import json
import re

LARGE = (
    "4373fe1afe40913713cd9068bc166b84531d148088ceadddb529412614834b5e",
    "a75d93a7ad235b071db43244b8d3ed658cdc10628d48bae81e206da194504a5c",
    4300602183,
    15000,
    286332,
)
SMALL = (
    "68e37d953e91e7d99d837b976a726b2738da405f20c326c2bd5ee6827ef55669",
    "2d8ee28e74e88df3d521d82a9623cbc02d864df98f67b8b6597bcf7cba2be285",
    16871,
    12,
    1024,
)
ORDINAL = "3882d770332191d1082ece6bed39112a51e1378a1a802821a7dc8bacb06eae07"
HEAD64 = "7d02f15eba53c1ff5a841544644c7ae397d26298384d32af951581589958f7a3"
PROFILE = "conversation-zip-markdown-v1"
NORMALIZER = "markdown-normalizer-v2"


class Reject(Exception):
    def __init__(self, code, index=None):
        self.code, self.index = code, index
        super().__init__(code, index)


def check(ok, code, i=None):
    if not ok:
        raise Reject(code, i)


def fields(row, expected, label, i=None):
    check(isinstance(row, dict), label + ".type", i)
    for k, v in expected.items():
        check(k in row and type(row[k]) is type(v) and row[k] == v, label + "." + k, i)


def one(values, label, i=None):
    check(isinstance(values, list) and len(values) == 1, label, i)
    return values[0]


def uid(value, label="uuid", i=None):
    try:
        u = UUID(str(value))
        check(str(u) == str(value) and u.int != 0, label, i)
        return u
    except ValueError:
        raise Reject(label, i) from None


def filename(i):
    return f"attachment-{i:05d}.bin"


def asset_path(i):
    return "assets/" + filename(i)


def role(k):
    return "assistant" if k % 2 else "user"


def key(k):
    return f"{k + 1:08d}"


def phrase(k):
    return f"Synthetic {'response' if k % 2 else 'prompt'} {k // 2}."


def digest(b):
    return sha256(b).hexdigest()


def strict_dict(pairs):
    result = {}
    for k, v in pairs:
        check(k not in result, "json.duplicate_key")
        result[k] = v
    return result


def bad_constant(_):
    raise Reject("json.constant")


def loads(raw):
    try:
        return json.loads(raw, object_pairs_hook=strict_dict, parse_constant=bad_constant)
    except (ValueError, UnicodeError):
        raise Reject("json.invalid") from None


@dataclass(frozen=True)
class Spec:
    name: str
    hashes: tuple
    each: int
    size: int
    sha: str

    @property
    def n(self):
        return len(self.hashes)

    @property
    def count(self):
        return 2 * self.n

    @property
    def ledger(self):
        h = sha256()
        for i, s in enumerate(self.hashes):
            h.update(f"{i}\t{asset_path(i)}\t{self.each}\t{s}\n".encode("ascii"))
        return h.hexdigest()

    def __post_init__(self):
        check(self.n and len(set(self.hashes)) == self.n and self.each > 0 and self.size > 0, "input.unique")
        check(all(re.fullmatch("[0-9a-f]{64}", h) for h in (*self.hashes, self.sha)), "input.hash")
        if self.name != "synthetic":
            check(self.name in ("small", "large"), "input.profile")
            spec = LARGE if self.name == "large" else SMALL
            check((self.sha, self.size, self.n, self.each) == spec[1:], "input.fixed")
            check(
                self.ledger
                == (
                    ORDINAL
                    if self.name == "large"
                    else "ba429ec7499d23110d80607ae12bb4d8d966404c4b4374422246c513ec99b52c"
                ),
                "input.ledger",
            )

    @classmethod
    def fixed(cls, path):
        path = Path(path)
        check(path.name in ("large.json", "small.json"), "input.filename")
        ms, h, z, n, b = LARGE if path.stem == "large" else SMALL
        raw = path.read_bytes()
        check(digest(raw) == ms, "input.meta_sha256")
        m = loads(raw)
        fields(
            m,
            dict(
                fixture_version="release-d-reader-capacity-v1",
                seed=20260814,
                profile="attachment_metadata",
                message_count=n * 2,
                turn_count=n,
                attachment_count=n,
                unique_asset_content_count=n,
                attachment_bytes_each=b,
                attachment_payload_bytes=n * b,
                expected_attachment_reference_count=n,
                source_bytes=z,
                sha256=h,
                compression="stored",
                zip64=(path.stem == "large"),
            ),
            "input",
        )
        return cls(path.stem, tuple(m["attachment_hashes"]), b, z, h)


class Index:
    """Only compact UUIDs and reverse ordinals in memory. No text or IDs written to disk."""

    def __init__(self):
        self.keys = []
        self.order = {}

    def add(self, v, kind, i):
        b = uid(v, kind, i).bytes
        check(b not in self.order, kind + ".duplicate", i)
        self.order[b] = len(self.keys)
        self.keys.append(b)

    def __getitem__(self, i):
        return str(UUID(bytes=self.keys[i]))

    def lookup(self, v, kind, i):
        b = uid(v, kind, i).bytes
        check(b in self.order, kind + ".unknown", i)
        return self.order[b]


class Seen:
    def __init__(self, n, label):
        self.flags = bytearray(n)
        self.label = label

    def add(self, i):
        check(0 <= i < len(self.flags), self.label + ".extra", i)
        check(not self.flags[i], self.label + ".duplicate", i)
        self.flags[i] = 1

    def finish(self):
        if 0 in self.flags:
            raise Reject(self.label + ".missing", self.flags.index(0))


class Truth:
    def __init__(self, spec, source_id, cid, title, project_id=None, project_name=None, revision=1):
        self.s = spec
        self.root = uid(source_id)
        self.cid = str(uid(cid))
        self.title = title
        self.doc = str(uuid5(self.root, "conversation.md"))
        self.project = str(uid(project_id)) if project_id is not None else None
        self.project_name = project_name
        self.rev = revision
        check(
            bool(title)
            and (self.project is None) == (project_name is None)
            and type(revision) is int
            and revision > 0,
            "scope",
        )
        self.mid = Index()
        self.vid = Index()
        self.aid = Index()
        self.oid = Index()
        self.block = Index()
        self.ready = False

    def member(self, i):
        return str(uuid5(self.root, asset_path(i)))

    def occ(self, i):
        return f"{self.doc}:{2 * i}:1:{self.member(i)}:0"

    def source(self, k):
        return f"archive:{self.doc}:message:{k + 1}"

    def body(self, k):
        i = k // 2
        return phrase(k) if k % 2 else phrase(k) + f"\n\n[Attachment {i}](cr-asset://{self.aid[i]})"

    def plain(self, k):
        return " ".join(self.body(k).split())

    def hash(self, k):
        return digest(f"{NORMALIZER}\n{role(k)}\n{self.body(k)}".encode())

    def object(self, i):
        return dict(sha256=self.s.hashes[i], byte_size=self.s.each)

    def path(self, i):
        return "assets/objects/" + self.oid[i]

    def bundle_path(self, i):
        h = self.s.hashes[i]
        return f"assets/objects/{h[:2]}/{h}"

    def common(self, k):
        return dict(id=self.mid[k], role=role(k), order_key=key(k), turn_index=k)

    def link(self, i):
        return dict(
            message_id=self.mid[2 * i],
            message_version_id=self.vid[2 * i],
            occurrence_key=self.occ(i),
            placement="inline",
            block_index=1,
        )

    def extended(self, i):
        return dict(**self.link(i), relation_type="file", display_mode="card", display_order=0)

    def attachment(self, i):
        return dict(
            id=self.aid[i],
            conversation_id=self.cid,
            original_filename=filename(i),
            display_name=filename(i),
            status="available",
            source_type="adaptive_zip",
            source_attachment_id=self.member(i),
        )

    def summary(self):
        return dict(
            id=self.cid,
            display_title=self.title,
            project_id=self.project,
            project_name=self.project_name,
            message_count=self.s.count,
            turn_count=self.s.n,
            offline_revision=self.rev,
        )

    def ref(self, k):
        return dict(
            record_type="source_ref",
            message_id=self.mid[k],
            source_message_id=self.source(k),
            source_index=k,
            source_type="adaptive_archive",
            source_profile=PROFILE,
        )

    def version(self, k):
        return dict(
            id=self.vid[k],
            version_number=1,
            display_text=self.body(k),
            plain_text=self.plain(k),
            content_hash=self.hash(k),
        )

    def bind(self, rows, counts, emit=lambda **kw: None):
        check(not self.mid.keys, "db.already_bound")
        n = self.s.n
        fields(
            counts,
            dict(
                conversations=1,
                messages=2 * n,
                versions=2 * n,
                source_refs=2 * n,
                links=n,
                attachments=n,
                objects=n,
                project_links=1,
                headings=0,
            ),
            "db.count",
        )
        h = sha256()
        total = 0
        for k, r in enumerate(rows):
            check(k < 2 * n, "db.extra", k)
            i = k // 2
            self.mid.add(r["id"], "db.message", k)
            self.vid.add(r["version_id"], "db.version", k)
            fields(
                r,
                dict(
                    **self.common(k),
                    conversation_id=self.cid,
                    version_owner=self.mid[k],
                    current_version_id=self.vid[k],
                    version_number=1,
                    source_index=k,
                    source_message_id=self.source(k),
                    source_type="adaptive_archive",
                    source_profile=PROFILE,
                    is_deleted=False,
                    normalizer_version=NORMALIZER,
                ),
                "db.message",
                k,
            )
            if k % 2:
                fields(r, dict(attachment_id=None, object_id=None, occurrence_key=None), "db.assistant", k)
            else:
                self.aid.add(r["attachment_id"], "db.attachment", i)
                self.oid.add(r["object_id"], "db.asset", i)
                self.block.add(r["render_block_id"], "db.block", i)
                fields(
                    r,
                    dict(
                        **self.extended(i),
                        **self.object(i),
                        original_filename=filename(i),
                        display_name=filename(i),
                        source_attachment_id=self.member(i),
                        attachment_conversation=self.cid,
                        attachment_source="adaptive_zip",
                        block_attachment=self.aid[i],
                        asset_status="available",
                        attachment_status="available",
                        resolution_status="resolved",
                        asset_deleted=False,
                        attachment_deleted=False,
                    ),
                    "db.link",
                    i,
                )
            fields(
                r,
                dict(
                    display_text=self.body(k),
                    plain_text=self.plain(k),
                    content_hash=self.hash(k),
                    message_hash=self.hash(k),
                ),
                "db.version",
                k,
            )
            canonical = phrase(k) if k % 2 else phrase(k) + f"\n\n[Attachment {i}]({asset_path(i)})"
            h.update(
                f"{k}\t{role(k)}\t{key(k)}\t1\t{digest(canonical.encode())}\t{self.s.hashes[i] if k % 2 == 0 else '-'}\n".encode()
            )
            total += 1
            if total % 512 == 0 or total == 2 * n:
                emit(
                    channel="canonical", messages=total, objects=(total + 1) // 2, prefix_sha256=h.hexdigest()
                )
        check(total == 2 * n, "db.missing", total)
        self.business_sha = h.hexdigest()
        self.ready = True
        return self.business_sha

    def message(self, row, k, offline=False):
        fields(row, dict(**self.common(k), conversation_id=self.cid), "message", k)
        fields(row.get("current_version"), self.version(k), "version", k)
        if offline:
            fields(one(row.get("source_refs"), "offline.source_count", k), self.ref(k), "offline.source", k)
            fields(row, dict(annotation_versions=[]), "offline.history", k)
            blocks = row.get("render_blocks")
            check(isinstance(blocks, list) and len(blocks) == 2 - k % 2, "offline.blocks", k)
            for j, b in enumerate(blocks):
                fields(b, dict(block_index=j), "block", k)
                occ = b["data"].get("attachmentOccurrences", [])
                if j == 0:
                    check(occ == [] and b["plain_text"] == phrase(k), "block.body", k)
                else:
                    i = k // 2
                    fields(b, dict(id=self.block[i], block_type="attachment"), "block", k)
                    fields(b["data"], dict(attachmentId=self.aid[i]), "block.asset", k)
                    fields(
                        one(occ, "block.count", k),
                        dict(
                            attachmentId=self.aid[i],
                            messageVersionId=self.vid[k],
                            occurrenceKey=self.occ(i),
                            blockIndex=1,
                            renderBlockId=self.block[i],
                            displayOrder=0,
                            displayMode="card",
                            relationType="file",
                        ),
                        "block.ref",
                        k,
                    )

    def item(self, row, seen, j, offline=False):
        i = self.aid.lookup(row["id"], "attachment", j)
        seen.add(i)
        fields(row, dict(**self.attachment(i), resolution_status="resolved"), "attachment", i)
        occ = one(row.get("occurrences"), "occurrence.count", i)
        if offline:
            fields(
                row,
                dict(
                    **self.object(i),
                    message_id=self.mid[2 * i],
                    message_version_id=self.vid[2 * i],
                    content_path=self.path(i),
                    downloadable=True,
                ),
                "offline.asset",
                i,
            )
            fields(occ, dict(**self.extended(i), render_block_id=self.block[i]), "offline.ref", i)
        else:
            fields(
                row,
                dict(occurrence_count=1, current_occurrence_count=1, message_count=1, is_used=True),
                "api.count",
                i,
            )
            fields(
                row["asset_object"],
                dict(**self.object(i), id=self.oid[i], status="available"),
                "api.asset",
                i,
            )
            fields(
                occ,
                dict(
                    **self.link(i),
                    render_block_id=self.block[i],
                    is_current_version=True,
                    message_role="user",
                    message_order_key=key(2 * i),
                    version_number=1,
                ),
                "api.ref",
                i,
            )
        return i


# Run on a dedicated idle psycopg connection in the NEW isolated database only.
COUNTS = """SELECT (SELECT count(*) FROM conversations) AS conversations,
 (SELECT count(*) FROM messages) AS messages, (SELECT count(*) FROM message_versions) AS versions,
 (SELECT count(*) FROM source_message_refs) AS source_refs, (SELECT count(*) FROM message_version_attachments) AS links,
 (SELECT count(*) FROM attachments) AS attachments, (SELECT count(*) FROM asset_objects) AS objects,
 (SELECT count(*) FROM project_conversations) AS project_links, (SELECT count(*) FROM headings) AS headings"""
ROWS = """SELECT m.id::text AS id,m.conversation_id::text AS conversation_id,m.role,m.order_key,m.turn_index,
 m.is_deleted,m.current_version_id::text AS current_version_id,m.content_hash AS message_hash,
 v.id::text AS version_id,v.message_id::text AS version_owner,v.version_number,v.display_text,v.plain_text,
 v.content_hash,v.normalizer_version,s.source_type,s.source_profile,s.source_message_id,
 coalesce(s.source_json_index,s.source_markdown_index) AS source_index,
 m.id::text AS message_id,l.message_version_id::text AS message_version_id,l.attachment_id::text AS attachment_id,
 l.occurrence_key,l.placement,l.block_index,l.relation_type,l.display_mode,l.display_order,
 b.id::text AS render_block_id,b.data->>'attachmentId' AS block_attachment,a.original_filename,a.display_name,
 a.source_attachment_id,a.conversation_id::text AS attachment_conversation,a.source_type AS attachment_source,
 a.status AS attachment_status,a.resolution_status,a.deleted_at IS NOT NULL AS attachment_deleted,
 o.id::text AS object_id,o.sha256,o.byte_size,o.status AS asset_status,
 (o.deleted_at IS NOT NULL OR o.storage_deleted_at IS NOT NULL) AS asset_deleted
 FROM messages m LEFT JOIN message_versions v ON v.id=m.current_version_id
 LEFT JOIN source_message_refs s ON s.message_id=m.id
 LEFT JOIN message_version_attachments l ON l.message_version_id=v.id
 LEFT JOIN render_blocks b ON b.message_version_id=v.id AND b.block_index=l.block_index
 LEFT JOIN attachments a ON a.id=l.attachment_id LEFT JOIN asset_objects o ON o.id=a.asset_object_id
 ORDER BY m.order_key,l.display_order"""
HEADER = """SELECT c.id::text AS id,c.display_title,c.message_count,c.turn_count,c.offline_revision,
 CASE WHEN NOT p.is_default THEN p.id::text END AS project_id,
 CASE WHEN NOT p.is_default THEN p.name END AS project_name,p.is_default AS default_project,
 p.is_archived AS project_archived,c.source_profile,c.status FROM conversations c
 LEFT JOIN project_conversations pc ON pc.conversation_id=c.id LEFT JOIN projects p ON p.id=pc.project_id"""


def records(cur):
    keys = [c[0] for c in cur.description]
    for row in cur:
        yield row if isinstance(row, dict) else dict(zip(keys, row, strict=True))


def postgres(conn, t, emit=lambda **kw: None):
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute(COUNTS)
            counts = one(list(records(cur)), "db.counts")
            cur.execute(HEADER)
            fields(
                one(list(records(cur)), "db.scope"),
                dict(
                    **t.summary(),
                    source_profile=PROFILE,
                    status="active",
                    default_project=t.project is None,
                    project_archived=False,
                ),
                "db.scope",
            )
        with conn.cursor(name="capacity_readback") as cur:
            cur.itersize = 128
            cur.execute(ROWS)
            return t.bind(records(cur), counts, emit)
