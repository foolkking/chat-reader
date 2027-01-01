"""Read-only aggregate evidence before removing a mixed run's private database."""
from collections import Counter
import math
import subprocess
import time

from probe import database_client
from truth import check, loads


# Analysis also sets imports.queued_at. Only a confirmed commit lifecycle can
# contribute a second task. Do not attribute ambiguous rows to a failed commit.
QUERY = """
WITH receipts AS (
    SELECT id, owner_user_id, source_profile, status, phase, queued_at, started_at,
           completed_at, attempt_count, next_run_at,
           analysis_summary->>'extension_device' IS NOT NULL AS plugin,
           analysis_summary->>'resource_wait' IS NOT NULL AS deferred,
           (status, session_state) IN (
        ('queued', 'READY'), ('processing', 'IMPORTING'), ('committed', 'COMPLETED')
    ) AS is_commit
    FROM imports WHERE queued_at IS NOT NULL
), tasks AS (
    SELECT CASE
        WHEN j.job_type = 'adaptive_import_analysis' THEN
            CASE WHEN i.plugin
                 THEN 'plugin_analysis' ELSE 'analysis' END
        WHEN j.job_type = 'conversation_derived_rebuild' THEN 'rebuild'
        WHEN j.job_type = 'offline_package' THEN 'offline'
        WHEN j.job_type = 'content_noise_scan' AND j.payload->>'parent_task_id' IS NOT NULL
             THEN 'automatic_scan'
        ELSE 'other_job' END AS kind,
        j.status, j.phase, j.queued_at, j.started_at, j.completed_at, j.attempt_count,
        j.next_run_at, j.result->>'resource_wait' IS NOT NULL AS deferred
    FROM background_jobs j
    LEFT JOIN receipts i ON j.job_type = 'adaptive_import_analysis'
        AND j.owner_user_id = i.owner_user_id AND j.payload->>'import_id' = i.id::text
    UNION ALL
    SELECT CASE
        WHEN source_profile = 'native_conversation_append_v1' THEN 'append'
        WHEN plugin THEN 'plugin_commit'
        WHEN source_profile = 'chatgpt_exporter_json' THEN 'ordinary'
        ELSE 'other_commit' END,
        status, phase, queued_at, started_at, completed_at, attempt_count,
        next_run_at, deferred
    FROM receipts WHERE is_commit
), states AS (
    SELECT *, CASE
        WHEN status = 'queued' AND phase = 'waiting_resources' THEN 'resource_wait'
        WHEN status = 'queued' AND phase = 'queued' AND attempt_count = 0
             AND started_at IS NULL AND next_run_at IS NULL AND NOT deferred THEN 'unclaimed'
        WHEN status IN ('queued','processing','committed','completed','failed','paused','cancelled')
             THEN status ELSE 'other' END AS state
    FROM tasks
), totals AS (
    SELECT kind, state, count(*) AS tasks, count(started_at) AS started,
        count(*) FILTER (WHERE attempt_count > 1 OR (status = 'queued' AND attempt_count > 0)
                         OR deferred OR state = 'resource_wait') AS retried_or_deferred,
        round(max(extract(epoch FROM statement_timestamp() - queued_at))
              FILTER (WHERE state = 'unclaimed'), 3) AS oldest_unclaimed_s,
        round(max(extract(epoch FROM started_at - queued_at)), 3) AS max_queue_s,
        round(max(extract(epoch FROM completed_at - started_at)), 3) AS max_execution_s,
        round(max(extract(epoch FROM statement_timestamp() - started_at))
              FILTER (WHERE state = 'processing' AND completed_at IS NULL), 3) AS longest_running_s
    FROM states GROUP BY kind, state
)
SELECT json_build_object(
    'unconfirmed_imports', (SELECT count(*) FROM receipts WHERE NOT is_commit),
    'groups', coalesce((SELECT json_agg(t ORDER BY kind, state) FROM totals t), '[]'::json)
)
"""

KINDS = {"plugin_analysis", "analysis", "rebuild", "offline", "automatic_scan", "other_job",
         "append", "plugin_commit", "ordinary", "other_commit"}
STATES = {"resource_wait", "unclaimed", "queued", "processing", "committed",
          "completed", "failed", "paused", "cancelled", "other"}
COUNTS = {"tasks", "started", "retried_or_deferred"}
SECONDS = {"oldest_unclaimed_s", "max_queue_s", "max_execution_s", "longest_running_s"}


def snapshot(work):
    start = time.monotonic()
    cmd, env = database_client(work)
    data = loads(subprocess.check_output(
        [*cmd, "-c", "BEGIN READ ONLY", "-c", "SET LOCAL statement_timeout='2s'",
         "-c", QUERY, "-c", "COMMIT"], env=env, stderr=subprocess.DEVNULL, timeout=8,
    ))
    check(isinstance(data, dict) and data.keys() == {"unconfirmed_imports", "groups"}
          and type(data["unconfirmed_imports"]) is int and data["unconfirmed_imports"] >= 0
          and isinstance(data["groups"], list), "queue.shape")
    seen = set()
    for row in data["groups"]:
        check(isinstance(row, dict) and row.keys() == COUNTS | SECONDS | {"kind", "state"}
              and row["kind"] in KINDS and row["state"] in STATES, "queue.group")
        key = row["kind"], row["state"]
        check(key not in seen and all(type(row[k]) is int and 0 <= row[k] <= row["tasks"] for k in COUNTS)
              and row["tasks"] > 0, "queue.count")
        seen.add(key)
        check(all(row[k] is None or (type(row[k]) in (int, float) and math.isfinite(row[k]) and row[k] >= 0)
                  for k in SECONDS), "queue.time")
    return dict(data, sample_s=round(time.monotonic() - start, 5))


def drain(run, result):
    """Measure the tail *after* every client journey and readback succeeded."""
    evidence = result["queue_drain"] = {"samples": 0, "longest_without_completion_s": 0}
    last_progress = time.monotonic()
    previous = finished = Counter()
    while True:
        run.guard()
        current = snapshot(run.work)
        now = time.monotonic()
        evidence["samples"] += 1
        evidence.setdefault("initial", current)
        evidence["last"] = current
        gap = now - last_progress
        evidence["longest_without_completion_s"] = max(
            evidence["longest_without_completion_s"], round(gap, 4))
        check(not current["unconfirmed_imports"], "drain.unconfirmed")
        totals, done = Counter(), Counter()
        for group in current["groups"]:
            check(not group["retried_or_deferred"], "drain.retried")
            state, kind, count = group["state"], group["kind"], group["tasks"]
            totals[kind] += count
            if state in ("committed", "completed"):
                done[kind] += count
            else:
                check(state in ("processing", "unclaimed", "queued"), "drain.failed")
        # With the browsers finished, every actor has rotated through each role.
        # No disappearing or re-opened receipt may stand in for a completion.
        check(all(done[k] == result["target_users"] for k in (
            "append", "offline", "ordinary", "plugin_analysis", "plugin_commit", "rebuild",
        )), "drain.foreground")
        check(previous <= totals and finished <= done, "drain.disappeared")
        check(gap < 60, "drain.stalled")
        if done == totals:
            return
        if done != finished:
            last_progress = now
        previous, finished = totals, done
        time.sleep(1)
