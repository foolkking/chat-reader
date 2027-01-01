"""Business checks for both HTTPS names of the disposable program host."""
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request
from uuid import UUID, uuid4
from zipfile import ZipFile


class NoRedirect(HTTPRedirectHandler):
    handler_order = 100

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Unexpected redirect from a program fixture endpoint")


class StaticScript(HTMLParser):
    path = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and self.path is None:
            src = dict(attrs).get("src") or ""
            url = urlsplit(src)
            if src.startswith("/_next/static/") and url.path.endswith(".js") and ".." not in url.path:
                self.path = src


def exchange(browser, origin, path, data=None, *, expected=200, raw=False, key=None):
    assert origin in {
        f"https://{host}:{port}" for host in ("localhost", "reader-alias.test") for port in (32481, 32482)
    }
    assert path.startswith("/") and not path.startswith("//")
    headers = {"Origin": origin, "Content-Type": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    request = Request(origin + path, data=None if data is None else json.dumps(data).encode(), headers=headers)
    # Default certificate and hostname validation against the lab's installed CA.
    with browser.open(request, timeout=40) as response:
        assert response.status == expected and response.url == origin + path
        return response.read() if raw else json.load(response)


def verify_package(browser, origin, cid, check_messages):
    receipt = exchange(browser, origin, "/api/offline/packages", {
        "scope": "conversation", "conversation_id": cid, "include_assets": "all", "known_revisions": {},
    }, expected=202, key=str(uuid4()))
    task = "/api/tasks/" + str(UUID(receipt["job_id"]))
    package = "/api/offline/packages/" + str(UUID(receipt["package_id"]))
    deadline = time.monotonic() + 60
    while True:
        job = exchange(browser, origin, task)
        assert job["status"] in ("queued", "processing", "committed")
        assert job.get("attempt_count", 0) <= 1 and job.get("phase") not in ("resource_paused", "waiting_resources")
        if job["status"] == "committed":
            break
        assert time.monotonic() < deadline, "Offline task stalled after program switch"
        time.sleep(0.25)
    meta = exchange(browser, origin, package)
    assert meta["conversation_count"] == 1 and meta["scope_id"] == cid and meta["job_id"] == receipt["job_id"]
    data = exchange(browser, origin, package + "/download", raw=True)
    assert len(data) == meta["byte_size"] and sha256(data).hexdigest() == meta["sha256"]
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        conversation, = json.loads(archive.read("package.json"))["conversations"]
        assert conversation["id"] == cid
        check_messages(conversation["messages"])


class ProgramOrigins:
    def __init__(self, lab, browser, session_state):
        self.anonymous = browser()
        main, alias = browser(session_state), browser()
        for client in (self.anonymous, main, alias):
            client.add_handler(NoRedirect())
        self.clients = ((lab.ORIGIN, main), (f"https://reader-alias.test:{lab.PORT}", alias))
        alias_origin = self.clients[1][0]
        assert not exchange(alias, alias_origin, "/api/auth/session")["authenticated"]
        exchange(alias, alias_origin, "/api/auth/login", json.loads((lab.LAB / "browser-login.json").read_bytes()))
        self.owner = exchange(main, lab.ORIGIN, "/api/auth/session")["user_id"]
        assert self.owner
        self.records = []

    def verify(self, phase):
        scripts = set()
        for origin, client in self.clients:
            landing = exchange(self.anonymous, origin, "/login", raw=True)
            script = StaticScript()
            script.feed(landing.decode("utf-8"))
            assert script.path, "No local Next.js client script on the login page"
            content = exchange(self.anonymous, origin, script.path, raw=True)
            assert content and not content.lstrip().startswith(b"<")
            scripts.add((script.path, sha256(content).digest()))
            session = exchange(client, origin, "/api/auth/session")
            assert session["authenticated"] and session["user_id"] == self.owner
            exchange(client, origin, "/api/health")
            marker = "Program probe " + uuid4().hex
            created = exchange(client, origin, "/api/conversations", {
                "title": marker,
                "messages": [{"role": "user", "content_markdown": marker},
                             {"role": "assistant", "content_markdown": "Retained response"}],
            }, expected=201)
            cid = str(UUID(created["conversation"]["id"]))
            self.records.append((cid, marker))
            for record, text in self.records:
                turn = exchange(client, origin, "/api/conversations/" + record + "/reader-turn")
                self.check_messages(turn["items"], text)
            verify_package(client, origin, cid, lambda rows: self.check_messages(rows, marker))
        assert len(scripts) == 1, "Alias and primary served different client builds"
        print(f"PASS: both HTTPS origins retained login, static build, Reader and offline data after {phase}", flush=True)

    @staticmethod
    def check_messages(rows, marker):
        assert [(row["role"], row["current_version"]["display_text"]) for row in rows] == [
            ("user", marker), ("assistant", "Retained response"),
        ]
