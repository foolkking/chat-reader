from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import monitor
import preload
from operations import (
    Reject, comparable_position, digest, mail_recovery, multipart, reader_zip, transfer, verify_archive, verify_batch,
    verify_cleanup, verify_copies, verify_restored_links, wait, window,
)


class OperationContracts(unittest.TestCase):
    def test_skill_title_and_bundle_field_do_not_collide(self):
        headers, body = multipart("file", "demo.zip", b"ZIP", "application/zip", name="Fixture")
        wire = b"".join(body)
        self.assertIn(b'name="name"\r\n\r\nFixture\r\n', wire)
        self.assertIn(b'name="file"; filename="demo.zip"', wire)
        self.assertEqual(len(wire), int(headers["Content-Length"]))

    def test_mail_failure_stops_without_retry_and_replay_must_not_requeue(self):
        user, admin = Mock(), Mock()
        mid = "00000000-0000-4000-8000-000000000001"
        user.get.return_value = dict(id=mid, revision=1)

        def reply(state):
            return dict(mail_available=True, messages=[{}, dict(id=mid, mail_state=state, can_retry_mail=True)])

        admin.get.side_effect = [{}, reply("FAILED")]
        with self.assertRaises(Reject) as failure:
            mail_recovery(user, admin, transport_configured=True)
        self.assertEqual(failure.exception.code, "mail.unexpected_state")
        self.assertEqual(admin.get.call_count, 2)

        for final in ("UNAVAILABLE", "QUEUED"):
            admin.get.reset_mock()
            admin.get.side_effect = [{}, reply("UNAVAILABLE"), reply("QUEUED"), reply("UNAVAILABLE"), reply(final)]
            if final == "UNAVAILABLE":
                mail_recovery(user, admin, transport_configured=True)
            else:
                with self.assertRaises(Reject):
                    mail_recovery(user, admin, transport_configured=True)
            self.assertEqual(admin.get.call_args_list[2], admin.get.call_args_list[4])

    def test_reading_conflict_compares_every_field_including_instants(self):
        row = dict(revision=1, created_at="2026-01-01T03:00:00Z", updated_at="2026-01-01T04:00:00Z")
        local = dict(row, created_at="2026-01-01T11:00:00+08:00", updated_at="2026-01-01T12:00:00+08:00")
        self.assertEqual(comparable_position(row), comparable_position(local))
        for changed in (dict(revision=2), dict(created_at="2026-01-01T11:00:00.000001+08:00")):
            self.assertNotEqual(comparable_position(row), comparable_position(dict(local, **changed)))
        with self.assertRaises(Reject):
            comparable_position(dict(row, updated_at="2026-01-01T04:00:00"))

    def test_restore_links_must_not_alias_previous_copies_or_replace_original(self):
        user = Mock()
        user.get.return_value = [dict(id=i, title="Synthetic single") for i in range(4)]
        links = [(i, i + 4, i + 8) for i in range(4)]
        with patch("operations.read_links", side_effect=links):
            verify_restored_links(user, links[0], 4)
        for replaced in ((0, 4, 99), (2, 6, 8), (3, 6, 11)):
            changed = list(links)
            changed[replaced[0]] = replaced
            with patch("operations.read_links", side_effect=changed), self.assertRaises(Reject):
                verify_restored_links(user, links[0], 4)
        with self.assertRaises(Reject):
            verify_restored_links(user, links[0], 5)

    def test_archive_checks_real_members_not_only_manifest_claims(self):
        sha = digest(b"fixture")
        expected = {"owned": ((), (sha, sha))}

        def pack(*, cid="owned", value="", attachment=b"fixture", extra=False, wrong_hash=False):
            data = json.dumps(dict(id=cid, title=value)).encode()
            entry = dict(path="data/conversations.jsonl", byte_size=len(data), record_count=1,
                         sha256="0" * 64 if wrong_hash else digest(data))
            manifest = dict(format="chat-reader-personal-archive", version=1, canonical_entries=[entry],
                            assets=dict(complete=True, included_objects=1))
            buf = BytesIO()
            with ZipFile(buf, "w") as z:
                z.writestr("manifest.json", json.dumps(manifest))
                z.writestr(entry["path"], data)
                z.writestr(f"assets/objects/{sha[:2]}/{sha}", attachment)
                if extra:
                    z.writestr("data/source_artifacts.jsonl", b"")
            return buf.getvalue()

        verify_archive(pack(), "personal", expected, {b"private"})
        for blob in (pack(cid="other"), pack(value="private"), pack(value="$argon2id$"),
                     pack(attachment=b"altered"), pack(extra=True), pack(wrong_hash=True)):
            with self.assertRaises(Reject):
                verify_archive(blob, "personal", expected, {b"private"})

    def test_cleanup_stops_on_failure_and_requires_source_retirement_and_owned_result(self):
        def task(state, ids):
            return dict(status="committed", result=dict(conversation_ids=ids,
                        source_cleanup=dict(state=state, retryable=state != "completed")))

        client = Mock()
        for state in ("failed", "blocked"):
            client.get.reset_mock()
            client.get.return_value = task(state, ["kept"])
            with self.assertRaises(Reject):
                verify_cleanup(client, "/api/imports/example", ["kept"])
            client.get.assert_called_once()
        for ids, sources in (([], []), (["kept"], ["input"])):
            client.get.side_effect = [task("completed", ids), sources]
            with self.assertRaises(Reject):
                verify_cleanup(client, "/api/imports/example", ["kept"])
        done = task("completed", ["kept"])
        client.get.side_effect = [task("pending", ["kept"]), done, []]
        with patch("operations.time.sleep"):
            result = verify_cleanup(client, "/api/imports/example", ["kept"])
        self.assertEqual(result, done["result"]["source_cleanup"])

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

    def test_thin_parent_fences_service_exit_before_and_after_exec(self):
        with (patch("preload.os.WNOHANG", 1, create=True), patch("preload.os.waitpid") as check_pid,
              patch("preload.os.wait", create=True, return_value=(41, 0)) as wait_child,
              patch("preload.os.kill") as kill, patch("preload.signal.signal")):
            self.assertEqual(preload.watch_services({1, 42}), 3)
            check_pid.assert_not_called()
            check_pid.side_effect = ChildProcessError
            with self.assertRaises(ChildProcessError):
                preload.watch_services({41, 42})
            kill.assert_not_called()
            check_pid.side_effect = lambda pid, _: (pid if pid == 41 else 0, 0)
            self.assertEqual(preload.watch_services({41, 42}), 3)
            kill.assert_called_once_with(42, preload.signal.SIGTERM)
            wait_child.assert_not_called()
            kill.reset_mock()
            check_pid.side_effect = None
            check_pid.return_value = (0, 0)
            self.assertEqual(preload.watch_services({41, 42}), 3)
            kill.assert_called_once_with(42, preload.signal.SIGTERM)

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
