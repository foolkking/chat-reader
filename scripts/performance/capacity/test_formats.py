import io
import unittest
import gzip
from samples import Sample, frag, js, jsonl, info, zipped, ident
from truth import Reject, Spec
from wire import gzip_data, StreamJSON
from formats import canonical, directory, markdown, reopen


class Readback(unittest.TestCase):
    def setUp(self):
        self.s = Sample()
        self.t = self.s.truth()

    def rejects(self, fn, code=None, i=None):
        with self.assertRaises(Reject) as cm:
            fn()
        if code:
            self.assertEqual(cm.exception.code, code)
        if i is not None:
            self.assertEqual(cm.exception.index, i)

    def archive(self, entries, mode="offline", **kw):
        data = zipped(entries)
        return reopen(self.t, io.BytesIO(data), info(data), mode, catalog="rev", **kw)

    def db(self):
        self.s.truth()

    def test_canonical(self):
        self.assertEqual(len(self.t.business_sha), 64)

    def test_cannot_shrink(self):
        self.rejects(lambda: Spec("large", self.s.spec.hashes, 6, 18, self.s.spec.sha), "input.fixed")

    def test_db_swapped_order(self):
        r = self.s.rows
        r[0], r[1] = r[1], r[0]
        self.rejects(self.db, "db.message.role", 0)

    def test_db_swapped_hashes(self):
        a, b = self.s.rows[::2][:2]
        a["sha256"], b["sha256"] = b["sha256"], a["sha256"]
        self.rejects(self.db, "db.link.sha256", 0)

    def test_db_missing(self):
        self.s.rows.pop()
        self.rejects(self.db, "db.missing", 5)

    def test_db_missing_owner(self):
        self.s.rows[3]["version_owner"] = ident(10)
        self.rejects(self.db, "db.message.version_owner", 3)

    def test_db_wrong_body(self):
        self.s.rows[4]["display_text"] += "!"
        self.rejects(self.db, "db.version.display_text", 4)

    def test_db_extra_version(self):
        self.s.counts["versions"] += 1
        self.rejects(self.db, "db.count.versions")

    def test_db_two_conversations(self):
        self.s.counts["conversations"] = 2
        self.rejects(self.db, "db.count.conversations")

    def test_db_assistant_ref(self):
        self.s.rows[1]["attachment_id"] = ident(60)
        self.rejects(self.db, "db.assistant.attachment_id", 1)

    def test_db_wrong_block(self):
        self.s.rows[2]["block_index"] = 2
        self.rejects(self.db, "db.link.block_index", 1)

    def test_db_wrong_occurrence(self):
        self.s.rows[4]["occurrence_key"] += "1"
        self.rejects(self.db, "db.link.occurrence_key", 2)

    def test_db_duplicate_object(self):
        self.s.rows[2]["object_id"] = ident(70)
        self.rejects(self.db, "db.asset.duplicate", 1)

    def api(self):
        return directory(self.t, frag(js({"items": self.s.api}), 7))

    def test_directory_unordered(self):
        self.s.api.reverse()
        self.assertEqual(self.api()["references"], 3)

    def test_directory_two_plus_zero(self):
        a, b = self.s.api[:2]
        a["occurrences"] += b["occurrences"]
        b["occurrences"] = []
        self.rejects(self.api, "occurrence.count", 0)

    def test_directory_ref_shift(self):
        a, b = self.s.api[:2]
        a["occurrences"], b["occurrences"] = b["occurrences"], a["occurrences"]
        self.rejects(self.api, "api.ref.message_id", 0)

    def test_directory_duplicate(self):
        self.s.api[1] = self.s.api[0]
        self.rejects(self.api, "api.attachment.duplicate", 0)

    def test_directory_missing(self):
        self.s.api.pop(1)
        self.rejects(self.api, "api.attachment.missing", 1)

    def test_json_duplicate(self):
        self.rejects(lambda: StreamJSON(frag(b'{"a":0,"a":1}', 1)).read(), "json.duplicate_key")

    def test_json_tail(self):
        self.rejects(lambda: StreamJSON(frag(b"{}{}", 1)).read(), "json.trailing")

    def test_json_unicode(self):
        self.assertEqual(StreamJSON(frag(js({"a": ["🧪", 1.02]}), 1)).read()["a"][0], "🧪")

    def test_markdown(self):
        self.assertEqual(markdown(self.t, frag(self.s.md, 1))["messages"], 6)

    def test_markdown_placeholder(self):
        self.rejects(
            lambda: markdown(self.t, frag(self.s.md.replace(b"00000.bin", b"00001.bin"))), "md.line", 0
        )

    def test_markdown_nonempty(self):
        self.rejects(lambda: markdown(self.t, [b"x"]))

    def test_markdown_tail(self):
        self.rejects(lambda: markdown(self.t, [self.s.md + b"\n"]), "md.trailing")

    def can(self, data):
        return canonical(self.t, gzip_data(frag(data, 7)))

    def test_can(self):
        self.assertEqual(self.can(gzip.compress(jsonl(self.s.records())))["records"], 20)

    def test_can_crc(self):
        b = bytearray(gzip.compress(jsonl(self.s.records())))
        b[-8] ^= 1
        self.rejects(lambda: self.can(bytes(b)), "gzip.integrity")

    def test_can_truncated(self):
        self.rejects(lambda: self.can(gzip.compress(jsonl(self.s.records()))[:-1]), "gzip.truncated")

    def test_can_trailing(self):
        self.rejects(
            lambda: self.can(gzip.compress(jsonl(self.s.records())) + gzip.compress(b"")), "gzip.trailing"
        )

    def test_can_nonempty(self):
        self.rejects(lambda: self.can(b"x"))

    def test_can_sequence(self):
        r = self.s.records()
        r[1], r[3] = r[3], r[1]
        self.rejects(lambda: canonical(self.t, [jsonl(r)]), "can.message.id", 0)

    def test_can_version(self):
        r = self.s.records()
        r[1]["current_version"]["number"] = 2
        self.rejects(lambda: canonical(self.t, [jsonl(r)]), "can.version.number", 0)

    def test_can_end(self):
        r = self.s.records()
        r[-1]["record_count"] = 1
        self.rejects(lambda: canonical(self.t, [jsonl(r)]), "can.end.record_count")

    def test_can_shift(self):
        r = self.s.records()
        r[-2]["message_id"] = ident(12)
        self.rejects(lambda: canonical(self.t, [jsonl(r)]), "can.ref.message_id", 0)

    def test_batch(self):
        self.assertEqual(
            self.archive([("001-" + self.s.title + ".canonical.jsonl", jsonl(self.s.records()))], "batch")[
                "objects"
            ],
            0,
        )

    def test_bundle(self):
        self.assertEqual(self.archive(self.s.bundle(), "bundle")["objects"], 3)

    def test_context(self):
        self.assertEqual(self.archive(self.s.bundle(True), "context")["objects"], 3)

    def test_cr(self):
        self.assertEqual(self.archive(self.s.cr(), "conversation_cr")["messages"], 6)

    def test_offline(self):
        self.assertEqual(self.archive(self.s.entries())["objects"], 3)

    def test_offline_unchanged(self):
        self.assertEqual(self.archive(self.s.entries(4), known=4)["messages"], 0)

    def test_offline_update(self):
        self.assertEqual(self.archive(self.s.entries(3), known=3)["messages"], 6)

    def test_offline_stale(self):
        self.rejects(lambda: self.archive(self.s.entries(3), known=2), "offline.base_revisions")

    def test_offline_project(self):
        self.s.summary["project_id"] = ident(22)
        self.rejects(lambda: self.archive(self.s.entries()), "offline.conversation.project_id")

    def test_offline_project_catalog(self):
        self.s.pid = ident(22)
        self.rejects(lambda: self.archive(self.s.entries()), "offline.project.id")

    def test_offline_position(self):
        self.rejects(
            lambda: self.archive(self.s.entries(), position={"message_id": ident(12)}),
            "offline.position.type",
        )

    def test_offline_block(self):
        self.s.messages[2]["render_blocks"][1]["data"]["attachmentOccurrences"][0]["displayOrder"] = 7
        self.rejects(lambda: self.archive(self.s.entries()), "block.ref.displayOrder", 2)

    def test_offline_search(self):
        self.s.docs.pop()
        self.rejects(lambda: self.archive(self.s.entries()), "offline.conversation.search_documents")

    def test_offline_missing(self):
        self.rejects(lambda: self.archive(self.s.entries()[:-1]), "zip.object.missing", 2)

    def test_offline_reordered(self):
        self.s.messages.reverse()
        self.rejects(lambda: self.archive(self.s.entries()), "message.id", 0)

    def test_offline_extra(self):
        self.rejects(lambda: self.archive(self.s.entries() + [("extra", b"x")]), "zip.extra")

    def test_offline_escape(self):
        self.rejects(lambda: self.archive(self.s.entries() + [("../xx", b"x")]), "zip.member_name")

    def test_offline_duplicate(self):
        entries = self.s.entries()
        with self.assertWarns(UserWarning):
            self.rejects(lambda: self.archive(entries + [entries[-1]]), "zip.member_name")

    def test_offline_corrupt(self):
        entries = self.s.entries()
        entries[2] = (entries[2][0], b"DDD-04")
        self.rejects(lambda: self.archive(entries), "zip.object.sha256", 1)

    def test_offline_crc(self):
        data = zipped(self.s.entries()).replace(b"BBB-02", b"XXX-02")
        self.rejects(
            lambda: reopen(self.t, io.BytesIO(data), info(data), "offline", catalog="rev"),
            "zip.object.crc",
            1,
        )

    def test_offline_different_copy(self):
        data = zipped(self.s.entries())
        self.rejects(
            lambda: reopen(self.t, io.BytesIO(data), info(data[:-1] + b"?"), "offline", catalog="rev"),
            "zip.identity.sha256",
        )

    def test_offline_tail(self):
        data = zipped(self.s.entries()) + b"!"
        self.rejects(
            lambda: reopen(self.t, io.BytesIO(data), info(data), "offline", catalog="rev"), "zip.trailing"
        )
