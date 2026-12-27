"""Small, deterministic, end-to-end journeys for the isolated capacity stack.

Only the synthetic gateway is reachable. Identifiers, bodies, credentials and
archive bytes stay in memory on the test client and never enter the report.
"""

import base64
from collections import Counter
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

from probe import Probe, delta, error_code, tag
from truth import Reject, check, fields, one, uid

CONVERSATIONS = "/api/conversations"
EXT = "/api/extension/v1"
CLIENT = "a" * 32
CAPACITY = 8 * 1024**3


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key():
    return {"Idempotency-Key": str(uuid4())}


def multipart(name, filename, data, content_type, **params):
    boundary = secrets.token_hex(16)
    body = []
    for field, value in params.items():
        body.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n'
                     f'\r\n{value}\r\n').encode())
    body.extend([(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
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
        code = error_code(row) or tag(row.get("error_message"))
        client.run.log("operation_poll", state=state, phase_name=phase,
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
            client.get(route + "/commit", "POST", status=202, data={"project_id": None})
            result = wait(client, route + "/status")
            fields(result, dict(conversation_count=1, message_count=len(expected)), "import")
            fields(client.get(route), dict(status="committed", conversation_ids=result["conversation_ids"]),
                   "import.reopen")
            cid = str(uid(one(result["conversation_ids"], "import.count")))
            window(client, cid, expected)
        with client.run.stage("cleanup_" + label):
            verify_cleanup(client, route, [cid])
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


def pair(user, owner):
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
    project = user.get("/api/extension-devices/import-project", "POST", data=dict(
        device_id=grant["device_id"], expected_user_id=owner, name="Synthetic extension"))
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


def archive(client, user, owner, *, system):
    stage = client.run.stage
    name = "system" if system else "personal"
    base = "/api/" + ("system" if system else "me") + "/archive"
    with stage(name + "_export"):
        before = snapshot(user)
        if system:
            root_before = snapshot(client)
        receipt = client.get(base + "/exports", "POST", status=202, headers=key(), data=dict(include_archived=True))
        exported = job(client, receipt)
        blob = raw(client, exported["download_url"])
        expected = {**before, **root_before} if system else before
        credentials = {value.encode() for account in (client, user)
                       for value in (account.password, account.session.partition("=")[2]) if value}
        verify_archive(blob, name, expected, credentials)
        client.run.log("archive", byte_size=len(blob), sha256=digest(blob))
    with stage(name + "_preview"):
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
            fields(page, dict(total=2, unresolved=1), "archive.accounts")
            source = one([r for r in page["items"] if r["decision"] == "UNSET"], "archive.unresolved")
            check(source["role"] == "USER", "archive.source")
            client.get(mapping + "/" + source["source_key"], "PATCH", data=dict(
                decision="EXISTING", target_user_id=owner, base_revision=page["revision"]))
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
        count = len(before) + (len(root_before) if system else 0)
        check(restored["counts"]["conversations"] == count, "archive.count")
        verify_copies(before, snapshot(user))
        if system:
            verify_copies(root_before, snapshot(client))
        check(client.get("/api/tasks/" + pid)["result"]["artifact_available"] is False, "archive.cleanup")
        client.run.log("verified_restore", conversations=count)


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
    archive(user, user, owner, system=False)
    archive(admin, user, owner, system=True)
    mutations(user)
    imports(user)
    account_actions(user, admin, owner)
