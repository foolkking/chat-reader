from hashlib import sha256
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

from program_origins import NoRedirect, ProgramOrigins, StaticScript, exchange, verify_package


class ProgramOriginTests(TestCase):
    def test_only_a_local_next_script_is_used_without_following_redirects(self):
        page = StaticScript()
        page.feed('<script src="https://external.invalid/_next/static/a.js"></script>'
                  '<script src="//external.invalid/other.js"></script>'
                  '<script src="/_next/static/../else.js"></script>')
        self.assertIsNone(page.path)
        page.feed('<script src="/_next/static/chunks/app-123.js?build=123"></script>')
        self.assertEqual(page.path, "/_next/static/chunks/app-123.js?build=123")
        with self.assertRaises(RuntimeError):
            NoRedirect().redirect_request(None, None, 307, None, None, "https://external.invalid")
        agent = Mock()
        with self.assertRaises(AssertionError):
            exchange(agent, "https://external.invalid", "/api/auth/session")
        agent.open.assert_not_called()

    def test_verified_download_must_match_its_job_owner_bytes_and_messages(self):
        origin = "https://reader-alias.test:32481"
        cid, jid, pid = [str(uuid4()) for _ in range(3)]
        data = BytesIO()
        rows = [{"role": role, "current_version": {"display_text": text}}
                for role, text in [("user", "probe"), ("assistant", "Retained response")]]
        with ZipFile(data, "w") as archive:
            archive.writestr("package.json", json.dumps({"conversations": [{"id": cid, "messages": rows}]}))
        payload = data.getvalue()
        meta = {"conversation_count": 1, "scope_id": cid, "job_id": jid,
                "byte_size": len(payload), "sha256": sha256(payload).hexdigest()}

        def run(*, override=None, task=None, marker="probe"):
            def open_request(req, timeout):
                self.assertEqual(req.get_header("Origin"), origin)
                response = BytesIO()
                response.url, response.status = req.full_url, 200
                if req.selector == "/api/offline/packages":
                    self.assertEqual(json.loads(req.data)["conversation_id"], cid)
                    self.assertTrue(req.has_header("Idempotency-key"))
                    response.status = 202
                    response.write(json.dumps({"job_id": jid, "package_id": pid}).encode())
                elif req.selector == "/api/tasks/" + jid:
                    response.write(json.dumps(task or {"status": "committed", "attempt_count": 1}).encode())
                elif req.selector == "/api/offline/packages/" + pid:
                    response.write(json.dumps({**meta, **(override or {})}).encode())
                else:
                    self.assertEqual(req.selector, "/api/offline/packages/" + pid + "/download")
                    response.write(payload)
                response.seek(0)
                return response

            verify_package(Mock(open=open_request), origin, cid, lambda body: ProgramOrigins.check_messages(body, marker))

        run()
        for field, value in (("scope_id", pid), ("job_id", cid), ("byte_size", 1), ("sha256", "0" * 64)):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                run(override={field: value})
        with self.assertRaises(AssertionError):
            run(task={"status": "committed", "attempt_count": 2})
        with self.assertRaises(AssertionError):
            run(marker="changed")
