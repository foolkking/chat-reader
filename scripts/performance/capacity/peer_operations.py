"""Five private accounts rotate through different jobs on one isolated stack.

Keep this separate from both the simultaneous login burst and the timed
single-user workload. Only aggregate timings and fixed labels enter reports.
"""
import json
import time
from uuid import uuid4

from operations import (CAPACITY, CONVERSATIONS, EXT, create, digest, fields, key, multipart,
                        one, pair, raw, reader_zip, uid, verify_cleanup, wait, window)
from run_users import Participant, Scenario, TARGETS
from truth import check


PAYLOAD = b"same,bytes\n"


def prepare(user, scenario):
    user.setup(scenario)
    user.original = user.bodies.copy()
    user.suffix = [user.marker + " more", user.marker + " done"]
    user.source = create(user.client, "Source", user.suffix)
    user.target = create(user.client, "Target", user.original)
    user.device, user.headers, user.project = pair(user.client, user.owner)


def edit(user, scenario):
    client = user.client
    message = window(client, user.cid, user.original)[1]
    previous = message["current_version"]["id"]
    text = user.marker + " revised"
    data = dict(base_version_id=previous, display_text=text)
    url = "/api/messages/" + user.ids[1]
    changed = client.get(url, "PATCH", data=data)
    fields(changed, dict(previous_version_id=previous, version_number=2), "peer.edit")
    client.get(url, "PATCH", status=409, data={**data, "display_text": "obsolete"})
    wait(client, "/api/tasks/" + str(uid(changed["derived_job_id"])))
    user.bodies[1] = text
    window(client, user.cid, user.bodies)


def append(user, scenario):
    client = user.client
    user.append_url = append_pair(user, user.source)
    window(client, user.target, user.original + user.suffix)


def append_pair(user, source):
    client = user.client
    route = f"{CONVERSATIONS}/{user.target}/append-imports/from-conversation"
    first = client.get(route, "POST", status=201, headers=key(), data=dict(source=source))
    base = "/api/append-imports/" + str(uid(first["id"]))
    selection = dict(target=user.target, edition=client.get(base)["edition"], volume=0, indexes=[0, 1])
    review = client.get(base + "/review", "POST", data=selection)
    fields(review, dict(add=2, skip=0), "peer.append_review")
    payload = dict(**selection, receipt=review["receipt"])
    client.get(base + "/confirm", "POST", status=202, data=payload)
    fields(wait(client, base)["result"], dict(added=2), "peer.append")
    replay = client.get(base + "/confirm", "POST", data=payload)
    fields(replay["result"], dict(added=2), "peer.replay")
    return base


def ordinary(user, scenario):
    client = user.client
    user.import_text = [user.marker + " 导入", user.marker + " 答复"]
    data = dict(metadata=dict(powered_by="ChatGPT Exporter", title="Same title"), messages=[
        dict(role=role, say=text) for role, text in zip(("Prompt", "Response"), user.import_text)])
    content = json.dumps(data, ensure_ascii=False).encode()
    h, stream = multipart("files", "same.json", content, "application/json")
    preview = client.get("/api/imports/preview", "POST", headers=h, stream=stream)
    check(one(preview["files"], "peer.file")["sha256"] == digest(content), "peer.source_hash")
    user.import_url = route = "/api/imports/" + str(uid(preview["import_id"]))
    client.get(route + "/commit", "POST", status=202, data=dict(project_id=user.project))
    result = wait(client, route + "/status")
    user.imported = str(uid(one(result["conversation_ids"], "peer.imported")))
    window(client, user.imported, user.import_text)
    verify_cleanup(client, route, [user.imported])


def plugin(user, scenario):
    device, headers = user.device, user.headers
    blob, texts, source = reader_zip(user.marker, PAYLOAD)
    h, stream = multipart("files", "same.zip", blob, "application/zip", target_project_id=user.project)
    request_id = str(uuid4())
    receipt = device.get(EXT + "/imports", "POST", status=201, stream=stream,
                         headers={**headers, **h, "Idempotency-Key": request_id})
    user.plugin_url = route = EXT + "/imports/" + str(uid(receipt["id"]))
    review = wait(device, route, headers=headers, review=True)
    fields(review, dict(action="new", messages=2, project_id=user.project), "peer.review")
    device.get(route + "/commit", "POST", headers=headers, status=202, data=dict(receipt=review["receipt"]))
    result = wait(device, route, headers=headers)
    user.captured = str(uid(result["conversation_id"]))
    fields(device.get(EXT + "/requests/" + request_id, headers=headers), dict(id=receipt["id"]), "peer.receipt")
    found = device.get(EXT + "/sources/status", "POST", headers=headers, data=dict(source_id=source))
    check(found["conversation_id"] == user.captured, "peer.source")
    item = one(user.client.get(f"{CONVERSATIONS}/{user.captured}/attachments")["items"], "peer.asset")
    user.asset = str(uid(item["id"]))
    texts[1] = texts[1].replace("assets/report.csv", "cr-asset://" + user.asset)
    user.plugin_text = texts
    messages = window(user.client, user.captured, texts)
    check(one(item["occurrences"], "peer.reference")["message_id"] == messages[1]["id"], "peer.owner")


ROLES = (ordinary, plugin, append, edit, Participant.mixed)


def expected_bytes(user):
    # The old answer remains chargeable as a version. The rejected stale edit
    # and idempotent replay must contribute zero bytes.
    texts = (user.original + [user.bodies[1]] + user.suffix + user.original + user.suffix
             + user.import_text + user.plugin_text)
    return sum(len(s.encode()) for s in texts)


def verify_usage(user, row):
    messages = expected_bytes(user)
    used = messages + len(PAYLOAD)
    fields(row["breakdown"], dict(messages=messages, attachments=len(PAYLOAD)), "peer.usage")
    fields(row, dict(used_bytes=used, limit_bytes=CAPACITY, available_bytes=CAPACITY - used), "peer.total")


def verify(user, scenario):
    client = user.client
    user.session(scenario)
    expected = {user.cid: user.bodies, user.source: user.suffix, user.target: user.original + user.suffix,
                user.imported: user.import_text, user.captured: user.plugin_text}
    check(len(expected) == 5 and {c["id"] for c in client.get(CONVERSATIONS)} == set(expected), "peer.library")
    for cid, texts in expected.items():
        window(client, cid, texts)
        if cid in (user.imported, user.captured):
            fields(client.get(f"{CONVERSATIONS}/{cid}"), dict(project_id=user.project), "peer.project")
    check(raw(client, f"/api/attachments/{user.asset}/content") == PAYLOAD, "peer.bytes")
    verify_usage(user, client.get("/api/me/storage"))
    other = scenario.users[(user.index + 1) % len(scenario.users)]
    for url in (other.append_url, other.import_url, f"/api/attachments/{other.asset}/content",
                f"{CONVERSATIONS}/{other.captured}/exports/markdown"):
        raw(client, url, status=404)
    raw(user.device, other.plugin_url, headers=user.headers, status=404)


def set_limit(admin, user, revision, value):
    path = f"/api/admin/users/{user.owner}/limit-overrides"
    data = dict(base_revision=revision, limits=dict(storage_bytes=value), reason="Synthetic peer boundary")
    updated = admin.get(path, "PUT", data=data, headers=key())
    current = admin.get(path)["storage"]
    used = user.client.get("/api/me/storage?limit=0")
    for row in (updated["storage"], current):
        fields(row, {k: used[k] for k in ("used_bytes", "available_bytes", "limit_bytes")}, "peer.admin_usage")
    check(used["limit_bytes"] == (CAPACITY if value is None else value), "peer.override")


def at_limit(user, scenario):
    # Existing use plus 3 bytes of space. Exercise Q+1, Q-1 and Q in turn
    # with identical inputs for every account. A failed write must roll back.
    client = user.client
    used = expected_bytes(user) + len(PAYLOAD)
    fields(client.get("/api/me/storage"), dict(used_bytes=used, available_bytes=3), "peer.before")
    failure = create(client, "Too much", ["文", "a"], status=409)
    fields(failure["detail"], dict(code="ACCOUNT_STORAGE_EXCEEDED", added_bytes=4,
                                   used_bytes=used, shortage_bytes=1), "peer.reject")
    check(len(client.get(CONVERSATIONS)) == 5, "peer.rejected_published")
    below = create(client, "Below", ["a", "a"])
    fields(client.get("/api/me/storage"), dict(used_bytes=used + 2, available_bytes=1), "peer.below")
    raw(client, f"{CONVERSATIONS}/{below}", "DELETE", status=204)
    fields(client.get("/api/me/storage"), dict(used_bytes=used, available_bytes=3), "peer.reset")
    user.small = create(client, "Exact", ["a", "bb"])
    fields(client.get("/api/me/storage"), dict(used_bytes=used + 3, available_bytes=0), "peer.exact")


def over_limit(user, scenario):
    client = user.client
    used = expected_bytes(user) + len(PAYLOAD) + 3
    fields(client.get("/api/me/storage"), dict(used_bytes=used, available_bytes=0), "peer.lowered")
    window(client, user.captured, user.plugin_text)
    exported = raw(client, user.route + "/exports/markdown")
    check(all(body.encode() in exported for body in user.bodies), "peer.export")
    device = EXT + "/conversations/" + user.captured
    raw(user.device, device + "/pin", "PATCH", status=204, headers=user.headers, data=dict(is_pinned=True))
    name = user.marker + ".csv"
    raw(user.device, device + "/files/" + user.asset, "PATCH", status=204,
        headers=user.headers, data=dict(display_name=name))
    item = one(client.get(f"{CONVERSATIONS}/{user.captured}/attachments")["items"], "peer.renamed")
    fields(item, dict(display_name=name, id=user.asset), "peer.renamed")
    path = f"/api/attachments/{user.asset}/content"
    with client.request(path, "HEAD", timeout=10) as head:
        check(int(head.getheader("Content-Length")) == len(PAYLOAD) and not head.read(), "peer.head")
    check(raw(client, path) == PAYLOAD, "peer.renamed_bytes")
    fields(client.get("/api/me/storage"), dict(used_bytes=used), "peer.no_growth")
    fields(create(client, "Rejected", ["z", "z"], status=409)["detail"],
           dict(code="ACCOUNT_STORAGE_EXCEEDED", used_bytes=used, added_bytes=2, shortage_bytes=3), "peer.over")
    raw(client, f"{CONVERSATIONS}/{user.small}", "DELETE", status=204)
    fields(client.get("/api/me/storage"), dict(used_bytes=used - 3, available_bytes=2), "peer.released")
    raw(user.device, EXT + "/device", "DELETE", headers=user.headers, status=204)
    raw(user.device, EXT + "/catalog", headers=user.headers, status=401)
    user.session(scenario)


def reuse_asset(user, scenario):
    client = user.client
    append_pair(user, user.captured)
    item = one(client.get(f"{CONVERSATIONS}/{user.target}/attachments")["items"], "peer.append_asset")
    user.copy = str(uid(item["id"]))
    check(user.copy != user.asset, "peer.attachment_alias")
    copied = [s.replace(user.asset, user.copy) for s in user.plugin_text]
    rows = window(client, user.target, user.original + user.suffix + copied)
    fields(one(item["occurrences"], "peer.append_reference"), dict(message_id=rows[-1]["id"]), "peer.ref")
    check(raw(client, f"/api/attachments/{user.copy}/content") == PAYLOAD, "peer.append_bytes")
    extra = sum(len(s.encode()) for s in copied)
    fields(client.get("/api/me/storage")["breakdown"],
           dict(messages=expected_bytes(user) + extra, attachments=len(PAYLOAD)), "peer.reuse")
    raw(client, f"{CONVERSATIONS}/{user.captured}", "DELETE", status=204)
    raw(client, f"/api/attachments/{user.asset}/content", status=404)
    check(raw(client, f"/api/attachments/{user.copy}/content") == PAYLOAD, "peer.remaining")
    verify_usage(user, client.get("/api/me/storage"))


def release_asset(user):
    raw(user.client, f"{CONVERSATIONS}/{user.target}", "DELETE", status=204)
    raw(user.client, f"/api/attachments/{user.copy}/content", status=404)
    fields(user.client.get("/api/me/storage")["breakdown"], dict(attachments=0), "peer.last_reference")


def rotate(user, scenario, index):
    role = ROLES[(user.index + index) % len(ROLES)]
    user.failed_operation = role.__name__
    start = time.monotonic()
    role(user, scenario)
    scenario.observe(role.__name__, user.index, time.monotonic() - start)


def configure(admin):
    with admin.run.stage("peer_admin"):
        row = admin.get("/api/auth/login", "POST", data=dict(email="matrix@matrix.invalid", password=admin.password))
        fields(row, dict(authenticated=True, role="ADMIN"), "peer.admin")
        admin.get("/api/admin/access/registration", "PUT", data=dict(
            mode="OPEN", require_admin_approval=False, email_verification_enabled=False, password_reset_enabled=True))
        limits = dict(storage_quota_enabled=True, maximum_storage_bytes=CAPACITY)
        fields(admin.get("/api/admin/features", "PUT", data=limits), limits, "peer.limits")


def exercise(admin, result):
    run = admin.run
    users = [Participant(run, i) for i in range(len(ROLES))]
    result.update(profile="peer_operations", peer_accounts=len(users), peer_scenarios={})
    configure(admin)

    def perform(name, operation, *, ramp=False):
        with run.stage(name):
            scenario = Scenario(run, name, users)
            summary = scenario.execute(operation, ramp=ramp)
            # Participant.call counts its own HTTP activity. The operations
            # helpers also use Probe directly, so this would be an undercount.
            del summary["peak_inflight"]
            result["peer_scenarios"][name] = summary
            if scenario.fatal:
                raise scenario.fatal
            check(not summary["first_error"] and summary["outcomes"] == {"completed": len(users)}, "peer.incomplete")

    perform("peer_prepare", prepare, ramp=True)
    for attr in ("owner", "project", "cid"):
        check(len({getattr(u, attr) for u in users}) == len(users), "peer.duplicate")
    for index in range(len(ROLES)):
        perform(f"peer_round_{index}", lambda u, s, i=index: rotate(u, s, i))
    perform("peer_verify", verify)
    perform("peer_relogin", Participant.login)
    perform("peer_reopen", verify)
    for revision, (label, adjustment, operation) in enumerate((
        ("peer_boundary", 3, at_limit), ("peer_excess", 2, over_limit),
    )):
        with run.stage(label + "_policy"):
            for user in users:
                set_limit(admin, user, revision, expected_bytes(user) + len(PAYLOAD) + adjustment)
        perform(label, operation)
    with run.stage("peer_inherit"):
        for user in users:
            set_limit(admin, user, 2, None)
    perform("peer_reuse", reuse_asset)
    with run.stage("peer_release"):
        # Explicitly separate the first and last owner's final deletion.
        for user in users[:-1]:
            release_asset(user)
        survivor = users[-1]
        check(raw(survivor.client, f"/api/attachments/{survivor.copy}/content") == PAYLOAD, "peer.survivor")
        verify_usage(survivor, survivor.client.get("/api/me/storage"))
        release_asset(survivor)


def _reopen(user, scenario):
    user.admission(scenario)
    verify(user, scenario)
    raw(user.device, EXT + "/device", "DELETE", headers=user.headers, status=204)
    raw(user.device, EXT + "/catalog", headers=user.headers, status=401)


def exercise_cohorts(admin, result):
    """Grow one shared instance to the full population, five writers at a time.

    Complete each wave before provisioning the next. Each account keeps its
    conversations on the server. Revisit the earliest users after the last wave
    to catch cross-wave object, ownership and indexing regressions.
    """
    run = admin.run
    target, width = TARGETS[run.tier], len(ROLES)
    check(target >= width and target % width == 0, "cohort.size")
    result.update(profile="cohorts", target_users=target, wave_size=width, verified_users=0,
                  completed_waves=0, role_counts={r.__name__: 0 for r in ROLES})
    configure(admin)
    owners, projects, conversations = set(), set(), set()
    first = None

    def perform(users, name, operation, *, ramp=False):
        run.guard()
        scenario = Scenario(run, name, users)
        summary = scenario.execute(operation, ramp=ramp)
        del summary["peak_inflight"]  # direct Probe calls are not counted
        run.log("wave_operation", offset=users[0].index, operation=name, **summary)
        if scenario.fatal:
            raise scenario.fatal
        check(not summary["first_error"] and summary["outcomes"] == {"completed": width}, "cohort.incomplete")
        return summary

    with run.stage("cohort_writes"):
        for start in range(0, target, width):
            users = [Participant(run, i) for i in range(start, start + width)]
            if first is None:
                first = users
            perform(users, "prepare", prepare, ramp=True)
            for user in users:
                owners.add(user.owner)
                projects.add(user.project)
                conversations.update((user.cid, user.source, user.target))
            check(len(owners) == len(projects) == start + width, "cohort.duplicate_owner")
            for index in range(width):
                summary = perform(users, f"round_{index}", lambda u, s, i=index: rotate(u, s, i))
                for label in result["role_counts"]:
                    check(summary["timings"][label]["n"] == 1, "cohort.role")
                    result["role_counts"][label] += 1
            for user in users:
                conversations.update((user.imported, user.captured))
            check(len(conversations) == 5 * (start + width), "cohort.duplicate_conversation")
            perform(users, "reopen", _reopen)
            result["completed_waves"] += 1
            result["verified_users"] += width
            run.log("wave_verified", verified=result["verified_users"])
    with run.stage("cohort_return"):
        check(first is not None and result["verified_users"] == target and
              all(n == target for n in result["role_counts"].values()), "cohort.coverage")
        for early, late in zip(first, users):
            window(early.client, early.captured, early.plugin_text)
            verify_usage(early, early.client.get("/api/me/storage"))
            check(raw(early.client, f"/api/attachments/{early.asset}/content") == PAYLOAD, "cohort.bytes")
            if early is not late:
                raw(early.client, f"/api/attachments/{late.asset}/content", status=404)
                raw(late.client, early.route, status=404)
        perform(first, "return", Participant.mixed)
        result["first_wave_rechecked"] = width
