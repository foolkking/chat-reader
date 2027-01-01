import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, object_session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models.background_job import BackgroundJob
from app.models.import_record import ImportRecord
from app.models.task_execution_control import TaskExecutionControl
from app.services.execution_control import execution_fields, request_stop
from app.services.worker_maintenance import bound_worker_transaction
from app.schemas.task import BackgroundTaskRead, OfflineDownloadTarget, TaskCancellationRequest
from app.services.adaptive_import.contracts import AdaptiveImportError
from app.services.editing.errors import MessageEditError
from app.services.background_jobs import (
    ACTIVE_JOB_STATUSES,
    request_background_job_cancellation,
    retry_background_job,
    supports_job_cancellation,
)
from app.services.import_queue import ACTIVE_IMPORT_STATUSES, retry_import_manually
from app.services.import_results import committed_import_results, conversation_ids_for_import, primary_filename
from app.services.task_retention import TERMINAL_IMPORT_STATUSES, TERMINAL_JOB_STATUSES, terminal_result_cutoff
from app.services.task_errors import ARCHIVE_FAILURE_MESSAGE, public_import_failure, public_task_error
from app.services.ownership import OwnershipScope, get_owned, ownership_scope_from_request
from app.services.adaptive_import.source_cleanup import KEY as SOURCE_CLEANUP_KEY, UNFINISHED, public_receipt
from app.services.adaptive_import.reentry import (
    recovery_mode, require_ordinary_commit, require_standard, retain_stopped_commit, verify_retained_commit,
)

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


def _is_receiving_extension(record: ImportRecord) -> bool:
    transfer = (record.analysis_summary or {}).get("extension_transfer")
    return bool(record.phase == "receiving" and record.session_state == "COLLECTING"
                and record.status == "analyzing" and isinstance(transfer, dict) and not transfer.get("accepted"))


def _job_cancellable(job, *, supervised=False):
    return job.status in ACTIVE_JOB_STATUSES and supports_job_cancellation(job, supervised=supervised)


@router.get("/active", response_model=list[BackgroundTaskRead])
def list_active_tasks(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> list[BackgroundTaskRead]:
    bound_worker_transaction(db)
    cutoff = terminal_result_cutoff(settings.task_terminal_result_retention_seconds)
    # A cancelled import is not active work, but its explicitly requested file
    # cleanup can remain unfinished beyond the terminal notification window.
    pending_source_cleanup = db.query(ImportRecord).filter(
        ownership_scope.predicate(ImportRecord),
        ImportRecord.status.in_(("canceled", "cancelled")), ImportRecord.session_state == "CANCELED",
        ImportRecord.committed_at.is_(None), ImportRecord.conversation_id.is_(None),
        ImportRecord.analysis_summary[SOURCE_CLEANUP_KEY]["version"].as_integer() == 1,
        ImportRecord.analysis_summary[SOURCE_CLEANUP_KEY]["state"].as_string().in_(UNFINISHED),
    ).order_by(ImportRecord.updated_at.asc(), ImportRecord.id.asc()).limit(20).all()
    replaced_analysis_ids = []
    for record in pending_source_cleanup:
        try:
            replaced_analysis_ids.append(uuid.UUID(str((record.analysis_summary or {}).get("analysis_task_id"))))
        except (ValueError, TypeError, AttributeError):
            pass
    active_imports = (
        db.query(ImportRecord)
        .filter(
            ownership_scope.predicate(ImportRecord),
            ImportRecord.status.in_(ACTIVE_IMPORT_STATUSES) | (
                (ImportRecord.status == "analyzing") & (ImportRecord.phase == "receiving")
                & (ImportRecord.session_state == "COLLECTING")
                & ImportRecord.analysis_summary["extension_device"].as_string().is_not(None)),
        )
        .order_by(ImportRecord.queued_at.asc(), ImportRecord.created_at.asc())
        .limit(20)
        .all()
    )
    recent_imports = (
        db.query(ImportRecord)
        .filter(
            ownership_scope.predicate(ImportRecord),
            ImportRecord.status.in_(TERMINAL_IMPORT_STATUSES),
            ImportRecord.phase != "analysis_failed",
            ImportRecord.completed_at.is_not(None),
            ImportRecord.completed_at >= cutoff,
            ImportRecord.id.not_in([record.id for record in pending_source_cleanup]),
        )
        .order_by(ImportRecord.completed_at.desc())
        .limit(max(0, 20 - len(active_imports)))
        .all()
    )
    active_jobs = (
        db.query(BackgroundJob)
        .filter(
            ownership_scope.predicate(BackgroundJob),
            BackgroundJob.status.in_(ACTIVE_JOB_STATUSES),
            BackgroundJob.job_type != "support_notification",
        )
        .order_by(BackgroundJob.queued_at.asc(), BackgroundJob.created_at.asc())
        .limit(20)
        .all()
    )
    # Canonical deletion is terminal, but unreleased file cleanup is still work.
    # Keep a separate bounded window so these rows cannot starve active jobs.
    pending_cleanup_jobs = db.query(BackgroundJob).filter(
        ownership_scope.predicate(BackgroundJob),
        BackgroundJob.job_type == "user_account_delete",
        BackgroundJob.status == "committed",
        BackgroundJob.result["asset_cleanup_pending"].as_integer() > 0,
    ).order_by(BackgroundJob.completed_at.asc(), BackgroundJob.id.asc()).limit(20).all()
    recent_jobs = (
        db.query(BackgroundJob)
        .filter(
            ownership_scope.predicate(BackgroundJob),
            BackgroundJob.status.in_(TERMINAL_JOB_STATUSES),
            BackgroundJob.job_type != "support_notification",
            BackgroundJob.completed_at.is_not(None),
            BackgroundJob.completed_at >= cutoff,
            BackgroundJob.id.not_in([job.id for job in pending_cleanup_jobs]),
            BackgroundJob.id.not_in(replaced_analysis_ids),
        )
        .order_by(BackgroundJob.completed_at.desc())
        .limit(max(0, 20 - len(active_jobs)))
        .all()
    )
    modes, consumed = _analysis_context(db, [*active_jobs, *recent_jobs])
    results = committed_import_results(db, recent_imports)
    active_tasks = [_import_task(record, db) for record in active_imports] + [
        _job_task(job, modes=modes) for job in active_jobs]
    # Reviewing a completed analysis is useful only until its import commits.
    # Preserve the individual job receipt for in-flight clients.
    terminal_tasks = [
        _import_task(record, db, results=results) for record in [*recent_imports, *pending_source_cleanup]
    ] + [
        _job_task(job, modes=modes) for job in [*pending_cleanup_jobs, *recent_jobs]
        if job.id not in consumed
    ]
    ordered = sorted(active_tasks, key=_active_task_sort_key) + sorted(terminal_tasks, key=_terminal_task_sort_key, reverse=True)
    # A worker can finish between these bounded READ COMMITTED queries. A row
    # seen as active can then also enter the terminal window; expose one task,
    # keeping its position and the latest projection rather than a duplicate.
    return list({task.job_id: task for task in ordered}.values())


def _active_task_sort_key(task: BackgroundTaskRead):
    return task.queued_at or task.started_at or task.completed_at


def _terminal_task_sort_key(task: BackgroundTaskRead):
    return task.completed_at or task.started_at or task.queued_at


@router.get("/{job_id}", response_model=BackgroundTaskRead)
def get_task(
    job_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> BackgroundTaskRead:
    bound_worker_transaction(db)
    job = get_owned(db, BackgroundJob, job_id, ownership_scope)
    if job is not None:
        if job.job_type == "support_notification":
            raise HTTPException(404, detail="Task not found.")
        request.state.queued_poll = job.phase == "queued" and job.status == "queued"
        return _job_task(job)
    record = get_owned(db, ImportRecord, job_id, ownership_scope)
    if record is not None:
        request.state.queued_poll = record.phase == "queued" and record.status == "queued"
        return _import_task(record, db)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")


@router.post("/{job_id}/retry", response_model=BackgroundTaskRead)
def retry_task(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
) -> BackgroundTaskRead:
    bound_worker_transaction(db)
    owned = get_owned(db, BackgroundJob, job_id, ownership_scope) or get_owned(db, ImportRecord, job_id, ownership_scope)
    if isinstance(owned, BackgroundJob) and owned.job_type == "support_notification":
        raise HTTPException(404, detail="Task not found.")
    if owned is not None:
        control = db.query(TaskExecutionControl).filter_by(task_id=job_id, finished_at=None).one_or_none()
        if control and control.task_id == job_id and control.finished_at is None:
            raise HTTPException(409, detail={"code": "TASK_EXECUTION_STOPPING", "message": "The previous execution has not released its slot yet."})
    job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id, ownership_scope.predicate(BackgroundJob)).with_for_update().populate_existing().one_or_none()
    if job is not None:
        if job.job_type == "support_notification":
            raise HTTPException(404, detail="Task not found.")
        if job.job_type == 'context_validation':
            raise HTTPException(410, detail={'code': 'CONTEXT_VALIDATION_RETIRED', 'next_action': 'update_files'})
        try:
            retry_background_job(job)
        except MessageEditError as exc:
            db.rollback()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        db.commit()
        return _job_task(job)
    record = get_owned(db, ImportRecord, job_id, ownership_scope)
    if record is not None:
        db.refresh(record, with_for_update=True)
        receipt = public_receipt(record)
        reason = record.analysis_summary[SOURCE_CLEANUP_KEY].get("reason", "abandoned") if receipt else None
        if reason in {"draft_expired", "expired"}:
            # Only explicit abandonment may retry deletion of the originals.
            # A draft-only cleanup must leave them available for a rebuild.
            raise HTTPException(409, detail={"code": "IMPORT_SOURCE_EXPIRED"})
        if receipt and receipt["retryable"] and reason == "abandoned":
            from app.services.adaptive_import.service import cancel_session
            cancel_session(record)
            db.commit()
            db.refresh(record)
            return _import_task(record, db)
        if record.status in {"cancelled", "canceled", "failed"}:
            require_standard(record)
            if record.committed_at or record.conversation_id or record.source_profile == "discarded-cleanup":
                raise HTTPException(409, detail={"code": "SESSION_STATE_INVALID"})
        if record.status in {"cancelled", "canceled"}:
            from app.services.import_queue import queue_import
            verify_retained_commit(db, record)
            record.attempt_count = 0
            queue_import(record, db)
            db.commit()
            return _import_task(record, db)
        if record.status != "failed":
            return _import_task(record, db)
        if record.phase == "analysis_failed":
            raise HTTPException(409, detail="Retry the analysis task, not an import commit.")
        require_ordinary_commit(db, record)
        retry_import_manually(record, db)
        db.commit()
        return _import_task(record, db)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")


@router.post("/{job_id}/cancel", response_model=BackgroundTaskRead)
def cancel_task(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    ownership_scope: OwnershipScope = Depends(ownership_scope_from_request),
    payload: TaskCancellationRequest | None = None,
) -> BackgroundTaskRead:
    bound_worker_transaction(db)
    owned = get_owned(db, BackgroundJob, job_id, ownership_scope) or get_owned(db, ImportRecord, job_id, ownership_scope)
    if isinstance(owned, BackgroundJob) and owned.job_type == "support_notification":
        raise HTTPException(404, detail="Task not found.")
    if owned is not None and payload is not None and getattr(owned, "job_type", "") != "adaptive_import_analysis":
        raise HTTPException(409, detail="Source retention applies only to import analysis.")
    if owned is not None and getattr(owned, "job_type", "") != "support_notification" and owned.status in {"processing", "cancelling"}:
        control = db.query(TaskExecutionControl).filter_by(task_id=job_id, finished_at=None).with_for_update(skip_locked=True).one_or_none()
        if control and control.finished_at is None and control.attempt == owned.attempt_count:
            if isinstance(owned, BackgroundJob) and not _job_cancellable(owned, supervised=True):
                raise HTTPException(409, detail="This background task cannot be cancelled.")
            request_stop(db, control, disposition=payload.source_disposition if payload else "retain")
            db.commit()
            return _job_task(owned) if isinstance(owned, BackgroundJob) else _import_task(owned, db)
    # Cancellation updates state, never the primary key. FOR NO KEY UPDATE
    # still serializes writers but is compatible with a scan's foreign-key
    # checks on this job while it prepares the last page for publication.
    job = (db.query(BackgroundJob).filter(BackgroundJob.id == job_id, ownership_scope.predicate(BackgroundJob))
           .with_for_update(key_share=True).populate_existing().one_or_none())
    if job is None:
        record = get_owned(db, ImportRecord, job_id, ownership_scope)
        if record is not None:
            db.refresh(record, with_for_update=True)
            if _is_receiving_extension(record):
                # Lock used by chunk/finish; publish cancel before cleaning bytes via the
                # normal post-commit, root-verified source cleanup (never delete on rollback).
                from app.services.adaptive_import.service import cancel_session
                cancel_session(record)
                record.completed_at = datetime.now(timezone.utc)
                db.commit()
                return _import_task(record, db)
            if record.status == "queued" and record.phase == "waiting_resources":
                # Claim and cancel take the same record lock. Keep the draft
                # so a user can explicitly queue it again, without re-upload.
                record.status = "cancelled"
                record.phase = "cancelled"
                record.session_state = "READY"
                record.next_run_at = None
                record.completed_at = datetime.now(timezone.utc)
                retain_stopped_commit(record)
                db.commit()
                return _import_task(record, db)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Import tasks cannot be cancelled here.")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    try:
        if payload is not None:
            request_background_job_cancellation(job, source_disposition=payload.source_disposition)
        else:
            request_background_job_cancellation(job)
        if job.job_type == "adaptive_import_analysis":
            import_id = uuid.UUID(str((job.payload or {}).get("import_id")))
            record = db.get(ImportRecord, import_id)
            if record is not None and record.status != "committed":
                if job.status == "cancelled":
                    from app.services.adaptive_import.service import finish_analysis_stop

                    finish_analysis_stop(record, job)
                    record.completed_at = job.completed_at
        db.commit()
    except (MessageEditError, AdaptiveImportError) as exc:
        db.rollback()
        status_code = getattr(exc, "status_code", status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return _job_task(job)


def background_job_read(job: BackgroundJob) -> BackgroundTaskRead:
    return _job_task(job)


def _execution_fields(row):
    return execution_fields(object_session(row), row)


def _analysis_context(db, jobs):
    # Resolve the current, owned imports for the whole page in one read.
    keys = {}
    for job in jobs:
        if job.job_type == "adaptive_import_analysis":
            try:
                keys[job.id] = (job.owner_user_id, uuid.UUID(str((job.payload or {}).get("import_id"))))
            except ValueError:
                continue
    if not keys or db is None:
        return {}, set()
    owned = or_(*((ImportRecord.id == iid) & (ImportRecord.owner_user_id == owner)
                  for owner, iid in set(keys.values())))
    rows = db.query(ImportRecord.id, ImportRecord.owner_user_id, ImportRecord.status, ImportRecord.source_profile,
                    ImportRecord.analysis_summary).filter(owned)
    modes = {}
    committed = set()
    for row in rows:
        key = (row.owner_user_id, row.id)
        modes[key] = recovery_mode(row)
        if row.status == "committed":
            committed.add(key)
    return ({job_id: modes.get(key) for job_id, key in keys.items()},
            {job_id for job_id, key in keys.items() if key in committed})


def _job_task(job: BackgroundJob, *, modes=None) -> BackgroundTaskRead:
    execution = _execution_fields(job)
    from app.services.adaptive_import.resource_wait import public_wait
    payload = job.payload or {}
    result = dict(job.result or {})
    if job.job_type == "conversation_split" and job.error_message in {"SPLIT_SOURCE_CHANGED", "SPLIT_DESTINATION_CHANGED"}:
        result["source_conversation_ids"] = [payload["conversation_id"]]
    if job.job_type == "conversation_batch_delete" and isinstance(result.get("failed"), list):
        result["failed"] = [
            {**item, "error": public_task_error(item.get("error"), fallback="CONVERSATION_DELETE_FAILED")
             or "CONVERSATION_DELETE_FAILED"}
            for item in result["failed"] if isinstance(item, dict)
        ]
    if job.job_type == "adaptive_import_analysis" and payload.get("import_id"):
        result["import_id"] = payload["import_id"]
    if job.job_type == "content_noise_scan" and isinstance(result.get("cleanup_apply"), dict):
        result["cleanup_apply"] = {key: value for key, value in result["cleanup_apply"].items() if key != "response"}
    from sqlalchemy.orm import object_session
    if modes is None and job.job_type == "adaptive_import_analysis":
        modes, _ = _analysis_context(object_session(job), [job])
    if job.job_type == "context_return":
        # A hint belongs to the current private source/target, not a stored
        # earlier response. Never expose payload paths or foreign target IDs.
        result.pop("context_return_recovery", None)
        if job.status == "failed" and (db := object_session(job)) is not None:
            from app.services.context_return_jobs import context_return_recovery
            result["context_return_recovery"] = context_return_recovery(db, job)
    if job.job_type in {"personal_archive_preflight", "system_archive_preflight"} and (db := object_session(job)) is not None:
        from app.services.exporting.archive_jobs import archive_task_result
        result = archive_task_result(db, job)
    from app.models.export_artifact import ExportArtifact
    from app.services.export_retention import EXPORT_JOB_TYPES, artifact_status
    if job.job_type in EXPORT_JOB_TYPES and job.status == "committed" and (db := object_session(job)) is not None:
        artifact = db.query(ExportArtifact).filter_by(job_id=job.id, part_index=1).one_or_none()
        if artifact is not None and artifact.scope_type != "archive_upload":
            current = artifact_status(artifact)
            result.update(artifact_status=current["status"], expires_at=current["expires_at"],
                          download_url=current["download_url"], retention_seconds=current["retention_seconds"],
                          release_on_close=current["release_on_close"], can_regenerate=current["status"] != "available")
    if job.job_type == "offline_package" and job.status == "committed" and (db := object_session(job)) is not None:
        from datetime import timedelta
        from app.models.offline_package_artifact import OfflinePackageArtifact
        from app.services.offline_download import OFFLINE_PACKAGE_TTL_SECONDS, offline_package_expired

        package = db.query(OfflinePackageArtifact).filter_by(job_id=job.id).one_or_none()
        superseded = bool((job.result or {}).get("offline_superseded"))
        available = package is not None and not superseded and not offline_package_expired(package)
        expires_at = None
        if package is not None:
            created = package.created_at
            created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)
            expires_at = (created + timedelta(seconds=OFFLINE_PACKAGE_TTL_SECONDS)).isoformat()
        result.update(
            artifact_status="available" if available else "superseded" if superseded else "expired",
            expires_at=expires_at,
            download_url=f"/api/offline/packages/{package.id}/download" if available else None,
            retention_seconds=OFFLINE_PACKAGE_TTL_SECONDS,
            can_regenerate=not available,
        )
    if job.job_type == "user_account_delete" and payload.get("target_user_id"):
        result["target_user_id"] = payload["target_user_id"]
    if payload.get("parent_task_id") and not result.get("parent_task_id"):
        result["parent_task_id"] = payload["parent_task_id"]
    wait = public_wait(result) if job.phase in {"waiting_resources", "resource_paused"} else None
    # Scheduler counters and timestamps are private. Publish only validated
    # wait fields, and never carry an earlier wait into an active result.
    result.pop("resource_wait", None)
    return BackgroundTaskRead(
        job_id=job.id,
        recovery_mode=(modes or {}).get(job.id),
        job_type=job.job_type,
        status=job.status,
        phase=job.phase,
        progress=job.progress,
        processed_items=job.processed_items,
        total_items=job.total_items,
        label=payload.get("title") or _job_label(job.job_type),
        source_label=payload.get("source_label") or payload.get("title"),
        export_format=_task_export_format(job.job_type, payload),
        offline_target=_offline_download_target(job.job_type, payload),
        result=result,
        resource_wait=wait,
        failure=(
            public_import_failure(
                result.get("failure"), error_message=job.error_message,
            ) if job.job_type == "adaptive_import_analysis" and job.status == "failed" else None
        ),
        error_message=public_task_error(
            job.error_message,
            fallback=ARCHIVE_FAILURE_MESSAGE if job.job_type.startswith(("personal_archive_", "system_archive_")) else "TASK_FAILED",
        ),
        queued_at=job.queued_at,
        started_at=job.started_at,
        heartbeat_at=job.heartbeat_at,
        completed_at=job.completed_at,
        updated_at=job.updated_at,
        cancellation_requested_at=payload.get("cancellation_requested_at"),
        progress_updated_at=result.get("progress_updated_at"),
        cancellable=_job_cancellable(job, supervised=bool(execution)),
        attempt_count=job.attempt_count,
        **execution,
    )


def _offline_download_target(job_type: str, payload: dict) -> OfflineDownloadTarget | None:
    """Navigation metadata only; a new admission rechecks source ownership."""
    if job_type != "offline_package":
        return None
    scope, mode = payload.get("scope"), payload.get("include_assets", "all")
    if scope not in ("conversation", "project", "all") or mode not in ("none", "small", "all"):
        return None
    try:
        return OfflineDownloadTarget(
            scope=scope, include_assets=mode,
            conversation_id=uuid.UUID(str(payload.get("conversation_id"))) if scope == "conversation" else None,
            project_id=uuid.UUID(str(payload.get("project_id"))) if scope == "project" else None,
        )
    except (ValueError, TypeError):
        return None


def _task_export_format(job_type: str, payload: dict) -> str | None:
    if job_type == "conversation_export":
        value = payload.get("export_format", "context_package")
        return value if value in {"context_package", "markdown_bundle", "canjson_bundle", "markdown_v2", "canjson_v2"} else None
    return {
        "conversation_batch_export": "canjson_batch",
        "context_package_export": "context_package",
        "attachment_batch_download": "attachments_zip",
        "personal_archive_export": "personal_cr",
        "system_archive_export": "system_cr",
    }.get(job_type)


def _job_label(job_type: str) -> str:
    if job_type == "conversation_batch_delete":
        return "\u5220\u9664\u5bf9\u8bdd"
    return {
        "adaptive_import_analysis": "分析导入文件",
        "conversation_merge": "合并对话",
        "conversation_split": "拆分对话",
        "conversation_export": "导出归档",
        "conversation_batch_export": "批量导出对话",
        "conversation_auto_clean": "清理对话内容",
        "content_noise_scan": "后台审查噪音",
        "conversation_derived_rebuild": "重建派生数据",
        "toc_refresh": "更新目录",
        "offline_package": "生成离线资料库",
        "personal_archive_export": "备份我的数据",
        "personal_archive_preflight": "预检个人归档",
        "personal_archive_restore": "恢复个人归档",
        "system_archive_export": "备份系统数据",
        "system_archive_preflight": "预检系统归档",
        "system_archive_restore": "恢复系统归档",
        "user_account_delete": "删除用户账户",
        "context_object_cleanup": "清理接续文件",
        "skill_object_cleanup": "清理 Skill 文件",
    }.get(job_type, "后台任务")


def _import_task(record: ImportRecord, db: Session, *, results=None) -> BackgroundTaskRead:
    from app.services.import_pipeline.commit_progress import commit_units
    from app.services.adaptive_import.resource_wait import public_wait
    receipt = public_receipt(record)
    units = commit_units(record)
    execution = _execution_fields(record)
    # Cleanup retires source files, never the owned canonical conversations.
    if receipt and record.status != "committed":
        conversation_ids = []
    elif results is not None and record.id in results:
        conversation_ids = results[record.id]
    else:
        conversation_ids = conversation_ids_for_import(db, record)
    filename = primary_filename(record)
    return BackgroundTaskRead(
        job_id=record.id,
        recovery_mode=recovery_mode(record),
        job_type="import",
        status="cancelled" if record.status == "canceled" else record.status,
        phase=record.phase,
        progress=record.progress,
        processed_items=record.processed_messages,
        total_items=record.total_messages,
        label=filename,
        source_label=filename,
        result={"conversation_ids": [str(value) for value in conversation_ids],
                **({"indexed_documents": units["done"]} if units and units["stage"] == "search"
                   else {"progress_units": units} if units else {}),
                **({"source_cleanup": receipt} if receipt else {})},
        error_message=public_task_error(record.error_message, fallback="IMPORT_FAILED"),
        resource_wait=public_wait(record.analysis_summary) if record.phase in {"waiting_resources", "resource_paused"} else None,
        progress_updated_at=(record.analysis_summary or {}).get("progress_updated_at")
        if record.error_message in {"TASK_STALLED", "TASK_EXECUTION_INTERRUPTED"} else None,
        failure=(
            public_import_failure(
                (record.analysis_summary or {}).get("failure"),
                error_message=record.error_message, stage="commit",
            ) if record.status == "failed" else None
        ),
        queued_at=record.queued_at or record.created_at,
        started_at=record.started_at,
        heartbeat_at=record.heartbeat_at,
        completed_at=record.completed_at,
        cancellable=bool(execution) or _is_receiving_extension(record) or record.status == "queued" and record.phase == "waiting_resources",
        attempt_count=record.attempt_count,
        **execution,
    )
