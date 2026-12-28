import asyncio
import json
from types import SimpleNamespace

import pytest

from api_operations import OperationRecorder, merge


SHA = "a" * 40
ROUTE = "/api/objects/{object_id}"


def recorder():
    return OperationRecorder(object(), {
        ("GET", ROUTE): dict(module="objects", handler="lookup", documented=True),
        ("POST", ROUTE): dict(module="objects", handler="update", documented=True),
    })


def outcome(r, node, result="passed"):
    for stage in ("setup", "call", "teardown"):
        attrs = {"wasxfail": "known"} if result == "xfail" and stage == "call" else {}
        status = result if stage == "teardown" else "passed"
        r.pytest_runtest_logreport(SimpleNamespace(nodeid=node, when=stage, outcome=status, **attrs))


async def request(r, node, *, status=200, end=True, route=ROUTE, disconnect=False):
    async def app(instance, scope, receive, send):
        scope["route"] = SimpleNamespace(path=route)
        await send({"type": "http.response.start", "status": status})
        await asyncio.sleep(0)
        await send({"type": "http.response.body", "body": b"private-data", "more_body": not end})
        if disconnect:
            raise ConnectionError()

    async def send(frame):
        pass

    token = r.current.set(node)
    try:
        await r.wrap(app)(r.app, {"type": "http", "method": "GET", "path": "/private-id"}, None, send)
    finally:
        r.current.reset(token)


def test_operation_recorder_keeps_templates_and_completed_passing_calls_only():
    r = recorder()
    good = "tests/test_example.py::test_one[private-param]"
    outcome(r, good)
    asyncio.run(request(r, None))
    asyncio.run(request(r, good, route="/unmatched-private"))
    asyncio.run(request(r, good, end=False))
    with pytest.raises(ConnectionError):
        asyncio.run(request(r, good, disconnect=True))
    for result in ("failed", "skipped", "xfail", "repeated"):
        if result == "repeated":
            outcome(r, result)
            outcome(r, result)
        else:
            outcome(r, result, result)
        asyncio.run(request(r, result))

    async def parallel():
        await asyncio.gather(request(r, good), request(r, good, status=403), request(r, "no-report"))

    asyncio.run(parallel())
    result = r.report()
    assert len(result) == 2 and "private" not in json.dumps(result)
    row, unused = result
    assert row["statuses"] == {"200": 1, "403": 1}
    assert row["incomplete"] == 2 and row["discarded"] == 5 and len(row["success_us"]) == 1
    assert row["suites"] == ["tests/test_example.py"] and not unused["statuses"]
    linked = r.report(["tests/test_other.py::test_skipped", good])
    assert linked[0]["case_statuses"] == [(1, {"200": 1, "403": 1})]
    assert linked[1]["case_statuses"] == [] and "private" not in json.dumps(linked)


def reports():
    docs = []
    for i in range(1, 5):
        rows = recorder().report()
        rows[0].update(statuses={"200": 1}, success_us=[i])
        docs.append(dict(source_sha=SHA, run_id="42", run_attempt="2", shard=i, operations=rows))
    return docs


def test_merges_same_run_only_with_nearest_rank_and_separate_denials():
    docs = reports()
    result = merge(docs, SHA, "42", "2")
    assert result["counts"] == {"success_observed": 1, "unobserved": 1}
    get = result["operations"][0]
    assert (get["success_count"], get["p50_us"], get["p95_us"]) == (4, 2, 4)
    docs[3]["operations"][1]["statuses"] = {"403": 2, "410": 1}
    assert merge(docs, SHA, "42", "2")["operations"][1]["outcome"] == "other_status_only"


@pytest.mark.parametrize("change", [
    lambda docs: docs.pop(),
    lambda docs: docs[0].update(source_sha="b" * 40),
    lambda docs: docs[0].update(run_attempt="1"),
    lambda docs: docs[0].update(run_id="12"),
    lambda docs: docs[0].update(shard=4),
    lambda docs: docs[0]["operations"].pop(),
    lambda docs: docs[0]["operations"].extend(docs[1]["operations"]),
    lambda docs: docs[0]["operations"][0].update(success_us=[]),
    lambda docs: docs[0]["operations"][0].update(success_us=[-1]),
])
def test_operation_merge_rejects_drift(change):
    docs = reports()
    change(docs)
    with pytest.raises(ValueError):
        merge(docs, SHA, "42", "2")
