"""Exercise the write-capable workflow step itself. No token, network, Git refs or releases."""
import hashlib
import io
import json
import tempfile
import textwrap
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path

WORKFLOW = (Path(__file__).resolve().parents[3] / ".github/workflows/reader-contract.yml").read_text("utf-8")
STEP = WORKFLOW.split("        shell: python3 {0}\n        run: |\n")[1]
scope = {"__name__": "tested_step"}
exec(compile(textwrap.dedent(STEP), "reader-contract.yml:promote", "exec"), scope)
promote = scope["promote"]
VERSION, SHA = "0.3.24", "a" * 40
TAG, LEAF = "reader-v" + VERSION, "chat-reader-" + VERSION + ".zip"
proof = lambda attempt: f"Reader-CI: 101/{attempt} {SHA}"
digest = lambda b: hashlib.sha256(b).hexdigest()


class Repository:
    def __init__(self):
        self.release, self.files, self.writes = None, {}, []
        self.tag_sha = SHA
        self.moved_at_promotion = self.duplicate = self.wrong_upload = False
        self.annotation = False
        self.tag_reads = 0

    def api(self, method, path, body=None):
        if method == "GET" and path == "/git/ref/tags/" + TAG:
            self.tag_reads += 1
            sha = "b" * 40 if self.moved_at_promotion and self.tag_reads > 1 else self.tag_sha
            return {"ref": "refs/tags/" + TAG, "object": {"type": "tag" if self.annotation else "commit", "sha": sha}}
        if method == "GET" and self.annotation and path == "/git/tags/" + self.tag_sha:
            return {"object": {"type": "commit", "sha": SHA}}
        if method == "GET" and path.startswith("/releases?"):
            # Draft is only on the second page. Tag-only public discovery would miss it.
            if path.endswith("&page=1"):
                return [{"tag_name": "unrelated"}] * 100
            assert path.endswith("&page=2")
            return ([deepcopy(self.release)] * (2 if self.duplicate else 1)) if self.release else []
        if method == "POST" and path == "/releases":
            assert not self.release and body["draft"] is True and body["prerelease"] is False
            assert body["make_latest"] == "false"
            self.release = {"id": 21, "author": {"login": "github-actions[bot]", "type": "Bot"}, **body}
        elif method == "POST" and path.startswith("/releases/21/assets?name="):
            name = path.split("=")[1]
            assert self.release["draft"] and name not in self.files
            self.files[name] = {"name": name, "state": "uploaded", "size": len(body),
                                "digest": "sha256:" + digest(body + (b"x" if self.wrong_upload else b""))}
        elif method == "GET" and path == "/releases/21/assets?per_page=3":
            return deepcopy(list(self.files.values())[:3])
        elif method == "GET" and path == "/releases/21":
            return deepcopy(self.release)
        elif method == "PATCH" and path == "/releases/21":
            assert self.release["draft"] and self.files.keys() == {LEAF, LEAF + ".sha256"}
            assert body["make_latest"] == "false"
            self.release.update(body)
        else:
            raise AssertionError((method, path))
        self.writes.append((method, path))
        return deepcopy(self.release)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="reader-promotion-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "qualified"
        self.root.mkdir()
        self.env = dict(GITHUB_REF_NAME=TAG, GITHUB_REF="refs/tags/" + TAG, GITHUB_SHA=SHA,
                        GITHUB_RUN_ID="101", GITHUB_RUN_ATTEMPT="2", RUNNER_TEMP=temp.name)
        self.repo = Repository()
        self.pack()

    def pack(self, version=VERSION, origin="https://reader.example.test", **extra):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("manifest.json", json.dumps(dict(version=version, **extra)))
            archive.writestr("config.js", f'globalThis.READER_ORIGIN="{origin}";\n')
        pin = digest(data.getvalue())
        (self.root / LEAF).write_bytes(data.getvalue())
        (self.root / (LEAF + ".sha256")).write_bytes(f"{pin}  {LEAF}\n".encode())
        self.env["NEUTRAL_SHA256"] = pin

    def publish(self):
        promote(self.env, self.repo.api)

    def test_exact_draft_then_publish_with_one_line_proof_and_read_only_idempotence(self):
        self.repo.annotation = True
        self.publish()
        self.assertEqual(self.repo.release["body"], proof(2))
        self.assertFalse(self.repo.release["draft"] or self.repo.release["prerelease"])
        self.assertEqual([p for _, p in self.repo.writes], ["/releases", "/releases/21/assets?name=" + LEAF,
                         "/releases/21/assets?name=" + LEAF + ".sha256", "/releases/21"])
        self.repo.writes.clear()
        self.publish()
        self.assertEqual(self.repo.writes, [])

    def test_branch_moved_tag_wrong_digest_and_artifact_confusion_fail_before_writing(self):
        for key, value in [("GITHUB_REF", "refs/heads/" + TAG), ("GITHUB_REF_NAME", TAG + "-rc1"),
                           ("GITHUB_SHA", "b" * 40), ("NEUTRAL_SHA256", "0" * 64)]:
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    promote({**self.env, key: value}, self.repo.api)
        for bad in [dict(version="0.3.25"), dict(origin="https://instance.test"), dict(update_url="bad.zip")]:
            self.pack(**bad)
            with self.assertRaises(ValueError):
                self.publish()
        self.pack()
        receipt = self.root / (LEAF + ".sha256")
        receipt.write_bytes(receipt.read_bytes() + b"another line\n")
        with self.assertRaises(ValueError):
            self.publish()
        self.pack()
        (self.root / "deployment.zip").touch()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.repo.writes, [])

    def test_only_our_verified_partial_draft_can_be_resumed_after_full_requalification(self):
        self.publish()
        self.repo.release.update(draft=True, body=proof(1))
        del self.repo.files[LEAF + ".sha256"]
        self.repo.writes.clear()
        self.publish()
        self.assertEqual(self.repo.release["body"], proof(2))
        self.assertEqual(self.repo.writes, [("POST", "/releases/21/assets?name=" + LEAF + ".sha256"),
                                           ("PATCH", "/releases/21")])

    def test_conflicting_release_draft_asset_and_duplicate_drafts_are_never_repaired(self):
        self.publish()
        original = deepcopy(self.repo.release)
        for patch in [dict(body=proof(1)), dict(draft=True, body=proof(3)), dict(body=proof(2) + "\n" + proof(2)),
                      dict(draft=True, body=proof(1).replace("101/", "102/")), dict(prerelease=True),
                      dict(draft=True, target_commitish="main"), dict(draft=True, author={"login": "someone", "type": "User"})]:
            self.repo.release = {**original, **patch}
            self.repo.writes.clear()
            with self.assertRaises(ValueError):
                self.publish()
            self.assertEqual(self.repo.writes, [])
        self.repo.release = {**original, "draft": True}
        self.repo.duplicate = True
        with self.assertRaises(ValueError):
            self.publish()
        self.repo.duplicate = False
        saved = deepcopy(self.repo.files)
        for name, patch in [(LEAF, {"state": "starter"}), (LEAF, {"digest": "sha256:" + "b" * 64}),
                            ("extra", {"name": "extra"})]:
            self.repo.files = deepcopy(saved)
            self.repo.files[name] = {**saved[LEAF], **patch}
            with self.assertRaises(ValueError):
                self.publish()
        self.assertEqual(self.repo.writes, [])

    def test_late_tag_move_or_wrong_uploaded_bytes_leaves_unpublished_draft(self):
        for fault in ["moved_at_promotion", "wrong_upload"]:
            self.repo = Repository()
            setattr(self.repo, fault, True)
            with self.assertRaises(ValueError):
                self.publish()
            self.assertTrue(self.repo.release["draft"])
            self.assertNotIn(("PATCH", "/releases/21"), self.repo.writes)

    def test_public_proof_is_last_in_original_job_and_release_has_no_other_source(self):
        test, publish = WORKFLOW.split("\n  release:\n")
        proof_step = "      - name: Verified neutral SHA-256 ${{ steps.neutral.outputs.sha256 }}"
        self.assertEqual(test.count(proof_step), 1)
        self.assertIn("tags: ['reader-v*']", test)
        self.assertIn("working-directory: tools/browser-extension", test)
        self.assertIn("validate_neutral_template(archive.read_bytes(), version)", test)
        before, last = test.split(proof_step)
        self.assertIn("success() && steps.release_tag.outcome == 'success'", last)
        self.assertNotIn("\n      - ", last)
        for gate in ["npm test", "verify-reader-navigation-tests.cjs", "reader-offscreen-cards-check.cjs",
                     "node scripts/reader-multitab-check.cjs --native", "node scripts/reader-instance-check.cjs",
                     "sha256sum", "node scripts/verify-reader-distribution.cjs"]:
            self.assertIn(gate, before)
        self.assertIn("needs: test", publish)
        self.assertIn("github.ref_type == 'tag'", publish)
        self.assertIn('test "$QUALIFIED_ATTEMPT" = "$GITHUB_RUN_ATTEMPT"', publish)
        name = 'name: reader-neutral-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}'
        self.assertIn(name, before)
        self.assertIn(name, publish)
        for disallowed in ["actions/checkout", "package-reader.cjs", "run-id:", "repository:", "github-token:"]:
            self.assertNotIn(disallowed, publish)


if __name__ == "__main__":
    unittest.main()
