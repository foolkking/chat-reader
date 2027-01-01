"""Small, deterministic, end-to-end journeys for the isolated capacity stack.

Only the synthetic gateway is reachable. Identifiers, bodies, credentials and
archive bytes stay in memory on the test client and never enter the report.
"""

import base64
from collections import Counter
from datetime import datetime
import gzip
import hashlib
from io import BytesIO
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4
from zipfile import ZipFile

from probe import Probe, delta, error_code, participant_fields, tag
from truth import Reject, check, fields, one, uid

CONVERSATIONS = "/api/conversations"
EXT = "/api/extension/v1"
CLIENT = "a" * 32
CAPACITY = 8 * 1024**3
MIGRATING = "migrating@matrix.invalid"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key():
    return {"Idempotency-Key": str(uuid4())}


def multipart(file_field, filename, data, content_type, **params):
    boundary = secrets.token_hex(16)
    body = []
    for field, value in params.items():
        body.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n'
                     f'\r\n{value}\r\n').encode())
    body.extend([(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                  f'Content-Type: {content_type}\r\n\r\n').encode(), data, f"\r\n--{boundary}--\r\n".encode()])
    return {"Content-Type": "multipart/form-data; boundary=" + boundary,
            "Content-Length": str(sum(map(len, body)))}, body


def raw(client, path, method="GET", **kw):
    with client.request(path, method, timeout=30, **kw) as response:
        return response.read()


def wait(client, path, *, headers=None, review=False, analysis=False):
    """Stop on the first terminal error, resource pause or stalled small job."""
    deadline = time.monotonic() + 60
    while True:
        row = client.get(path, headers=headers, timeout=10)
        state = tag(row.get("state" if analysis else "status"))
        if analysis and row.get("analysis_task_id"):
            task = client.get("/api/tasks/" + str(uid(row["analysis_task_id"])), timeout=10)
            check(task.get("phase") not in ("waiting_resources", "resource_paused")
                  and task["status"] not in ("failed", "cancelled", "paused"), "analysis.failed")
            row = {**task, **row}
        phase = tag(row.get("phase"))
        waiting = row.get("wait") or row.get("resource_wait")
        reason = tag(waiting.get("reason")) if isinstance(waiting, dict) else None
        code = error_code(row) or reason or tag(row.get("error_message"))
        client.run.log("operation_poll", state=state, phase_name=phase, **participant_fields(),
                       failure_code=code if code in {
                           "UPLOAD_MEMORY_PRESSURE", "IMPORT_WORKSPACE_EXCEEDED", "UPLOAD_QUEUE_FULL",
                           "UPLOAD_QUEUE_TIMEOUT", "IMPORT_FAILED", "ACCOUNT_STORAGE_EXCEEDED",
                       } else None,
                       queued_s=delta(row.get("queued_at"), row.get("started_at")),
                       execution_s=delta(row.get("started_at"), row.get("completed_at")))
        check(phase not in ("waiting_resources", "resource_paused") and
              (row.get("attempt_count") or 0) <= 1, "operation.resource_retry")
        check(not row.get("failure") and state and state.lower() not in (
            "failed", "cancelled", "canceled", "expired", "aborted", "paused", "needs_grouping", "resolving"
        ), "operation.failed")
        if analysis and state == "READY":
            return row
        if review and row.get("review"):
            return row["review"]
        if state == "committed":
            check(not review, "operation.missing_review")
            return row
        check(time.monotonic() < deadline, "operation.stalled")
        time.sleep(0.25)


def job(client, queued):
    jid = str(uid(queued["job_id"]))
    return wait(client, "/api/tasks/" + jid)["result"]


def create(client, title, bodies, status=201):
    data = dict(title=title, messages=[
        dict(role=("user", "assistant")[i % 2], content_markdown=text) for i, text in enumerate(bodies)
    ])
    result = client.get(CONVERSATIONS, "POST", status=status, data=data)
    if status == 201:
        return str(uid(result["conversation"]["id"]))
    return result


def window(client, cid, expected=None):
    row = client.get(f"{CONVERSATIONS}/{cid}/message-window?limit=50&include_blocks=true")
    messages = row["items"]
    check(len({m["id"] for m in messages}) == len(messages) == row["total"], "window.incomplete")
    if expected is not None:
        check([m["current_version"]["display_text"] for m in messages] == expected, "window.content")
    return messages


def archive_followup(client, truth):
    """Compare the same reads and a sparse append after both archive passes."""
    from concurrent.futures import ThreadPoolExecutor

    path = f"{CONVERSATIONS}/{truth.cid}"
    turns = (0, truth.s.n // 2, truth.s.n - 1)
    indexes = [2 * i + k for i in turns for k in (0, 1)]

    def read_turn(i):
        # Independent HTTP connections, one synthetic account. Never race
        # cookie updates or duplicate the login work inside this measurement.
        reader = Probe(client.run, None)
        reader.session = client.session
        started = time.monotonic()
        reader.turn(truth, path, i, True)
        return time.monotonic() - started

    # Alternate order so that neither level owns all the warm reads.
    for round_index, workers in enumerate((1, 4, 4, 1)):
        with client.run.stage(f"reader_parallel_{workers}_{round_index}"):
            with ThreadPoolExecutor(max_workers=workers) as pool:
                durations = sorted(pool.map(read_turn, turns * 8))
            client.run.log("reader_batch", parallelism=workers, requests=len(durations),
                           p50_s=round(durations[11], 5), p95_s=round(durations[22], 5))

    stage = client.run.stage
    original = ["Existing question", "Existing answer"]
    with stage("archive_append_open"):
        target = create(client, "Sparse selection", original)
        opened = client.get(f"{CONVERSATIONS}/{target}/append-imports/from-conversation",
                            "POST", status=201, headers=key(), data=dict(source=truth.cid))
        base = "/api/append-imports/" + str(uid(opened["id"]))
        meta = client.get(base)
        fields(meta, dict(state="READY"), "append")
        selection = dict(edition=meta["edition"], volume=0)
    with stage("archive_append_choices"):
        page_size = None
        for i in turns:
            page = 2 * i // page_size if page_size else 0
            rows = client.get(base + "/choices?" + urlencode(dict(**selection, page=page)))
            page_size = rows["page_size"]
            check(page_size > 0, "append.page_size")
            for k in (0, 1):
                fields(rows["items"][(2 * i + k) % page_size],
                       dict(index=2 * i + k, role=("user", "assistant")[k], assets=1 - k, missing=0),
                       "append.selection", i)
    with stage("archive_append_review"):
        decision = dict(**selection, target=target, indexes=indexes)
        review = client.get(base + "/review", "POST", data=decision)
        fields(review, dict(add=len(indexes), skip=0), "append.review")
    with stage("archive_append_commit"):
        payload = dict(**decision, receipt=review["receipt"])
        client.get(base + "/confirm", "POST", data=payload, status=202)
        fields(wait(client, base)["result"], dict(added=len(indexes)), "append.result")
    with stage("archive_append_verify"):
        replay = client.get(base + "/confirm", "POST", data=payload)
        fields(replay["result"], dict(added=len(indexes)), "append.replay")
        verify_sparse_append(client, truth, target, original, turns)
        fields(client.get(path), truth.summary(), "append.source")
        for i in turns:
            client.turn(truth, path, i, True)


def verify_sparse_append(client, truth, target, original, turns):
    assets = client.get(f"{CONVERSATIONS}/{target}/attachments")["items"]
    check(len(assets) == len(turns), "append.attachment_count")
    by_object = {item["asset_object"]["id"]: item for item in assets}
    rows = window(client, target)
    check(len(rows) == len(original) + 2 * len(turns), "append.message_count")
    check([m["current_version"]["display_text"] for m in rows[:len(original)]] == original, "append.prefix")
    for ordinal, i in enumerate(turns):
        item = by_object.get(truth.oid[i])
        fields(item, dict(conversation_id=target, current_occurrence_count=1), "append.attachment", i)
        fields(item["asset_object"], dict(**truth.object(i), status="available"), "append.object", i)
        aid = str(uid(item["id"]))
        check(aid != truth.aid[i], "append.attachment_identity", i)
        offset = len(original) + ordinal * 2
        prompt, answer = rows[offset:offset + 2]
        fields(one(item["occurrences"], "append.link", i),
               dict(message_id=prompt["id"], message_version_id=prompt["current_version"]["id"],
                    is_current_version=True), "append.occurrence", i)
        for k, message in enumerate((prompt, answer)):
            src = 2 * i + k
            fields(message, dict(conversation_id=target, role=("user", "assistant")[k]), "append.row", src)
            check(message["id"] != truth.mid[src], "append.message_identity", src)
            fields(message["current_version"], dict(display_text=truth.body(src).replace(truth.aid[i], aid)),
                   "append.text", src)
        client.consume(f"/api/attachments/{aid}/content", expected=truth.object(i))


def accounts(admin):
    with admin.run.stage("administrator"):
        principal = admin.get("/api/auth/login", "POST", data=dict(
            email="matrix@matrix.invalid", password=admin.password))
        fields(principal, dict(authenticated=True, role="ADMIN"), "admin")
        admin.get("/api/admin/access/registration", "PUT", data=dict(
            mode="OPEN", require_admin_approval=False, email_verification_enabled=False, password_reset_enabled=True))
        user = Probe(admin.run, secrets.token_urlsafe(24))
        account = user.get("/api/auth/register", "POST", status=201, data=dict(
            email="journeys@matrix.invalid", password=user.password, confirm_password=user.password))
        fields(account, dict(authenticated=True, role="USER"), "register")
        owner = str(uid(account["user_id"]))
        check(owner != principal["user_id"] and user.session != admin.session, "owner")
        user.get("/api/system/archive/exports", "POST", headers=key(), status=404, data={"include_archived": True})
    with admin.run.stage("capacity_boundary"):
        def configure(limit):
            settings = dict(storage_quota_enabled=True, maximum_storage_bytes=limit)
            fields(admin.get("/api/admin/features", "PUT", data=settings), settings, "capacity")

        configure(3)
        rejected = create(user, "Boundary", ["文", "a"], status=409)
        fields(rejected["detail"], dict(code="ACCOUNT_STORAGE_EXCEEDED", used_bytes=0, added_bytes=4,
                                        limit_bytes=3, shortage_bytes=1), "quota.reject")
        check(user.get(CONVERSATIONS) == [], "quota.published")
        url = f"/api/admin/users/{owner}/limit-overrides"
        for rev, value in enumerate((4, None)):
            if rev:
                configure(CAPACITY)
            override = admin.get(url, "PUT", headers=key(), data=dict(
                base_revision=rev, limits=dict(storage_bytes=value), reason="Verify exact account capacity"))
            check(override["storage"]["limit_bytes"] == (value or CAPACITY), "quota.override")
            if not rev:
                cid = create(user, "Boundary", ["文", "a"])
                window(user, cid, ["文", "a"])
                fields(user.get("/api/me/storage"), dict(used_bytes=4, available_bytes=0), "quota.exact")
                admin.get(f"{CONVERSATIONS}/{cid}", status=404)
        fields(user.get("/api/me/storage"), dict(used_bytes=4, limit_bytes=CAPACITY), "quota.inherit")
    return user, owner


def mutations(client):
    stage = client.run.stage
    dest = ["Opening", "First response"]
    src = ["Second question", "Second answer", "Unselected question", "Unselected answer"]
    with stage("conversation_create"):
        target = create(client, "Destination", dest)
        source = create(client, "Source", src[:2])
        anchor = window(client, source, src[:2])[-1]["id"]
        inserted = client.get(f"{CONVERSATIONS}/{source}/messages/insert", "POST", status=201, data=dict(
            anchor_message_id=anchor, position="after", mode="pair", messages=[
                dict(role=role, content_markdown=text)
                for role, text in zip(("user", "assistant"), src[2:])]))
        if inserted.get("derived_job_id"):
            wait(client, "/api/tasks/" + str(uid(inserted["derived_job_id"])))
        original = window(client, source, src)
        msg = window(client, target, dest)[1]
    with stage("edit_conflict"):
        route = "/api/messages/" + msg["id"]
        version = msg["current_version"]["id"]
        dest[1] = "# Edited\n\nSyntheticEditedAnswer"
        data = dict(display_text=dest[1], base_version_id=version)
        updated = client.get(route, "PATCH", data=data)
        fields(updated, dict(previous_version_id=version, version_number=2), "edit")
        client.get(route, "PATCH", data={**data, "display_text": "stale"}, status=409)
        edited = window(client, target, dest)[1]["current_version"]
        check(edited["id"] != version and edited["edit_type"] == "manual_edit", "edit.version")
    with stage("edit_index"):
        wait(client, "/api/tasks/" + str(uid(updated["derived_job_id"])))
        hits = client.get(f"/api/search?q=SyntheticEditedAnswer&conversation_id={target}")["items"]
        check(any(h["message_id"] == msg["id"] for h in hits), "edit.search")
        toc = client.get(f"{CONVERSATIONS}/{target}/toc")["items"]
        check(any(item["text"] == "Edited" for item in toc), "edit.toc")
    with stage("append_select"):
        route = f"{CONVERSATIONS}/{target}/append-imports/from-conversation"
        first = client.get(route, "POST", status=201, headers=key(), data=dict(source=source))
        base = "/api/append-imports/" + str(uid(first["id"]))
        meta = client.get(base)
        fields(meta, dict(state="READY"), "append")
        query = dict(edition=meta["edition"], volume=0)
        choices = client.get(base + "/choices?" + urlencode(dict(**query, page=0)))
        check([x["index"] for x in choices["items"]] == list(range(4)), "append.order")
        decision = dict(**query, target=target, indexes=[0, 1])
        review = client.get(base + "/review", "POST", data=decision)
        fields(review, dict(add=2, skip=0), "append.review")
    with stage("append_commit"):
        payload = dict(**decision, receipt=review["receipt"])
        client.get(base + "/confirm", "POST", status=202, data=payload)
        fields(wait(client, base)["result"], dict(added=2), "append.result")
        replay = client.get(base + "/confirm", "POST", data=payload)
        fields(replay["result"], dict(added=2), "append.replay")
        changed = client.get(base + "/confirm", "POST", status=409, data={**payload, "indexes": [2, 3]})
        check(error_code(changed) == "APPEND_ALREADY_SUBMITTED", "append.rebind")
        dest.extend(src[:2])
        window(client, target, dest)
        check(window(client, source, src) == original, "append.source_changed")
    with stage("merge"):
        data = dict(conversation_ids=[target, source], title="Combined")
        headers = key()
        queued = client.get(CONVERSATIONS + "/merge", "POST", status=202, data=data, headers=headers)
        repeat = client.get(CONVERSATIONS + "/merge", "POST", status=202, data=data, headers=headers)
        check(queued["job_id"] == repeat["job_id"], "merge.idempotency")
        result = job(client, queued)
        merged = str(uid(result["conversation_id"]))
        check(merged not in (target, source), "merge.overwrite")
        items = window(client, merged, dest + src)
        window(client, target, dest)
        window(client, source, src)
    with stage("split"):
        split = client.get(f"{CONVERSATIONS}/{merged}/split", "POST", data=dict(
            start_message_id=items[2]["id"], end_message_id=items[3]["id"], title="Selected"))
        cid = str(uid(split["conversation_id"]))
        check(cid not in (target, source, merged), "split.overwrite")
        window(client, cid, dest[2:])
        window(client, merged, dest + src)
    with stage("delete"):
        route = f"{CONVERSATIONS}/{cid}"
        raw(client, route, "DELETE", status=204)
        client.get(route, status=404)
        check(cid not in {c["id"] for c in client.get(CONVERSATIONS)}, "delete.visible")
        window(client, merged, dest + src)


def append_races(user, other):
    """Mutate the reviewed end or source in the gap before confirmation."""
    for side, expected in (("target", "APPEND_REVIEW_CHANGED"), ("source", "APPEND_SOURCE_CHANGED")):
        with user.run.stage("append_changed_" + side):
            ends = {k: create(user, k, [k + " question", k + " answer"]) for k in ("source", "target")}
            route = f"{CONVERSATIONS}/{ends['target']}/append-imports/from-conversation"
            opened = user.get(route, "POST", status=201, headers=key(), data=dict(source=ends["source"]))
            base = "/api/append-imports/" + str(uid(opened["id"]))
            other.get(base, status=404)
            selection = dict(target=ends["target"], edition=user.get(base)["edition"], volume=0, indexes=[0, 1])
            review = user.get(base + "/review", "POST", data=selection)
            fields(review, dict(add=2, skip=0), "append.race_review")
            cid = ends[side]
            anchor = window(user, cid)[-1]["id"]
            inserted = user.get(f"{CONVERSATIONS}/{cid}/messages/insert", "POST", status=201, data=dict(
                anchor_message_id=anchor, position="after", mode="pair", messages=[
                    dict(role="user", content_markdown="Later question"),
                    dict(role="assistant", content_markdown="Later answer")]))
            if inserted.get("derived_job_id"):
                wait(user, "/api/tasks/" + str(uid(inserted["derived_job_id"])))
            before = {k: window(user, v) for k, v in ends.items()}
            check(len(before[side]) == 4, "append.race_not_applied")
            denied = user.get(base + "/confirm", "POST", status=409, data=dict(**selection, receipt=review["receipt"]))
            check(error_code(denied) == expected, "append.stale_review")
            check(before == {k: window(user, v) for k, v in ends.items()}, "append.partial_write")


def imports(client):
    exported = {"metadata": {"powered_by": "ChatGPT Exporter", "title": "Synthetic JSON"},
                "messages": [{"role": "Prompt", "say": "JsonQuestion"}, {"role": "Response", "say": "JsonAnswer"}]}
    markdown = ("# Synthetic\n\n**User:** Synthetic\n**Created:** Unknown\n**Updated:** Unknown\n"
                "**Exported:** Unknown\n**Link:** N/A\n\n## Prompt:\nUnknown\n\nMarkdownQuestion\n\n"
                "## Response:\nUnknown · Synthetic\n\nMarkdownAnswer\n").encode()
    records = [
        dict(record_type="manifest", format="chat-reader-canonical-jsonl", version=2,
             exported_at="2026-07-30T00:00:00Z", conversation=dict(id="synthetic", title="Synthetic Gzip"),
             selection=dict(scope="all_current_messages", message_count=1),
             content=dict(format="markdown", versions="current_only")),
        dict(record_type="message", id="synthetic-1", seq=1, order_key="000001", role="user",
             created_at="2026-07-30T00:00:01Z", current_version=dict(
                 id="version-1", number=1, content_markdown="GzipQuestion",
                 content_hash=digest(b"GzipQuestion"), edit_type="imported")),
    ]
    compressed = gzip.compress(b"".join(json.dumps(row).encode() + b"\n" for row in records), mtime=0)
    for label, suffix, body, mime, expected in (
        ("json", "json", json.dumps(exported).encode(), "application/json", ["JsonQuestion", "JsonAnswer"]),
        ("markdown", "md", markdown, "text/markdown", ["MarkdownQuestion", "MarkdownAnswer"]),
        ("gzip", "canonical.jsonl.gz", compressed, "application/gzip", ["GzipQuestion"]),
    ):
        with client.run.stage("preview_" + label):
            headers, stream = multipart("files", "synthetic." + suffix, body, mime)
            if label == "markdown":
                sessions = "/api/adaptive-import/sessions"
                accepted = client.get(sessions, "POST", status=201, headers={**headers, **key()}, stream=stream)
                route = sessions + "/" + str(uid(accepted["import_id"]))
                preview = wait(client, route, analysis=True)
                group = str(uid(one(preview["groups"], "markdown.group")["id"]))
                query = urlencode(dict(expected_updated_at=preview["updated_at"]))
                sample = client.get(f"{route}/groups/{group}/source-preview?{query}")
                check(sample["preview"]["message_count"] == len(expected), "markdown.preview")
            else:
                preview = client.get("/api/imports/preview", "POST", headers=headers, stream=stream)
                check(preview["status"] == "previewed", "preview")
                check(one(preview["files"], "source")["sha256"] == digest(body), "preview.digest")
            route = "/api/imports/" + str(uid(preview["import_id"]))
        with client.run.stage("commit_" + label):
            project = client.get("/api/projects", "POST", status=201, data={"name": "Import " + label})
            pid = str(uid(project["id"]))
            client.get(route + "/commit", "POST", status=202, data={"project_id": pid})
            result = wait(client, route + "/status")
            fields(result, dict(conversation_count=1, message_count=len(expected)), "import")
            fields(client.get(route), dict(status="committed", conversation_ids=result["conversation_ids"]),
                   "import.reopen")
            cid = str(uid(one(result["conversation_ids"], "import.count")))
            fields(client.get(f"{CONVERSATIONS}/{cid}"), dict(project_id=pid), "import.project")
            window(client, cid, expected)
        with client.run.stage("cleanup_" + label):
            verify_cleanup(client, route, [cid])
            fields(client.get(f"{CONVERSATIONS}/{cid}"), dict(project_id=pid), "cleanup.project")
            window(client, cid, expected)
    with client.run.stage("discard_preview"):
        body = json.dumps({**exported, "metadata": {**exported["metadata"], "title": "Discard this"}}).encode()
        headers, stream = multipart("files", "discard.json", body, "application/json")
        preview = client.get("/api/imports/preview", "POST", headers=headers, stream=stream)
        route = "/api/imports/" + str(uid(preview["import_id"]))
        source = one(client.get(route + "/source-artifacts"), "discard.source")
        check(source["sha256"] == digest(body), "discard.digest")
        raw(client, route, "DELETE", status=204)
        receipt = verify_cleanup(client, route, [])
        raw(client, route, "DELETE", status=204)
        check(verify_cleanup(client, route, []) == receipt, "discard.duplicate")


def verify_cleanup(client, route, conversations):
    task = "/api/tasks/" + route.rsplit("/", 1)[1]
    start = time.monotonic()
    while True:
        row = client.get(task, timeout=5)
        check(row["status"] == ("committed" if conversations else "cancelled"), "cleanup.state")
        fields(row["result"], dict(conversation_ids=conversations), "cleanup.conversations")
        receipt = row["result"].get("source_cleanup")
        if receipt and receipt["state"] == "completed":
            check(not receipt["retryable"] and not client.get(route + "/source-artifacts"), "cleanup.remaining")
            return receipt
        check(receipt and receipt["state"] in ("pending", "running"), "cleanup.failed")
        check(time.monotonic() - start < 10, "cleanup.stalled")
        time.sleep(0.25)


def snapshot(client):
    """Compare canonical messages and every asset, including multiplicity, across a restore."""
    out = {}
    for row in client.get(CONVERSATIONS):
        cid = str(uid(row["id"]))
        messages = window(client, cid)
        assets = client.get(f"{CONVERSATIONS}/{cid}/attachments")["items"]
        hashes = {str(uid(a["id"])): digest(raw(client, "/api/attachments/" + a["id"] + "/content"))
                  for a in assets}
        # Restores assign new attachment IDs. Resolve every link to its own
        # conversation's downloaded bytes before comparing the ordered bodies.
        def resolve(m):
            body = m["current_version"]["display_text"]
            return m["role"], re.sub(r"cr-asset://([0-9a-f-]+)", lambda hit: hashes[hit[1]], body)

        out[cid] = (tuple(map(resolve, messages)), tuple(hashes.values()))
    return out


def verify_copies(before, after):
    check(bool(before) and before.items() <= after.items(), "restore.overwrite")
    added = Counter(after[cid] for cid in after.keys() - before.keys())
    check(added == Counter(before.values()), "restore.content")


def reader_zip(label, attachment):
    title = "Synthetic " + label
    path = "assets/report.csv"
    source = "source-" + label
    chain = bytes(32)
    for i in range(0, len(attachment), 256 * 1024):
        chain = hashlib.sha256(chain + attachment[i:i + 256 * 1024]).digest()
    manifest = dict(version="reader-chat-v1", source_id=source, title=title, lineage="tree",
                    messages=[], assets=[dict(path=path, kind="file", root=chain.hex())], partial=False)
    md = bytearray(f"# {title}\n\n".encode())
    entries = []
    texts = [label + " question", f"{label} answer\n\n[report]({path})"]
    for i, (role, text) in enumerate(zip(("user", "assistant"), texts)):
        md.extend(f"## {role.capitalize()}\n\n".encode())
        data = text.encode()
        entries.append(dict(id=f"{label}-{i}", parent=f"{label}-0" if i else None, source_path=[f"node-{i}"],
                            role=role, bytes=len(data), offset=len(md), sha256=digest(data),
                            assets=[path] if i else [], at=None))
        md.extend(data + b"\n\n")
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("reader/source.jsonl", "".join(json.dumps(r) + "\n" for r in entries))
        z.writestr("conversation.md", md)
        z.writestr(path, attachment)
    return buf.getvalue(), texts, source


def pair(user, owner, *, continued=False):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    consent = user.get("/api/extension-devices/authorize", "POST", data=dict(
        client=CLIENT, challenge=challenge, state=secrets.token_urlsafe(32), expected_user_id=owner))
    code = one(parse_qs(urlsplit(consent["redirect"]).query)["code"], "device.code")
    device = Probe(user.run, None)
    headers = {"Origin": "chrome-extension://" + CLIENT}
    grant = device.get(EXT + "/token", "POST", headers=headers, data=dict(client=CLIENT, verifier=verifier, code=code))
    check(not device.session and grant["user_id"] == owner, "device.owner")
    headers["Authorization"] = "Bearer " + grant["access_token"]
    if continued:
        # Keep the rotating grant on the isolated client only, never in a
        # result, history entry or HTTP event. The first device was revoked.
        device.refresh_token = grant["refresh_token"]
        device.refresh_at = time.monotonic() + 420
    project = user.get("/api/extension-devices/import-project", "POST", data=dict(
        device_id=grant["device_id"], expected_user_id=owner,
        name="Continued extension" if continued else "Synthetic extension"))
    pid = str(uid(project["id"]))
    check(pid in {p["id"] for p in device.get(EXT + "/projects", headers=headers)}, "device.project")
    return device, headers, pid


def transfer(device, headers, request_id, project, data):
    url = EXT + "/transfers/" + request_id
    binding = dict(size=len(data), sha256=digest(data), project=project)
    row = device.get(url, "POST", headers=headers, data=binding)
    check(row["offset"] == 0, "transfer.offset")
    chunks = 0
    while row["offset"] < len(data):
        offset = row["offset"]
        chunk = data[offset:offset + row["chunk_bytes"]]
        check(len(chunk) > 0, "transfer.stalled")
        h, stream = multipart("chunk", "part.bin", chunk, "application/octet-stream",
                              offset=offset, sha256=digest(chunk))
        row = device.get(url + "/chunks", "POST", headers={**headers, **h}, stream=stream)
        check(row["offset"] == offset + len(chunk), "transfer.wrong_offset")
        chunks += 1
        if chunks == 1:
            resumed = device.get(url, "POST", headers=headers, data=binding)
            check(resumed["offset"] == row["offset"], "transfer.resume")
    check(chunks > 1, "transfer.single_chunk")
    device.run.log("transfer", chunks=chunks, byte_size=len(data))
    return device.get(url + "/finish", "POST", headers=headers)


def extension(user, owner):
    stage = user.run.stage
    with stage("plugin_consent"):
        device, headers, pid = pair(user, owner)
    ids = []
    for label, content in (("single", b"report,1\n"), ("batch_one", b"report,1\n"),
                           ("batch_two", b"report,2\n" * 470000)):
        with stage("plugin_" + label + "_upload"):
            data, texts, source = reader_zip(label, content)
            request_id = str(uuid4())
            if label == "batch_two":
                receipt = transfer(device, headers, request_id, pid, data)
            else:
                h, stream = multipart("files", "reader.zip", data, "application/zip", target_project_id=pid)
                receipt = device.get(EXT + "/imports", "POST", status=201,
                                     headers={**h, **headers, "Idempotency-Key": request_id}, stream=stream)
            iid = str(uid(receipt["id"]))
            route = EXT + "/imports/" + iid
            check(device.get(EXT + "/requests/" + request_id, headers=headers)["id"] == iid, "plugin.receipt")
        with stage("plugin_" + label + "_review"):
            review = wait(device, route, headers=headers, review=True)
            fields(review, dict(action="new", messages=2), "plugin.review")
        with stage("plugin_" + label + "_commit"):
            device.get(route + "/commit", "POST", status=202, headers=headers, data=dict(receipt=review["receipt"]))
            done = wait(device, route, headers=headers)
            cid = str(uid(done["conversation_id"]))
            check(cid not in ids, "plugin.overwrite")
            ids.append(cid)
            fields(done["result"]["saved_project"], dict(state="project", id=pid), "plugin.project")
            found = device.get(EXT + "/sources/status", "POST", headers=headers, data=dict(source_id=source))
            check(found["conversation_id"] == cid, "plugin.lookup")
            item = one(user.get(f"{CONVERSATIONS}/{cid}/attachments")["items"], "plugin.asset")
            actual = raw(user, "/api/attachments/" + str(uid(item["id"])) + "/content")
            check(actual == content, "plugin.content")
            texts[1] = texts[1].replace("assets/report.csv", "cr-asset://" + item["id"])
            messages = window(user, cid, texts)
            occurrence = one(item["occurrences"], "plugin.reference")
            check(occurrence["message_id"] == messages[1]["id"], "plugin.reference.owner")
            device.run.log("verified_asset", byte_size=len(content), sha256=digest(actual))
    with stage("plugin_catalog"):
        conversations = EXT + "/conversations"
        selected = conversations + "/" + ids[0]
        listing = conversations + "?view=pinned&project_id=" + pid
        for pinned in (True, False):
            raw(device, selected + "/pin?project_id=" + pid, "PATCH", headers=headers, status=204,
                data=dict(is_pinned=pinned))
            items = device.get(listing, headers=headers)["items"]
            check([r["id"] for r in items] == ([ids[0]] if pinned else []), "plugin.pin")
        files = EXT + "/files?project_id=" + pid
        rows = device.get(files, headers=headers)["items"]
        check(Counter(f["conversation_id"] for f in rows) == Counter(ids), "plugin.files")
        file = one([f for f in rows if f["conversation_id"] == ids[0]], "plugin.file")
        fid = str(uid(file["id"]))
        raw(device, selected + "/files/" + fid, "PATCH", headers=headers, status=204,
            data=dict(display_name="updated.csv"))
        found = one([f for f in device.get(files, headers=headers)["items"] if f["id"] == fid], "plugin.renamed")
        fields(found, dict(name="updated.csv", conversation_id=ids[0], bytes=len(b"report,1\n")), "plugin.rename")
        verify_attachment(user, "/api/attachments/" + fid, b"report,1\n")
    with stage("plugin_options"):
        url = EXT + "/context/options"
        before = device.get(url, headers=headers)
        first = dict(preset_id=before["preset_id"], revision=before["revision"],
                     include_attachments=False, include_continuation=False)
        saved = device.get(url, "PUT", headers=headers, data=first)
        check(saved["attachments"] == "metadata_only", "plugin.options")
        device.get(url, "PUT", status=409, headers=headers, data=first)
        web = user.get("/api/preferences/context-quick-preset")
        check(web["preset_id"] == saved["preset_id"], "plugin.preset")
        updated = device.get(url, "PUT", headers=headers, data=dict(
            preset_id=saved["preset_id"], revision=saved["revision"], include_attachments=True,
            include_continuation=True))
        check(updated["attachments"] == "include" and updated == device.get(url, headers=headers), "plugin.options")
    with stage("plugin_context_export"):
        request = device.get(f"{EXT}/conversations/{ids[0]}/context", "POST", status=202, headers={**headers, **key()})
        check(request["context_policy"]["attachments"] == "include", "plugin.export.config")
        result = wait(device, EXT + "/exports/" + str(uid(request["id"])), headers=headers)
        route = EXT + "/artifacts/" + str(uid(result["artifact_id"]))
        claim = device.get(route + "/claim", "POST", headers=headers, data=dict(session_id=str(uuid4())))
        blob = raw(device, route + "/download?claim=" + str(uid(claim["claim"])), headers=headers)
        with ZipFile(BytesIO(blob)) as z:
            check({"manifest.json", "conversation.canjsonl", "annotations.md"} <= set(z.namelist())
                  and b"single question" in z.read("conversation.canjsonl")
                  and any(z.read(n) == b"report,1\n" for n in z.namelist()), "plugin.export")
    with stage("plugin_disconnect"):
        raw(device, EXT + "/device", "DELETE", status=204, headers=headers)
        device.get(EXT + "/projects", headers=headers, status=401)
    return ids, pid


def verify_batch(blob, expected):
    """The fixture consists of small, metadata-only canonical documents."""
    with ZipFile(BytesIO(blob)) as archive:
        entries = archive.infolist()
        check(len(entries) == len(expected), "batch.count")
        for index, (entry, (cid, messages)) in enumerate(zip(entries, expected), 1):
            check(entry.filename.startswith(f"{index:03}-") and entry.filename.endswith(".canonical.jsonl")
                  and "/" not in entry.filename and "\\" not in entry.filename, "batch.name")
            rows = [json.loads(line) for line in archive.read(entry).splitlines()]
            fields(rows[0], dict(record_type="manifest", format="chat-reader-canonical-jsonl", version=2),
                   "batch.manifest")
            check(rows[0]["conversation"]["id"] == cid, "batch.order")
            fields(rows[-1], dict(record_type="end", message_count=len(messages), record_count=len(rows)),
                   "batch.trailer")
            items = [row for row in rows if row["record_type"] == "message"]
            check(len(items) == len(messages), "batch.messages")
            for row, original in zip(items, messages):
                fields(row, dict(id=original["id"], role=original["role"]), "batch.message")
                version = original["current_version"]
                fields(row["current_version"], dict(id=version["id"], content_markdown=version["display_text"]),
                       "batch.version")


def batch_export(user, admin, ids):
    # Use reverse selection order so sorting by creation would not pass.
    with user.run.stage("batch_export"):
        expected = [(cid, window(user, cid)) for cid in reversed(ids)]
        data = dict(conversation_ids=[cid for cid, _ in expected])
        route = CONVERSATIONS + "/batch-export"
        # The browser persists the prefixed submission key and looks up its UUID.
        request_id = str(uuid4())
        headers = {"Idempotency-Key": "batch-export-" + request_id}
        receipt = route + "/requests/" + request_id
        request = user.get(route, "POST", status=202, data=data, headers=headers)
        lookup = user.get(receipt)
        check(lookup["found"] and lookup["task"]["job_id"] == request["job_id"], "batch.receipt")
        check(admin.get(receipt)["found"] is False, "batch.private")
        retry = user.get(route, "POST", status=202, data=data, headers=headers)
        check(retry["job_id"] == request["job_id"], "batch.duplicate")
        user.get(route, "POST", status=409, data=dict(conversation_ids=ids), headers=headers)
        export = job(user, request)
    with user.run.stage("batch_download"):
        artifact = "/api/exports/" + str(uid(export["artifact_id"]))
        admin.get(artifact, status=404)
        viewer = dict(session_id=str(uuid4()))
        state = user.get(artifact + "/usage", "POST", data=viewer)
        fields(state, dict(status="available", release_on_close=True), "batch.viewer")
        claim = user.get(artifact + "/download-claims", "POST", data=dict(session_id=str(uuid4())))
        url = claim["download_url"]
        check(url.startswith(artifact + "/download?claim="), "batch.claim")
        blob = raw(user, url)
        verify_batch(blob, expected)
        user.run.log("verified_batch", conversations=len(expected), byte_size=len(blob), sha256=digest(blob))
    with user.run.stage("batch_release"):
        state = user.get(artifact + "/release", "POST", data=viewer)
        check(state["artifact_id"] == export["artifact_id"], "batch.release")


def single_export(user, ids):
    with user.run.stage("export_recovery"):
        route = f"{CONVERSATIONS}/{ids[0]}/exports"
        headers = key()
        suffix = "/by-request/" + headers["Idempotency-Key"]
        check(user.get(route + suffix)["task"] is None, "export.stale")
        options = dict(format="canjson_v2", include_source_refs=False)
        queued = user.get(route + "?background=true", "POST", data=options, headers=headers, status=202)
        check(user.get(route + suffix)["task"]["job_id"] == queued["job_id"], "export.lookup")
        check(user.get(f"{CONVERSATIONS}/{ids[1]}/exports" + suffix)["task"] is None, "export.wrong_owner")
        result = job(user, queued)
    with user.run.stage("export_compare"):
        with ZipFile(BytesIO(raw(user, result["download_url"]))) as archive:
            name = one(archive.namelist(), "export.file")
            check(name.endswith(".canonical.jsonl"), "export.format")
            saved = archive.read(name)
        direct = raw(user, route, "POST", data=options)
        expected = window(user, ids[0])
        documents = []
        for data in (saved, direct):
            rows = [json.loads(line) for line in data.splitlines()]
            fields(rows[0], dict(record_type="manifest", format="chat-reader-canonical-jsonl", version=2),
                   "export.manifest")
            check(rows[0]["conversation"]["id"] == ids[0], "export.conversation")
            fields(rows[-1], dict(record_type="end", message_count=len(expected), record_count=len(rows)),
                   "export.end")
            messages = [row for row in rows if row["record_type"] == "message"]
            check([(r["id"], r["current_version"]["content_markdown"]) for r in messages] ==
                  [(m["id"], m["current_version"]["display_text"]) for m in expected], "export.content")
            check(bool(rows[0].pop("exported_at")), "export.timestamp")
            documents.append(rows)
        check(documents[0] == documents[1], "export.mismatch")


def verify_attachment(client, path, expected):
    fields(client.get(path), dict(id=path.rsplit("/", 1)[1]), "attachment.metadata")
    with client.request(path + "/content", "HEAD", timeout=10) as response:
        check(response.getheader("Content-Length") == str(len(expected)) and not response.read(), "attachment.head")
    check(raw(client, path + "/content") == expected, "attachment.bytes")


def check_readers(user, admin, owner, ids, pid):
    cid = ids[0]
    route = f"{CONVERSATIONS}/{cid}"
    with user.run.stage("admin_reader"):
        messages = window(user, cid)
        mids = [r["id"] for r in messages]
        asset = one(user.get(route + "/attachments")["items"], "reader.asset")["id"]
        base = "/api/admin/content/users/" + owner
        detail = base + "/conversations/" + cid
        user.get(detail, status=404)
        admin.get(route, status=404)
        projects = admin.get(base + "/projects")
        check(any(p["id"] == pid and p["conversation_count"] == len(ids) for p in projects), "admin.project")
        query = urlencode(dict(user_id=owner, project_id=pid, conversation_id=cid, q="question"))
        hit = one(admin.get("/api/admin/content/search?" + query)["items"], "admin.content")
        fields(hit, dict(conversation_id=cid, user_id=owner), "admin.scope")
        preview = user.get("/api/projects/" + pid + "/export-preview")
        check(len(preview["active_ids"]) == preview["count"] == len(ids) and
              set(preview["active_ids"]) == set(ids), "project.export_preview")
        fields(admin.get(detail), dict(id=cid, message_count=2), "admin.conversation")
        turn = admin.get(detail + "/reader-turn")
        check([m["id"] for m in turn["items"]] == mids and turn["total_messages"] == 2, "admin.turn")
        hit = one(admin.get(detail + "/search?q=question")["items"], "admin.search")
        check(hit["message_id"] == mids[0], "admin.hit")
        verify_attachment(admin, base + "/attachments/" + asset, b"report,1\n")
    with user.run.stage("attachment_range"):
        content = "/api/attachments/" + asset + "/content"
        admin.get(content, status=404)
        verify_attachment(user, "/api/attachments/" + asset, b"report,1\n")
        for interval, bounds, body in (("0-2", "0-2", b"rep"), ("3-6", "3-6", b"ort,"), ("-2", "7-8", b"1\n")):
            with user.request(content, status=206, headers={"Range": "bytes=" + interval}) as resp:
                check(resp.getheader("Content-Range") == "bytes " + bounds + "/9", "attachment.range")
                check(resp.getheader("Content-Length") == str(len(body)) and resp.read() == body, "attachment.slice")
        raw(user, content, status=416, headers={"Range": "bytes=9-"})
    with user.run.stage("attachment_preview"):
        path = "/api/attachments/" + asset + "/derivatives/text_extract"
        headers = key()
        queued = user.get(path, "POST", headers=headers, status=202)
        replay = user.get(path, "POST", headers=headers, status=202)
        check(queued["job_id"] == replay["job_id"], "preview.idempotency")
        job(user, queued)
        content = path + "/content"
        admin.get(content, status=404)
        for method in ("HEAD", "GET"):
            with user.request(content, method, timeout=10) as response:
                check(response.getheader("Content-Type").split(";")[0] == "text/plain", "preview.mime")
                check(response.getheader("Content-Length") == "9", "preview.length")
                check(response.read() == (b"" if method == "HEAD" else b"report,1\n"), "preview.bytes")
        check(raw(user, content, status=206, headers={"Range": "bytes=1-3"}) == b"epo", "preview.range")
    with user.run.stage("share_create"):
        guest = Probe(user.run, None)
        share = user.get(route + "/shares", "POST", data=dict(scope="conversation", content_mode="live"))
        link = "/api/shared/" + share["token"]
        revoke = "/api/shares/" + str(uid(share["id"])) + "/revoke"
        admin.get(revoke, "POST", status=404)
    with user.run.stage("share_read"):
        turn = guest.get(link + "/reader-turn")
        check([m["id"] for m in turn["items"]] == mids and turn["total_messages"] == 2, "share.turn")
        for item in turn["items"]:
            blocks = guest.get(link + "/messages/" + item["id"] + "/blocks")
            check(blocks and blocks == item["render_blocks"], "share.blocks")
        attachment = link + "/attachments/" + asset
        verify_attachment(guest, attachment, b"report,1\n")
        outside = one(user.get(f"{CONVERSATIONS}/{ids[1]}/attachments")["items"], "other.asset")["id"]
        guest.get(link + "/attachments/" + outside + "/content", status=404)
        check(not guest.session, "share.guest_session")
    with user.run.stage("share_revoke"):
        user.get(revoke, "POST")
        guest.get(link + "/reader-turn", status=410)
        guest.get(attachment + "/content", status=410)
        check(window(user, cid) == messages, "share.modified")


def comparable_position(position):
    # PostgreSQL may return the same instant in the deployment time zone.
    result = dict(position)
    for field in ("created_at", "updated_at"):
        result[field] = datetime.fromisoformat(result[field])
        check(result[field].utcoffset() is not None, "position.timezone")
    return result


def reader_state(user, admin, cid):
    route = f"{CONVERSATIONS}/{cid}"
    first = window(user, cid)[0]
    with user.run.stage("reading_sync"):
        path = route + "/reading-position"
        admin.get(path, status=404)

        def operation(revision, offset):
            return dict(operation_id=str(uuid4()), base_revision=revision, position=dict(
                message_id=first["id"], block_index=0, scroll_offset=offset,
                anchor_data=dict(position_mode="block-relative-v2", character_offset=offset)))

        request = operation(0, 1)
        initial = user.get(path + "/sync", "POST", data=request)
        fields(initial["position"], dict(revision=1, scroll_offset=1), "position.initial")
        stale = user.get(path + "/sync", "POST", data=operation(0, 3))
        check(stale["status"] == "conflict" and
              comparable_position(stale["position"]) == comparable_position(initial["position"]), "position.conflict")
        latest = user.get(path + "/sync", "POST", data=operation(1, 3))
        fields(latest["position"], dict(revision=2, scroll_offset=3), "position.resolve")
        check(user.get(path + "/sync", "POST", data=request) == initial, "position.receipt")
        check(comparable_position(user.get(path)["position"]) == comparable_position(latest["position"]),
              "position.reverted")
    with user.run.stage("annotation_notebook"):
        note = user.get(route + "/annotations", "POST", status=201, data=dict(
            message_id=first["id"], message_version_id=first["current_version"]["id"], annotation_type="highlight",
            color="yellow", start_block_index=0, start_offset=0, end_block_index=0, end_offset=6, quote="single"))
        path = "/api/annotations/" + str(uid(note["id"]))
        user.get(path, "PATCH", data=dict(base_revision=1, comment_markdown="Linked note"))
        user.get(path, "PATCH", data=dict(base_revision=1, comment_markdown="stale"), status=409)
        admin.get(route + "/annotations", status=404)
        notebook = user.get(route + "/notebook")
        user.get(route + "/notebook", "PUT", data=dict(
            id=notebook["id"], base_revision=notebook["revision"], title="Reading notes", blocks=[
                dict(id=str(uuid4()), type="annotation_reference", annotation_id=note["id"]),
                dict(id=str(uuid4()), type="markdown", markdown="Notebook body")]))
        return read_links(user, cid)


def read_links(user, cid):
    route = f"{CONVERSATIONS}/{cid}"
    first = window(user, cid)[0]
    position = user.get(route + "/reading-position")["position"]
    fields(position, dict(conversation_id=cid, message_id=first["id"], block_index=0, scroll_offset=3),
           "position.link")
    check(position["anchor_data"]["character_offset"] == 3, "position.anchor")
    note = one(user.get(route + "/annotations"), "notes.count")
    fields(note, dict(message_id=first["id"], message_version_id=first["current_version"]["id"],
                      quote="single", comment_markdown="Linked note"), "notes.link")
    notebook = user.get(route + "/notebook")
    check(notebook["title"] == "Reading notes" and len(notebook["blocks"]) == 2, "notebook.structure")
    ref, text = notebook["blocks"]
    fields(ref, dict(type="annotation_reference", annotation_id=note["id"]), "notebook.link")
    fields(text, dict(type="markdown", markdown="Notebook body"), "notebook.body")
    ids = [cid, first["id"], first["current_version"]["id"], position["id"], note["id"], notebook["id"],
           ref["id"], text["id"]]
    check(len(set(ids)) == len(ids) and all(uid(value) for value in ids), "notes.identity")
    return tuple(ids)


def verify_restored_links(user, original, expected_count):
    copies = [row["id"] for row in user.get(CONVERSATIONS) if row["title"] == "Synthetic single"]
    check(len(copies) == expected_count and original[0] in copies, "restore.link_count")
    seen = set()
    for cid in copies:
        links = read_links(user, cid)
        check(cid != original[0] or original == links, "restore.original_changed")
        check(seen.isdisjoint(links), "restore.cross_link")
        seen.update(links)
    user.run.log("verified_links", conversations=len(copies), identities=len(seen))


def verify_archive(blob, name, expected, credentials):
    """Independently verify the synthetic archive before asking Reader to import it."""
    with ZipFile(BytesIO(blob)) as pack:
        names = set(pack.namelist())
        check(pack.testzip() is None and len(names) > 1, "archive.invalid")
        check(len(names) == len(pack.infolist()), "archive.duplicate_path")
        header = pack.read("manifest.json")
        check(not any(secret in header for secret in credentials), "archive.manifest_credentials")
        manifest = json.loads(header)
        fields(manifest, dict(format=f"chat-reader-{name}-archive", version=6 if name == "system" else 1),
               "archive.format")
        objects = {sha for _, hashes in expected.values() for sha in hashes}
        fields(manifest["assets"], dict(complete=True, included_objects=len(objects)), "archive.assets")
        paths = {f"assets/objects/{sha[:2]}/{sha}" for sha in objects}
        entries = manifest["canonical_entries"]
        check(names == paths | {"manifest.json"} | {entry["path"] for entry in entries}
              and len(entries) + len(paths) + 1 == len(names), "archive.members")
        for path in paths:
            check(digest(pack.read(path)) == path.rsplit("/", 1)[1], "archive.object")
        excluded = {"auth_principals", "auth_sessions", "source_artifacts", "import_records",
                    "background_jobs", "export_artifacts", "offline_packages", "extension_devices"}
        check(not names.intersection(f"data/{table}.jsonl" for table in excluded), "archive.nonportable")
        seen = []
        for entry in entries:
            path = entry["path"]
            check(re.fullmatch(r"data/[a-z0-9_]+\.jsonl", path), "archive.path")
            payload = pack.read(path)
            rows = payload.splitlines()
            fields(entry, dict(byte_size=len(payload), sha256=digest(payload), record_count=len(rows)),
                   "archive.entry")
            check(not any(secret in payload for secret in credentials) and b"$argon2" not in payload
                  and not re.search(rb'"(?:password_hash|access_token|token_digest|session_secret)"\s*:', payload),
                  "archive.credentials")
            if path == "data/conversations.jsonl":
                seen = [json.loads(row)["id"] for row in rows]
        check(len(seen) == len(expected) and set(seen) == set(expected), "archive.ownership")


def preference_choice(account, other, decision):
    current = account.get("/api/preferences")
    check(current["theme_mode"] == "light", "preferences.overwritten")
    choice = one(current["archive_preference_adoptions"], "preferences.pending")
    route = "/api/preferences/archive-adoptions/" + str(uid(choice["id"]))
    other.get(route, "POST", data=dict(decision=decision), status=404)
    for _ in range(2):
        resolved = account.get(route, "POST", data=dict(decision=decision))
        fields(resolved, dict(theme_mode="dark" if decision == "adopt" else "light",
                              archive_preference_adoptions=[]), "preferences.choice")
    opposite = "keep" if decision == "adopt" else "adopt"
    account.get(route, "POST", data=dict(decision=opposite), status=409)
    fields(account.get("/api/preferences"), dict(theme_mode=resolved["theme_mode"],
                                                  archive_preference_adoptions=[]), "preferences.persisted")


def migration_fixture(admin):
    # Only this newly registered synthetic identity will leave the isolated
    # instance after export. The original account stays for the mapping case.
    account = Probe(admin.run, secrets.token_urlsafe(24))
    data = dict(email=MIGRATING, password=account.password, confirm_password=account.password)
    created = account.get("/api/auth/register", "POST", status=201, data=data)
    fields(created, dict(authenticated=True, role="USER"), "migration.register")
    source_id = str(uid(created["user_id"]))
    fields(account.get("/api/auth/session"), dict(user_id=source_id, role="USER"), "migration.owner")
    create(account, "Migrating", ["Migrated question", "Migrated answer"])
    account.get("/api/preferences", "PATCH", data=dict(theme_mode="dark"))
    return account, source_id, snapshot(account)


def retire_fixture(admin, account, source_id):
    route = "/api/admin/access/users/" + source_id
    fields(admin.get(route + "/deletion-impact"), dict(user_id=source_id), "migration.impact")
    headers = key()
    request = dict(confirm_user_id=source_id)
    queued = admin.get(route + "/delete", "POST", status=202, headers=headers, data=request)
    job(admin, queued)
    admin.get(route, status=404)
    account.get(CONVERSATIONS, status=401)


def verify_new_account(admin, other, old, source_id, expected):
    targets = admin.get("/api/system/archive/account-targets?q=migrating")
    target = str(uid(one(targets["items"], "migration.target")["id"]))
    check(target != source_id, "migration.reused_identity")
    route = "/api/admin/access/users/" + target
    fields(admin.get(route), dict(status="ACTIVE", role="USER"), "migration.status")
    old.get(CONVERSATIONS, status=401)
    fresh = Probe(admin.run, secrets.token_urlsafe(24))
    fresh.get("/api/auth/login", "POST", status=401, data=dict(email=MIGRATING, password=old.password))
    check(not fresh.session, "migration.old_password")
    other.get(route + "/password-reset", "POST", status=404, data={})
    grant = admin.get(route + "/password-reset", "POST", status=201, data=dict(expires_in_minutes=30))
    token = one(parse_qs(urlsplit(grant["reset_url"]).query)["token"], "migration.reset")
    raw(fresh, "/api/auth/password-reset", "POST", status=204,
        data=dict(token=token, new_password=fresh.password, confirm_password=fresh.password))
    login = fresh.get("/api/auth/login", "POST", data=dict(email=MIGRATING, password=fresh.password))
    fields(login, dict(authenticated=True, role="USER", user_id=target), "migration.login")
    check(fresh.get("/api/preferences")["theme_mode"] == "dark", "migration.preferences")
    actual = snapshot(fresh)
    check(expected.keys().isdisjoint(actual) and Counter(actual.values()) == Counter(expected.values()),
          "migration.content")
    for cid in actual:
        other.get(f"{CONVERSATIONS}/{cid}", status=404)


def archive(client, user, owner, original, *, system):
    stage = client.run.stage
    name = "system" if system else "personal"
    base = "/api/" + ("system" if system else "me") + "/archive"
    accounts = (client, user) if system else (user,)
    if system:
        with stage("system_migration_fixture"):
            old, source_id, extra = migration_fixture(client)
    with stage(name + "_export"):
        for account in accounts:
            account.get("/api/preferences", "PATCH", data=dict(theme_mode="dark"))
        before = snapshot(user)
        if system:
            root_before = snapshot(client)
        receipt = client.get(base + "/exports", "POST", status=202, headers=key(), data=dict(include_archived=True))
        exported = job(client, receipt)
        blob = raw(client, exported["download_url"])
        expected = {**before, **root_before, **extra} if system else before
        participants = (*accounts, old) if system else accounts
        credentials = {value.encode() for account in participants
                       for value in (account.password, account.session.partition("=")[2]) if value}
        verify_archive(blob, name, expected, credentials)
        client.run.log("archive", byte_size=len(blob), sha256=digest(blob))
    if system:
        with stage("admin_remove_fixture"):
            retire_fixture(client, old, source_id)
    with stage(name + "_preview"):
        for account in accounts:
            account.get("/api/preferences", "PATCH", data=dict(theme_mode="light"))
        headers, stream = multipart("file", name + ".cr", blob, "application/octet-stream")
        receipt = client.get(base + "/previews", "POST", status=202, headers={**headers, **key()}, stream=stream)
        preview = job(client, receipt)
        pid = str(uid(receipt["job_id"]))
        payload = dict(preview_job_id=pid, content_digest=preview["content_digest"])
        check(preview["artifact_available"] is True, "archive.unavailable")
        if system:
            targets = client.get(base + "/account-targets?q=journeys")
            check(one(targets["items"], "archive.targets")["id"] == owner, "archive.target")
            user.get(base + "/account-targets", status=404)
            mapping = f"{base}/previews/{pid}/accounts"
            page = client.get(mapping)
            fields(page, dict(total=3, unresolved=2), "archive.accounts")
            pending = {r["source_key"]: r for r in page["items"] if r["decision"] == "UNSET"}
            check(set(pending) == {owner, source_id} and all(r["role"] == "USER" for r in pending.values()),
                  "archive.unresolved")
            new = dict(decision="NEW", target_user_id=None, base_revision=page["revision"])
            client.get(mapping + "/" + owner, "PATCH", status=409, data=new)
            client.get(mapping + "/" + owner, "PATCH", data=dict(
                decision="EXISTING", target_user_id=owner, base_revision=page["revision"]))
            client.get(mapping + "/" + source_id, "PATCH", status=409, data=new)
            page = client.get(mapping)
            check(page["unresolved"] == 1, "archive.stale_mapping")
            client.get(mapping + "/" + source_id, "PATCH", data={**new, "base_revision": page["revision"]})
            page = client.get(mapping)
            check(page["unresolved"] == 0, "archive.mapping")
            payload["ownership_revision"] = page["revision"]
            user.get(mapping, status=404)
        client.get(base + "/restores", "POST", status=409, data={**payload, "content_digest": "0" * 64})
    with stage(name + "_restore"):
        queued = client.get(base + "/restores", "POST", status=202, data=payload)
        duplicate = client.get(base + "/restores", "POST", status=202, data=payload)
        check(queued["job_id"] == duplicate["job_id"], "archive.duplicate")
        restored = job(client, queued)
        count = len(expected)
        check(restored["counts"]["conversations"] == count, "archive.count")
        verify_copies(before, snapshot(user))
        if system:
            verify_copies(root_before, snapshot(client))
        check(client.get("/api/tasks/" + pid)["result"]["artifact_available"] is False, "archive.cleanup")
        client.run.log("verified_restore", conversations=count)
    with stage(name + "_readback"):
        verify_restored_links(user, original, 4 if system else 2)
        check(user.get("/api/preferences")["theme_mode"] == "light", "preferences.overwrite")
    if system:
        with stage("system_preference_choice"):
            fields(restored, dict(preferences_imported=True, preferences_pending_choice=2), "preferences.pending")
            fields(restored["counts"], dict(preferences_imported=1), "preferences.new_only")
            preference_choice(user, client, "adopt")
            preference_choice(client, user, "keep")
        with stage("system_new_account"):
            verify_new_account(client, user, old, source_id, extra)


def account_actions(user, admin, owner):
    with user.run.stage("account_profile"):
        profile = dict(display_name="Synthetic reader")
        fields(user.get("/api/auth/me", "PATCH", data=profile), profile, "profile.update")
        fields(user.get("/api/auth/session"), dict(**profile, user_id=owner), "profile.session")
    with user.run.stage("admin_request"):
        mine, inbox = "/api/me/requests", "/api/admin/requests"
        issue = dict(kind="ISSUE", title="Synthetic support", body="Verify export", notify_replies=False)
        opened = user.get(mine, "POST", headers=key(), data=issue, status=201)
        suffix = "/" + str(uid(opened["id"]))
        check(any(r["id"] == opened["id"] for r in admin.get(inbox)["items"]), "request.list")
        user.get(inbox, status=404)
        reply = admin.get(inbox + suffix + "/messages", "POST", headers=key(),
                          data=dict(base_revision=opened["revision"], body="Which format?"))
        fields(reply, dict(status="WAITING", message_total=2), "request.reply")
        headers = key()
        data = dict(base_revision=reply["revision"], body="Canonical JSONL")
        for _ in range(2):
            ack = user.get(mine + suffix + "/messages", "POST", headers=headers, data=data)
            fields(ack, dict(status="OPEN", message_total=3), "request.retry")
        saved = admin.get(inbox + suffix)
        check(saved["owner"]["id"] == owner and saved["messages"][-1]["body"] == data["body"], "request.read")
        resolved = admin.get(inbox + suffix + "/decision", "POST", headers=key(),
                             data=dict(base_revision=saved["revision"], action="RESOLVE", body="Verified"))
        check(resolved["status"] == user.get(mine + suffix)["status"] == "RESOLVED", "request.resolve")
    with user.run.stage("session_revoke"):
        route = "/api/admin/access/users/" + owner + "/sessions/revoke"
        user.get(route, "POST", status=404)
        before = snapshot(user)
        check(admin.get(route, "POST")["revoked_sessions"] >= 1, "session.revoke")
        user.get(CONVERSATIONS, status=401)
        auth = user.get("/api/auth/login", "POST",
                        data=dict(email="journeys@matrix.invalid", password=user.password))
        fields(auth, dict(authenticated=True, user_id=owner), "session.login")
        check(before == snapshot(user), "session.lost_data")


def skill_roundtrip(user, admin):
    fields_in = dict(category="EXPORT_CONTEXT", locale="en", name="Fixture")
    source = b"---\nname: demo\ndescription: Example instructions.\n---\nRead references/help.md"
    package = BytesIO()
    with ZipFile(package, "w") as archive:
        archive.writestr("demo/SKILL.md", source)
        archive.writestr("demo/references/help.md", b"Synthetic reference")

    def upload(client, path):
        headers, stream = multipart("file", "demo.zip", package.getvalue(), "application/zip", **fields_in)
        record = client.get(path, "POST", headers=headers, stream=stream, status=201)
        return str(uid(record["id"]))

    base = "/api/admin/system-skills"
    rejected = admin.get(base, "POST", data=dict(**fields_in, content="Example"), status=422)
    check("/system-skills/bundle" in rejected["detail"], "skill.bundle_required")
    sid = upload(admin, base + "/bundle")
    path = base + "/" + sid
    user.get(path, status=404)
    fields(admin.get(path), dict(id=sid, bundle_revision=1), "skill.read")
    revision = one(admin.get(path + "/revisions"), "skill.revisions")
    fields(revision, dict(revision=1, is_current=True), "skill.revision")
    check(raw(user, "/api/skills/system/" + sid + "/content") == source, "skill.source")
    personal = upload(user, "/api/skills")
    member = f"/api/skills/{personal}/revisions/1/member?path=references%2Fhelp.md"
    check(raw(user, member) == b"Synthetic reference", "skill.member")
    admin.get(member, status=404)


def mail_recovery(user, admin, *, transport_configured):
    # The disconnected stack has no transport. The local failure fixture
    # configures the API only, so a worker can report delivery unavailable.
    request = user.get("/api/me/requests", "POST", headers=key(), status=201,
                       data=dict(kind="ISSUE", title="Delivery", body="Fixture", notify_replies=True))
    path = "/api/admin/requests/" + str(uid(request["id"]))
    admin.get(path + "/messages", "POST", headers=key(),
              data=dict(base_revision=request["revision"], body="Synthetic reply", notify=True))

    def unavailable():
        deadline = time.monotonic() + 30
        while True:
            detail = admin.get(path, timeout=10)
            check(detail["mail_available"] is transport_configured, "mail.configuration")
            row = detail["messages"][-1]
            if row["mail_state"] == "UNAVAILABLE":
                check(row["can_retry_mail"] is transport_configured, "mail.retry_action")
                return str(uid(row["id"]))
            check(row["mail_state"] == "QUEUED", "mail.unexpected_state")
            check(time.monotonic() < deadline, "mail.stalled")
            time.sleep(0.25)

    mid = unavailable()
    retry = f"{path}/messages/{mid}/retry-mail"
    headers = key()
    user.get(retry, "POST", headers=headers, status=404)
    if not transport_configured:
        before = admin.get(path)["messages"]
        check(len(before) == 2 and before[-1]["notification_attempts"] == 0, "mail.attempt")
        rejection = admin.get(retry, "POST", headers=headers, status=503)
        check(error_code(rejection) == "MAIL_UNAVAILABLE", "mail.disabled")
        check(admin.get(path)["messages"] == before, "mail.changed")
        return
    for expected in ("QUEUED", "UNAVAILABLE"):
        updated = admin.get(retry, "POST", headers=headers)["messages"]
        check(len(updated) == 2, "mail.duplicate_message")
        fields(updated[-1], dict(id=mid, mail_state=expected), "mail.state")
        if expected == "QUEUED":
            check(unavailable() == mid, "mail.wrong_reply")


def management(user, admin, cid):
    with user.run.stage("context_preset"):
        route = "/api/preferences/context-quick-preset"
        value = {"preset_id": None}
        check(user.get(route, "PUT", data=value) == user.get(route) == value, "preset.clear")
    with user.run.stage("disabled_services"):
        # Observe the actual disabled deployment, with no host or SMTP doubles.
        route = "/api/admin/core-backup"
        user.get(route, "POST", status=404)
        check(admin.get(route) == {"state": "disabled"}, "backup.unexpected_configuration")
        admin.get(route, "POST", status=409)
        user.get("/api/admin/updates", status=404)
        fields(admin.get("/api/admin/updates", status=503), dict(detail="UPDATER_UNAVAILABLE"), "updater")
        public = Probe(user.run, None)
        for address in ("journeys", "unknown"):
            public.get("/api/auth/password-reset/request", "POST",
                       data=dict(email=address + "@matrix.invalid"), status=404)
    with user.run.stage("retired_contracts"):
        for suffix in ("", "/obsolete"):
            for method in ("GET", "POST", "PUT", "DELETE"):
                route = f"{CONVERSATIONS}/{cid}/continuation/candidates" + suffix
                response = user.get(route, method, status=410)
                fields(response["detail"], dict(code="CONTEXT_CANDIDATE_FLOW_RETIRED"), "retired")
                admin.get(route, method, status=404)
    with user.run.stage("skill_roundtrip"):
        skill_roundtrip(user, admin)
    with user.run.stage("mail_recovery"):
        mail_recovery(user, admin, transport_configured=False)


def exercise(admin, result):
    result["profile"] = "core_operations"
    user, owner = accounts(admin)
    # Keep the archive small and the ownership map unambiguous.
    with admin.run.stage("admin_conversation"):
        create(admin, "Admin only", ["Private admin question", "Private admin response"])
    ids, pid = extension(user, owner)
    check_readers(user, admin, owner, ids, pid)
    batch_export(user, admin, ids)
    single_export(user, ids)
    original = reader_state(user, admin, ids[0])
    archive(user, user, owner, original, system=False)
    archive(admin, user, owner, original, system=True)
    mutations(user)
    append_races(user, admin)
    imports(user)
    account_actions(user, admin, owner)
    management(user, admin, ids[0])
