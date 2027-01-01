"""Group-external client. No URLs, database hosts or credentials accepted from the caller."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import time
from urllib.parse import urlencode
from uuid import uuid4
from fixture import EACH, LENGTH, N, SHA, asset_name, replay
from formats import canonical, directory, markdown, reopen
from truth import COUNTS, HEADER, ROWS, PROFILE, Spec, Truth, Reject, check, fields, one, uid, loads, phrase
from wire import Count, blocks, consume, gzip_data


# A participant uses both a browser and an independent extension client.
# Correlate their requests on the caller's thread, never by URL or cookie.
request_observer = ContextVar("request_observer", default=None)


def participant_fields():
    observer = request_observer.get()
    return {} if observer is None else {"participant": observer.index, "role": observer.role}


_extra = os.environ.get('READER_EXTRA')
if _extra and _extra != 'users':
    from scale_input import EXPECTED, source
    N, EACH, LENGTH, SHA, replay = source(_extra)


PG_ACTIVITY = """
SELECT json_build_object(
    'clients', count(*),
    'idle', count(*) FILTER (WHERE state = 'idle'),
    'in_transaction', count(*) FILTER (WHERE xact_start IS NOT NULL),
    'idle_in_transaction', count(*) FILTER (WHERE state LIKE 'idle in transaction%'),
    'waiting_lock', count(*) FILTER (WHERE wait_event_type = 'Lock'),
    'wal_position', pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')::bigint,
    'heartbeat_age_ms', (SELECT floor(extract(epoch FROM clock_timestamp() - max(heartbeat_at))
                                      * 1000)::bigint FROM worker_runtime_states)
)
FROM pg_stat_activity
WHERE datname = current_database() AND backend_type = 'client backend' AND pid <> pg_backend_pid()
"""
PG_COUNTERS = {"clients", "idle", "in_transaction", "idle_in_transaction", "waiting_lock",
               "wal_position", "heartbeat_age_ms"}


def database_client(work):
    socket_dir = work / "wire" / "db"
    check((socket_dir / ".s.PGSQL.5432").is_socket(), "isolated_db_socket")
    return (
        ["psql", "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1", "-h", str(socket_dir),
         "-p", "5432", "-U", "postgres", "-d", "chat_reader"],
        {"PATH": os.environ["PATH"], "PGCONNECT_TIMEOUT": "5",
         "PGCLIENTENCODING": "UTF8", "LC_ALL": "C.UTF-8"},
    )


class Local(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("matrix.invalid", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def tag(s):
    return s if isinstance(s, str) and re.fullmatch("[A-Za-z0-9_-]{1,72}", s) else None


class MemoryRetries:
    """Detect a retry loop in the isolated benchmark, never in user queues."""
    def __init__(self):
        self.peak = (0, 0)
        self.deadlines = set()

    def observe(self, phase, reason, deadline, processed, progress):
        if phase != "waiting_resources":
            values = (processed, progress)
            best = tuple(max(old, v) if type(v) is int else old for old, v in zip(self.peak, values))
            if best != self.peak:
                self.peak = best
                self.deadlines.clear()
        elif reason != "UPLOAD_MEMORY_PRESSURE":
            self.deadlines.clear()
        elif isinstance(deadline, str) and deadline:
            # Many polls can see the same wait. A restart that only repeats
            # the previous work (or rolls back to zero) is not new progress.
            self.deadlines.add(deadline)
        return len(self.deadlines)


def error_code(data):
    if isinstance(data, dict):
        for item in ("code", "error_code", "failure_code"):
            if tag(data.get(item)):
                return data[item]
        # The login endpoint deliberately uses a generic string for both
        # workspace pressure and slot timeouts. Never log arbitrary detail.
        if data.get("detail") == "Password verification temporarily unavailable.":
            return "PASSWORD_BUSY"
        for item in ("detail", "failure", "error", "task", "result"):
            found = error_code(data.get(item))
            if found:
                return found
    return None


def delta(a, b):
    if a and b:
        return (
            datetime.fromisoformat(b.replace("Z", "+00:00"))
            - datetime.fromisoformat(a.replace("Z", "+00:00"))
        ).total_seconds()


def multipart(receipt, hashes, guard):
    boundary = "7acb6691ad5645e595983e7b2b674c80"
    first = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="large.zip"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode()
    last = f"\r\n--{boundary}--\r\n".encode()

    def chunks():
        yield first
        for data in replay(receipt, hashes):
            guard()
            yield data
        yield last

    return {
        "Content-Type": "multipart/form-data; boundary=" + boundary,
        "Content-Length": str(len(first) + LENGTH + len(last)),
    }, chunks()


class Probe:
    def __init__(self, run, password):
        self.run = run
        self.password = password
        self.session = None
        self.path = run.work / "wire" / "gateway.sock"
        self.next_db_sample = None

    def sample_database(self):
        """Read aggregate activity only, outside the service group, including on long waits."""
        cmd, env = database_client(self.run.work)
        start = time.monotonic()
        query = PG_ACTIVITY
        expected = PG_COUNTERS
        if getattr(self.run, "measure_sql", False) is True:
            # Do not retrieve SQL text. Expose eviction so a partial count can
            # never be mistaken for a complete total. Include the probes.
            query = query.replace("SELECT json_build_object(", """SELECT json_build_object(
                'statement_calls', (SELECT coalesce(sum(calls), 0)::bigint
                    FROM pg_stat_statements(false)
                    WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())),
                'statement_evictions', (SELECT dealloc FROM pg_stat_statements_info),""")
            expected = expected | {"statement_calls", "statement_evictions"}
        raw = subprocess.check_output(
            [*cmd, "-c", "BEGIN READ ONLY", "-c", "SET LOCAL statement_timeout='2s'",
             "-c", query, "-c", "COMMIT"],
            env=env, stderr=subprocess.DEVNULL, timeout=8,
        )
        row = loads(raw)
        check(isinstance(row, dict) and row.keys() == expected and all(
            (key == "heartbeat_age_ms" and value is None) or (type(value) is int and value >= 0)
            for key, value in row.items()
        ), "pg.counters")
        self.run.log("pg_activity", **row, sample_s=round(time.monotonic() - start, 4))
        self.next_db_sample = time.monotonic() + 30
        return row

    @contextmanager
    def request(self, route, method="GET", status=200, data=None, stream=None, headers=None, timeout=7200):
        self.run.guard()
        check(route.startswith(("/api/", "/login")) and ".." not in route and "://" not in route, "route")
        observer = request_observer.get()
        if observer is not None:
            observer.check_stop()
            timeout = min(timeout, 60)
        client = Local(self.path, timeout)
        h = {
            "Origin": "http://matrix.invalid",
            "Accept-Encoding": "identity",
            "Connection": "close",
            **(headers or {}),
        }
        if self.session:
            h["Cookie"] = self.session
        if data is not None:
            stream = [json.dumps(data).encode()]
            h.update({"Content-Length": str(len(stream[0])), "Content-Type": "application/json"})
        if method == "POST" and stream is None:
            h["Content-Length"] = "0"
        sent = 0
        start = time.monotonic()
        dispatched = False
        try:
            client.putrequest(method, route, skip_accept_encoding=True)
            for k, v in h.items():
                client.putheader(k, v)
            client.endheaders()
            if stream is not None:
                try:
                    for buf in stream:
                        client.send(buf)
                        sent += len(buf)
                except BrokenPipeError:
                    # A proxy may have already returned a precise HTTP 413.
                    pass
            if observer is not None and sent == int(h.get("Content-Length", "0")):
                observer.sent()
                dispatched = True
            with client.getresponse() as resp:
                self.run.log(
                    "http", status=resp.status, headers_s=round(time.monotonic() - start, 4), sent=sent,
                    **participant_fields(),
                )
                if resp.status != status:
                    raw = resp.read(65536)
                    try:
                        code = error_code(json.loads(raw))
                    except (ValueError, UnicodeError):
                        code = None
                    raise Reject("http_" + str(resp.status) + "_" + (code or "unclassified"))
                check(sent == int(h.get("Content-Length", "0")), "http.truncated_request")
                for key, value in resp.getheaders():
                    if key.lower() == "set-cookie" and value.startswith("chat_reader_session="):
                        self.session = value.partition(";")[0]
                yield resp
                check(resp.length in (None, 0), "http.truncated_body")
        finally:
            if self.run.phase == "upload":
                self.run.log("bytes_sent", multipart_bytes=sent, expected=int(h["Content-Length"]))
            client.close()
            if dispatched:
                observer.closed(time.monotonic() - start)

    def get(self, route, method="GET", **kw):
        with self.request(route, method, **kw) as resp:
            return loads(resp.read())

    def consume(self, route, validate=consume, expected=None):
        with self.request(route) as r:
            counter = Count()
            result = validate(counter.wrap(blocks(r)))
            wire = counter.finish(expected)
            check(wire["byte_size"] > 0, "empty.response")
            self.run.log("readback", **wire, counts=result)
            return wire

    def startup(self):
        until = time.monotonic() + 180
        while time.monotonic() < until:
            self.run.guard()
            if self.path.exists():
                try:
                    health = self.get("/api/health", timeout=5)
                    check(health.get("status") == "ok", "health")
                    start = time.monotonic()
                    with self.request("/login", timeout=15) as response:
                        size = sum(len(chunk) for chunk in blocks(response))
                        check(size > 0, "web.empty")
                    self.run.log("login_html", elapsed_s=round(time.monotonic() - start, 4), byte_size=size)
                    self.run.ready()
                    return
                except Reject as e:
                    if not e.code.startswith(("http_502_", "http_503_", "http_504_")):
                        raise
                except (OSError, http.client.HTTPException):
                    pass
            time.sleep(0.5)
        raise TimeoutError("startup")

    def poll(self, sid, mode):
        until = time.monotonic() + 7200
        deadlines = set()
        retries = MemoryRetries()
        last_phase = None
        last = None
        wait = 0.0
        while True:
            self.run.guard()
            if self.next_db_sample is not None and time.monotonic() >= self.next_db_sample:
                self.sample_database()
            if mode == "analysis":
                row = self.get("/api/adaptive-import/sessions/" + sid)
                jid = row.get("analysis_task_id")
            elif mode == "commit":
                row = self.get(f"/api/imports/{sid}/status")
                jid = sid
            else:
                row = self.get("/api/tasks/" + sid)
                jid = None
            task = self.get("/api/tasks/" + str(uid(jid))) if jid else row
            identity = {}
            if _extra == 'combined' and mode == 'commit':
                same = row.get('import_id') == sid and self._same_import(task, sid)
                check(same, 'quota.poll_identity')
                if row.get('status') in ('failed', 'committed'):
                    check(task.get('status') == row['status'], 'quota.terminal_status')
                identity = dict(same_task=same)
            now = time.monotonic()
            if last_phase == "waiting_resources":
                wait += now - last
            phase = tag(row.get("phase") or task.get("phase"))
            state = tag(row.get("state") if mode == "analysis" else row.get("status"))
            check(state is not None, "job.unknown_state")
            need = row.get("resource_wait") or task.get("resource_wait") or {}
            if phase == "waiting_resources" and need.get("next_retry_at"):
                deadlines.add(need["next_retry_at"])
            processed = row.get("processed_messages", task.get("processed_items"))
            progress = row.get("progress", task.get("progress"))
            units = row.get("progress_units") if mode == "commit" else None
            if units is not None:
                check(isinstance(units, dict) and units.get("stage") == phase
                      and type(units.get("done")) is int and units["done"] >= 0
                      and (phase == "search" and "total" not in units or
                           type(units.get("total")) is int and units["done"] <= units["total"] and units["total"] > 0),
                      "job.invalid_units")
            stalled = retries.observe(phase, need.get("reason"), need.get("next_retry_at"), processed, progress)
            self.run.log(
                "poll",
                state=state,
                phase_name=phase,
                wait_reason=tag(need.get("reason")),
                progress=progress,
                processed=processed,
                unit_done=units["done"] if units else None,
                unit_total=units.get("total") if units else None,
                memory_retries_without_progress=stalled,
                queued_s=delta(task.get("queued_at"), task.get("started_at")),
                execution_s=delta(task.get("started_at"), task.get("completed_at")),
                wait_observed_s=round(wait, 3),
                retry_deadlines=len(deadlines),
                attempt=task.get("attempt_count"),
                remaining_s=need.get("remaining_seconds"),
                reported_wait_s=need.get("waited_seconds"),
                **identity,
            )
            last_phase, last = phase, now
            if state == ("READY" if mode == "analysis" else "committed"):
                return row
            if (
                state.lower()
                in (
                    "failed",
                    "cancelled",
                    "canceled",
                    "expired",
                    "aborted",
                    "paused",
                    "needs_grouping",
                    "resolving",
                )
                or phase == "resource_paused"
            ):
                raise Reject(error_code(row) or error_code(task) or state)
            if mode in ("analysis", "commit") and stalled >= 3:
                self.run.log("memory_retry_loop", deadlines=stalled,
                             max_processed=retries.peak[0], max_progress=retries.peak[1])
                raise Reject("memory_retry_loop")
            if now >= until:
                raise TimeoutError(mode)
            time.sleep(3)

    def analyze_archive(self):
        stage = self.run.stage
        with stage("login"):
            check(self.get("/api/auth/session")["authenticated"] is False, "initial session")
            principal = self.get(
                "/api/auth/login", "POST", data={"email": "matrix@matrix.invalid", "password": self.password}
            )
            check(principal["authenticated"] and self.session, "login")
            fields(
                self.get("/api/auth/session"),
                dict(user_id=principal["user_id"], authenticated=True),
                "session",
            )
        with stage("upload"):
            result, hashes = {}, []
            headers, body = multipart(result, hashes, self.run.guard)
            sessions = "/api/adaptive-import/sessions"
            data = self.get(sessions, "POST", status=201, headers=headers, stream=body)
            check(result.get("sha256") == SHA, "upload.hash")
            self.run.log("fixture", **result)
            if _extra and _extra != 'users':
                spec = Spec('synthetic', tuple(hashes), EACH, LENGTH, SHA)
                check(result == EXPECTED[_extra] and spec.ledger == EXPECTED[_extra]['asset_ledger']
                      and spec.n == N, 'extra.receipt')
            else:
                spec = Spec("large", tuple(hashes), EACH, LENGTH, SHA)
            sid = str(uid(data["import_id"]))
            source = one(data["sources"], "source")
            fields(source, dict(byte_size=LENGTH), "source")
            aid = str(uid(source["artifact_id"]))
        with stage("analysis"):
            ready = self.poll(sid, "analysis")
            fields(
                ready,
                dict(group_count=1, conversation_count=1, message_count=N * 2, total_bytes=LENGTH),
                "scope",
            )
        return sessions, sid, aid, ready, spec

    def _business_counts(self):
        cmd, env = database_client(self.run.work)
        raw = subprocess.check_output(
            [*cmd, '-c', 'BEGIN READ ONLY', '-c', "SET LOCAL statement_timeout='10s'",
             '-c', 'SELECT row_to_json(q) FROM (' + COUNTS + ') q', '-c', 'COMMIT'],
            env=env, stderr=subprocess.DEVNULL, timeout=15,
        )
        row = loads(raw)
        check(len(row) == 9 and all(type(v) is int and v == 0 for v in row.values()), 'rollback.counts')
        return row

    @staticmethod
    def _same_import(task, sid):
        return task.get('job_id') == sid and task.get('job_type') == 'import'

    def _retry_quota(self, sid):
        old = self.get('/api/admin/features')
        fields(old, dict(storage_quota_enabled=True, maximum_storage_bytes=8 << 30), 'quota.before')
        payload = EXPECTED['combined']['asset_payload_bytes']
        check(payload > old['maximum_storage_bytes'] and payload < (12 << 30), 'quota.input')
        try:
            self.poll(sid, 'commit')
        except Reject as failed:
            if failed.code != 'ACCOUNT_STORAGE_EXCEEDED':
                raise
        else:
            raise Reject('quota.expected_rejection')
        task = self.get('/api/tasks/' + sid)
        failed_same = self._same_import(task, sid)
        check(failed_same, 'quota.failed_identity')
        check(task['status'] == 'failed' and task['failure']['code'] == 'ACCOUNT_STORAGE_EXCEEDED', 'quota.task')
        self.run.log('quota_rejection', reason=task['failure']['code'], limit=old['maximum_storage_bytes'],
                     payload=payload, after=self._business_counts(), same_task=failed_same)
        policy = {'storage_quota_enabled': True, 'maximum_storage_bytes': 12 << 30}
        updated = self.get('/api/admin/features', 'PUT', data={**policy, 'base_revision': old['revision']})
        fields(updated, policy, 'quota.new')
        fields(self.get('/api/admin/features'), policy, 'quota.confirmed')
        retry = self.get('/api/tasks/' + sid + '/retry', 'POST')
        check(retry.get('status') == 'queued', 'quota.retry')
        retry_same = self._same_import(retry, sid)
        check(retry_same, 'quota.retry_identity')
        self.run.log('quota_retry', limit=updated['maximum_storage_bytes'], same_task=retry_same, status=retry['status'])


    def execute(self):
        stage = self.run.stage
        sessions, sid, aid, ready, spec = self.analyze_archive()
        with stage("preview"):
            group = str(uid(one(ready["groups"], "group")["id"]))
            q = urlencode({"expected_updated_at": ready["updated_at"]})
            row = self.get(f"{sessions}/{sid}/groups/{group}/source-preview?{q}")
            fields(row, dict(import_id=sid, group_id=group, conversation_count=1), "preview")
            archive = one(row["sources"], "preview.source")["archive"]
            fields(archive, dict(artifact_id=aid, sha256=SHA, path="conversation.md"), "preview.meta")
            fields(row["preview"], dict(message_count=2 * N), "preview.data")
            check(len(row["preview"]["messages"]) == 12, "preview.sample")
            title = row["preview"]["title"]
        with stage("confirm"):
            if _extra == 'combined':
                self.run.log('quota_baseline', before=self._business_counts())
            accepted = self.get(f"/api/imports/{sid}/commit", "POST", status=202, data={"project_id": None})
            fields(accepted, dict(import_id=sid), "confirm")
        with stage("commit"):
            if _extra == 'combined':
                self._retry_quota(sid)
            done = self.poll(sid, "commit")
            fields(done, dict(conversation_count=1, message_count=N * 2), "commit")
            cid = str(uid(one(done["conversation_ids"], "committed.conversation")))
        path = "/api/conversations/" + cid
        with stage("canonical"):
            summary = self.get(path)
            truth = Truth(spec, aid, cid, title, revision=summary["offline_revision"])
            fields(summary, truth.summary(), "conversation")
            self.database(truth)
        with stage("reader_first"):
            self.turn(truth, path, 0, False)
        with stage("reader_locate"):
            for i in (N // 2, N - 1):
                self.turn(truth, path, i, True)
        with stage("search"):
            for i in (0, N // 2, N - 1):
                query = urlencode(
                    dict(q=phrase(2 * i), conversation_id=cid, document_type="message", reader_find="true")
                )
                hits = self.get("/api/search?" + query)
                fields(
                    one(hits["items"], "search.hit"),
                    dict(message_id=truth.mid[2 * i], conversation_id=cid),
                    "search",
                )
        with stage("position"):
            pos = dict(message_id=truth.mid[N], block_index=0, scroll_offset=17, anchor_data={})
            saved = self.get(path + "/reading-position", "PUT", data=pos)
            position = dict(**pos, conversation_id=cid, revision=saved["revision"])
            fields(self.get(path + "/reading-position")["position"], position, "position")
        with stage("attachments"):
            self.consume(path + "/attachments", lambda it: directory(truth, it))
        with stage("attachment_content_sample"):
            for i in (0, N // 2, N - 1):
                self.consume("/api/attachments/" + truth.aid[i] + "/content", expected=truth.object(i))
        with stage("markdown"):
            self.consume(path + "/exports/markdown", lambda it: markdown(truth, it))
        with stage("canjson"):
            self.consume(
                path + "/exports/canjson?compression=gzip", lambda it: canonical(truth, gzip_data(it))
            )
        self.offline(truth, position, None)
        self.offline(truth, position, truth.rev)
        return truth

    def verify_catalog_recovery(self):
        """Separate fresh stack. Observe publication on disk without pausing the worker."""
        sessions, sid, aid, _, _ = self.analyze_archive()
        route = f"{sessions}/{sid}"
        archive = f"{route}/archives/{aid}"
        root = self.run.work / "data" / "imports" / sid
        catalog_pattern = f"archive-{aid}-*.json"

        def catalog():
            return one(list(root.glob(catalog_pattern)), "catalog.generation")

        def read_pages(version, selected_use):
            expected = {"conversation.md", "manifest.json", *(asset_name(i) for i in range(N))}
            selected = None
            pages = 0
            for offset in range(0, N + 2, 135):
                page = self.get(f"{archive}?offset={offset}&limit=135")
                fields(page, dict(classification_version=version, offset=offset, limit=135,
                                  member_count=N + 2, has_more=offset + 135 < N + 2), "catalog.page")
                check(len(page["members"]) == min(135, N + 2 - offset), "catalog.window")
                for member in page["members"]:
                    name = member["path"]
                    check(name in expected, "catalog.duplicate_or_foreign")
                    expected.remove(name)
                    if name == asset_name(0):
                        check(member["use"] == selected_use, "catalog.selection")
                        selected = str(uid(member["member_id"]))
                pages += 1
            check(not expected and selected and pages == 112, "catalog.incomplete")
            self.run.log("catalog_pages", pages=pages, members=N + 2, version=version)
            return selected

        with self.run.stage("catalog_before"):
            original = catalog()
            digest = hashlib.sha256(original.read_bytes()).hexdigest()
            selected = read_pages(1, "attachment")
            change = dict(expected_version=1, changes=[dict(member_id=selected, use="excluded")])
        with self.run.stage("catalog_stop"):
            job = self.get(archive, "PUT", data=change, status=202)
            task = "/api/tasks/" + str(uid(job["operation_task_id"]))
            # Stop only after the new index exists, before the database points at it.
            deadline = time.monotonic() + 300
            while len(list(root.glob(catalog_pattern))) < 2:
                self.run.guard()
                check(time.monotonic() < deadline, "catalog.publication_timeout")
                time.sleep(0.05)
            self.get(task + "/cancel", "POST", data={"source_disposition": "retain"})
            deadline = time.monotonic() + 60
            while True:
                stopped = self.get(task)
                if stopped["status"] == "cancelled":
                    break
                check(stopped["status"] in ("processing", "cancelling")
                      and time.monotonic() < deadline, "catalog.stop_failed")
                time.sleep(0.25)
            paused = self.get(route)
            fields(paused, dict(state="PAUSED", can_import=False), "catalog.paused")
            check("resume" in paused["allowed_actions"] and catalog() == original, "catalog.rollback")
        with self.run.stage("catalog_resume"):
            self.get(route + "/resume", "POST", data={"expected_updated_at": paused["updated_at"]}, status=202)
            self.poll(sid, "analysis")
            check(catalog() == original and hashlib.sha256(original.read_bytes()).hexdigest() == digest,
                  "catalog.previous_changed")
            check(read_pages(1, "attachment") == selected, "catalog.resume_member")
        with self.run.stage("catalog_publish"):
            self.get(archive, "PUT", data=change, status=202)
            self.poll(sid, "analysis")
            check(read_pages(2, "excluded") == selected, "catalog.changed_member")
            check(not original.exists() and catalog().is_file(), "catalog.old_index")
            for pattern, count in (("canonical-draft-v2-*.json", 1), ("conversations-*.jsonl", 1),
                                   ("conversations-*.idx", 1), ("enriched-*.jsonl", 2),
                                   ("enriched-*.idx", 2), ("*.md", 1), ("*.zip", 1)):
                check(len(list(root.glob(pattern))) == count, "catalog.duplicate_generation")
            self.get(archive, "PUT", data=change, status=409)
            check(self.get("/api/conversations") == [], "catalog.premature_commit")

    def database(self, t):
        # One read-only consistent snapshot. The installed psql client runs OUTSIDE the measured cgroup.
        cmd, env = database_client(self.run.work)
        sql = [
            "BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            "SET LOCAL statement_timeout='600s'",
            *("SELECT row_to_json(q) FROM (" + q + ") q" for q in (COUNTS, HEADER, ROWS)),
            "COMMIT",
        ]
        command = [
            *cmd,
            "-v",
            "FETCH_COUNT=128",
            *(word for stmt in sql for word in ("-c", stmt)),
        ]
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                records = (loads(line) for line in proc.stdout)
                counts = next(records, None)
                header = next(records, None)
                fields(
                    header,
                    dict(
                        **t.summary(),
                        source_profile=PROFILE,
                        status="active",
                        default_project=True,
                        project_archived=False,
                    ),
                    "pg.scope",
                )
                digest = t.bind(records, counts, emit=lambda **info: self.run.log("pg_check", **info))
                check(proc.wait(timeout=15) == 0, "psql")
                self.run.log("truth", business_sha256=digest, counts=counts)
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def turn(self, t, path, i, locate):
        query = "?anchor_message_id=" + t.mid[i * 2 + 1] if locate else ""
        row = self.get(path + "/reader-turn" + query)
        fields(row, dict(start_offset=2 * i, end_offset=2 * i + 2, total_messages=N * 2), "turn")
        check(len(row["items"]) == 2, "turn.count")
        for k, m in enumerate(row["items"], 2 * i):
            t.message(m, k)

    def offline(self, t, position, known):
        label = "offline_initial" if known is None else "offline_unchanged"
        with self.run.stage(label + "_generate"):
            catalog = self.get("/api/offline/catalog")
            item = one(catalog["conversations"], "catalog")
            fields(item, dict(id=t.cid, revision=t.rev), "catalog")
            data = dict(
                scope="conversation",
                conversation_id=t.cid,
                include_assets="all",
                known_revisions={t.cid: known} if known else {},
            )
            ticket = self.get(
                "/api/offline/packages",
                "POST",
                status=202,
                data=data,
                headers={"Idempotency-Key": str(uuid4())},
            )
            jid = str(uid(ticket["job_id"]))
            route = "/api/offline/packages/" + str(uid(ticket["package_id"]))
            self.poll(jid, "task")
            meta = self.get(route)
            fields(
                meta,
                dict(
                    scope="conversation",
                    scope_id=t.cid,
                    job_id=jid,
                    catalog_revision=catalog["revision"],
                    conversation_count=int(known is None),
                ),
                "package",
            )
            expected = {k: meta[k] for k in ("byte_size", "sha256")}
        # Hold the original descriptor, stream the response, re-read it against the wire digest, then verify ZIP members.
        folder = self.run.work / "data" / "offline"
        path = folder / f"offline-conversation-{jid}.crpkg"
        check(not path.is_symlink() and path.resolve().parent == folder.resolve(), "offline.path")
        with path.open("rb") as handle:
            with self.run.stage(label + "_download"):
                wire = self.consume(route + "/download", expected=expected)
            with self.run.stage(label + "_readback"):
                counts = reopen(
                    t,
                    handle,
                    wire,
                    "offline",
                    catalog=catalog["revision"],
                    known=known,
                    position=position,
                    guard=self.run.guard,
                    emit=lambda **info: self.run.log("object_check", **info),
                )
                self.run.log("verified_offline", counts=counts)
