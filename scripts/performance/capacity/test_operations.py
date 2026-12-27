from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import monitor
import preload
from operations import Reject, digest, multipart, reader_zip, transfer, verify_batch, verify_copies, wait, window


class OperationContracts(unittest.TestCase):
    def test_batch_requires_selected_order_and_complete_current_versions(self):
        originals = [(cid, [dict(id=cid, role="user", current_version=dict(id="v", display_text=cid))])
                     for cid in ("second", "first")]

        def pack(ids=("second", "first"), *, body=None, version="v", count=3):
            buf = BytesIO()
            with ZipFile(buf, "w") as z:
                for index, cid in enumerate(ids, 1):
                    rows = [
                        dict(record_type="manifest", format="chat-reader-canonical-jsonl", version=2,
                             conversation=dict(id=cid)),
                        dict(record_type="message", id=cid, role="user",
                             current_version=dict(id=version, content_markdown=body or cid)),
                        dict(record_type="end", message_count=1, record_count=count),
                    ]
                    z.writestr(f"{index:03}-fixture.canonical.jsonl", "\n".join(map(json.dumps, rows)))
            return buf.getvalue()

        verify_batch(pack(), originals)
        for blob in (pack(["first", "second"]), pack(["second"]), pack(["second", "second"]),
                     pack(body="wrong"), pack(version="old"), pack(count=4)):
            with self.assertRaises(Reject):
                verify_batch(blob, originals)

    def test_preload_cannot_fork_with_database_connections_threads_or_sockets(self):
        pool = Mock()
        with patch("preload.os.listdir") as threads, patch("preload.Path.iterdir") as files:
            for idle, used, count, socket in ((1, 0, 1, False), (0, 1, 1, False),
                                              (0, 0, 2, False), (0, 0, 1, True)):
                pool.checkedin.return_value, pool.checkedout.return_value = idle, used
                threads.return_value = list(range(count))
                handle = Mock()
                handle.is_socket.return_value = socket
                files.return_value = [handle]
                with self.assertRaises(RuntimeError):
                    preload.ensure_clean(pool)
            files.return_value = []
            preload.ensure_clean(pool)

    def test_preload_coordinator_is_not_a_running_api_or_worker(self):
        cmd = "python -B /lab/preload.py"
        self.assertEqual(monitor.role("python", cmd), "setup_and_other")
        self.assertEqual(monitor.role("reader-worker", cmd), "worker")
        self.assertEqual(monitor.role("reader-api", cmd), "api")
        self.assertEqual(monitor.role("reader-api", "other"), "setup_and_other")

    def test_restore_requires_every_original_and_exact_multiplicity(self):
        a = ((("user", "question"),), ("asset-a",))
        b = ((("user", "question"),), ("asset-b",))
        source = {1: a, 2: a, 3: b}
        restored = dict(source, **{"new1": a, "new2": b, "new3": a})
        verify_copies(source, restored)
        for wrong in (source, {**restored, 1: b}, {**restored, "new3": b}, {**restored, 4: a}):
            with self.assertRaises(Reject):
                verify_copies(source, wrong)

    def test_stop_on_first_failed_resource_wait_or_retry(self):
        for row in ({"status": "failed"}, {"status": "queued", "phase": "waiting_resources"},
                    {"status": "committed", "attempt_count": 2}, {"status": "processing", "phase": "resource_paused"},
                    {"status": "paused"}, {"status": "processing", "failure": {"error": "example"}}):
            client = Mock()
            client.get.return_value = row
            with self.assertRaises(Reject):
                wait(client, "/task")
            client.get.assert_called_once()

    def test_do_not_accept_submission_or_preview_as_completed(self):
        client = Mock()
        done = {"status": "committed", "result": {"added": 2}}
        client.get.side_effect = [{"status": "queued"}, {"status": "processing"}, done]
        with patch("operations.time.sleep"):
            self.assertEqual(wait(client, "/task"), done)
        self.assertEqual(client.get.call_count, 3)
        client.get.side_effect = [done]
        with self.assertRaises(Reject):
            wait(client, "/task", review=True)

    def test_window_checks_order_count_and_duplicate_ids(self):
        client = Mock()
        a = dict(id="a", current_version=dict(display_text="Q"))
        b = dict(id="b", current_version=dict(display_text="A"))
        for total, items in ((2, [b, a]), (3, [a, b]), (2, [a, {**b, "id": "a"}])):
            client.get.return_value = dict(total=total, items=items)
            with self.assertRaises(Reject):
                window(client, "test", ["Q", "A"])

    def test_transfer_rejects_lost_resume_offset_without_finishing(self):
        device = Mock()
        device.get.side_effect = [{"offset": 0, "chunk_bytes": 3}, {"offset": 3}, {"offset": 0}]
        with self.assertRaises(Reject) as failure:
            transfer(device, {}, "receipt", "project", b"abcdef")
        self.assertEqual(failure.exception.code, "transfer.resume")
        self.assertEqual(device.get.call_count, 3)

    def test_plugin_payload_offsets_content_and_multipart_length(self):
        file = b"row,1\n" * 470000
        blob, texts, source = reader_zip("example", file)
        with ZipFile(BytesIO(blob)) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["source_id"], source)
            self.assertEqual(z.read("assets/report.csv"), file)
            doc = z.read("conversation.md")
            rows = [json.loads(line) for line in z.read("reader/source.jsonl").splitlines()]
            self.assertEqual(len(rows), 2)
            for row, text in zip(rows, texts):
                message = doc[row["offset"]:row["offset"] + row["bytes"]]
                self.assertEqual(message, text.encode())
                self.assertEqual(digest(message), row["sha256"])
        headers, body = multipart("files", "reader.zip", blob, "application/zip", target_project_id="example")
        self.assertEqual(int(headers["Content-Length"]), len(b"".join(body)))
        self.assertIn(blob, body)
