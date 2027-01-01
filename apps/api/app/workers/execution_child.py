"""A fresh interpreter: no ORM connections, parser contents or File objects copied."""
import os
import sys
import uuid

READY = "chat-reader-executor-ready-v1\n"


def _uses_streaming_models(record):
    if record is None:
        return False
    originals = [item for item in record.artifacts if item.source_type != "adaptive_archive_document"]
    if not originals:
        return False
    if all(item.source_type == "adaptive_archive" for item in originals):
        return True
    # A v2 ordinary draft goes through the same message-at-a-time canonical
    # writer as an indexed archive. Do not load unrelated models before its
    # memory check. Keep legacy drafts and selective append on the full graph.
    if (record.draft_summary or {}).get("format_version") != 2 or (record.analysis_summary or {}).get("append_only"):
        return False
    from app.services.adaptive_import.memory_budget import streaming_document
    return all(map(streaming_document, originals))


_sample_kind = 0


def _select_model_registration(kind, task_id):
    """Read-only selection before any business work or heartbeat thread."""
    global _sample_kind
    from app import models
    from app.core.database import SessionLocal

    if kind == "maintenance":
        models._register_maintenance_models()
    elif kind == "recovery" or "--reconcile" in sys.argv:
        models._register_all_models()
    elif kind == "job":
        from app.models.background_job import BackgroundJob
        with SessionLocal() as db:
            job = db.get(BackgroundJob, task_id)
            if job:
                _sample_kind = {"adaptive_import_analysis": 1, "content_noise_scan": 2, "offline_package": 3,
                                "conversation_derived_rebuild": 4}.get(job.job_type, 0)
            payload = job.payload if job is not None and isinstance(job.payload, dict) else {}
            if job is not None and job.job_type == "offline_package":
                models._register_offline_models()
            elif job is not None and job.job_type == "content_noise_scan" and isinstance(payload.get("scan_id"), str):
                models._register_derived_models(scan=True)
            elif (job is not None and job.job_type == "conversation_derived_rebuild"
                  and payload.get("rebuild_versions") is False
                  and isinstance(payload.get("message_ids"), list) and payload["message_ids"]):
                # Never infer the smaller profile for a legacy or full rebuild.
                models._register_derived_models(scan=False)
            elif job is None or job.job_type != "adaptive_import_analysis":
                models._register_all_models()
    else:
        from app.models.import_record import ImportRecord
        with SessionLocal() as db:
            record = db.get(ImportRecord, task_id)
            _sample_kind = (5 if record and record.source_profile == "native_conversation_append_v1" else
                            6 if record and (record.analysis_summary or {}).get("extension_device") else 7)
            if not _uses_streaming_models(record):
                models._register_all_models()


def bind_to_parent(parent):
    # Docker/Linux: losing the supervisor must not orphan a second executor.
    # Set this before importing parsers; verify the parent after prctl's race.
    if sys.platform == "linux":
        import ctypes
        import signal
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL) != 0:
            return False
        return os.getppid() == parent
    return True


def main():
    if not bind_to_parent(int(os.environ.get("CHAT_READER_EXECUTION_PARENT", "0"))):
        return 3
    kind, task_id, token = sys.argv[1:4]
    task_id, token = uuid.UUID(task_id), uuid.UUID(token)
    from app.core.database import engine
    compact_serial = kind == "standby" and "--compact-serial" in sys.argv
    if compact_serial:
        from app.core.database import release_surplus_connections
        from app.core.memory import effective_total_memory_bytes
        capacity = effective_total_memory_bytes()
        if sys.platform != "linux" or capacity is None or not 0 < capacity <= 256 << 20:
            return 3
        release_surplus_connections()
    # Load the common handlers before reporting readiness.
    from app.services import execution_control, execution_reconciliation  # noqa: F401
    offline_child = kind == "offline_template"
    forked = offline_child or kind == "compact_template"
    if forked:
        from app.workers.offline_template import prepare_process
        command = prepare_process(engine, bind_to_parent, offline_only=offline_child)
        if command is None:
            return 0
        # Only the fresh, parent-bound child reaches this point. The clean
        # template has never read a claim, touched a database or opened a file
        # belonging to an account.
        engine.dispose(close=False)
    elif kind == "standby":
        # This independent interpreter holds no database connection or lease,
        # parser contents or user File object while idle. It accepts one fenced
        # identity only, then exits exactly like the original execution child.
        from sqlalchemy.orm import configure_mappers
        configure_mappers()
        # This is a byte protocol, including on Windows text streams which
        # otherwise translate LF to CRLF and invalidate genuine readiness.
        sys.stdout.buffer.write(READY.encode("ascii"))
        sys.stdout.buffer.flush()
    if forked and command == b"M":
        from app.services.worker_maintenance import MAINTENANCE_LANE_COUNT
        lane = os.read(0, 1)
        sys.stdin.close()
        if offline_child or not lane or lane[0] >= MAINTENANCE_LANE_COUNT:
            return 3
        kind, task_id, token = "maintenance", uuid.UUID(int=lane[0]), uuid.UUID(int=0)
    elif forked or kind == "standby":
        identity = sys.stdin.readline(256)
        sys.stdin.close()
        if not identity:
            return 3 if forked else 0
        fields = identity.rstrip("\n").split("\t")
        if not identity.endswith("\n") or len(fields) != 3 or fields[0] not in {"import", "job"}:
            return 3
        kind = fields[0]
        if offline_child and kind != "job":
            return 3
        try:
            task_id, token = uuid.UUID(fields[1]), uuid.UUID(fields[2])
        except ValueError:
            return 3
    # Isolated synthetic run only, never record statements, parameters or identifiers.
    import gc, importlib, time
    from sqlalchemy.sql.elements import ClauseElement
    ids = {'other': 0, 'app': 1, 'app.api': 2, 'app.api.offline_response': 3, 'app.api.processing_policy': 4, 'app.api.request_slots': 5, 'app.api.route_groups': 6, 'app.api.routes': 7, 'app.api.routes.adaptive_imports': 8, 'app.api.routes.admin_access': 9, 'app.api.routes.admin_content': 10, 'app.api.routes.admin_noise_rules': 11, 'app.api.routes.admin_system': 12, 'app.api.routes.admin_updates': 13, 'app.api.routes.annotations': 14, 'app.api.routes.append_imports': 15, 'app.api.routes.archive_exports': 16, 'app.api.routes.attachments': 17, 'app.api.routes.auth': 18, 'app.api.routes.content_cleanup': 19, 'app.api.routes.context_continuation': 20, 'app.api.routes.conversation_order': 21, 'app.api.routes.conversations': 22, 'app.api.routes.diagnostics': 23, 'app.api.routes.exports': 24, 'app.api.routes.extension_distribution': 25, 'app.api.routes.extension_projects': 26, 'app.api.routes.health': 27, 'app.api.routes.imports': 28, 'app.api.routes.markdown_copy': 29, 'app.api.routes.messages': 30, 'app.api.routes.offline': 31, 'app.api.routes.personal_archives': 32, 'app.api.routes.preferences': 33, 'app.api.routes.projects': 34, 'app.api.routes.reader_extension': 35, 'app.api.routes.reading': 36, 'app.api.routes.search': 37, 'app.api.routes.shares': 38, 'app.api.routes.skills': 39, 'app.api.routes.support_requests': 40, 'app.api.routes.system_archive_tasks': 41, 'app.api.routes.system_archives': 42, 'app.api.routes.tasks': 43, 'app.api.routes.toc': 44, 'app.api.routes.user_feature_entries': 45, 'app.api.upload_route': 46, 'app.core': 47, 'app.core.alembic_config': 48, 'app.core.auth_middleware': 49, 'app.core.compact': 50, 'app.core.config': 51, 'app.core.database': 52, 'app.core.database_roles': 53, 'app.core.http_middleware': 54, 'app.core.memory': 55, 'app.core.observability': 56, 'app.core.progress_pacing': 57, 'app.core.web_origins': 58, 'app.main': 59, 'app.models': 60, 'app.models._loading': 61, 'app.models.access': 62, 'app.models.administration': 63, 'app.models.annotation': 64, 'app.models.append_item': 65, 'app.models.archive_restore': 66, 'app.models.attachment': 67, 'app.models.attachment_public_link': 68, 'app.models.auth': 69, 'app.models.background_job': 70, 'app.models.content_cleanup': 71, 'app.models.context_continuation': 72, 'app.models.conversation': 73, 'app.models.conversation_event': 74, 'app.models.conversation_split': 75, 'app.models.export_artifact': 76, 'app.models.heading': 77, 'app.models.import_profile': 78, 'app.models.import_record': 79, 'app.models.message': 80, 'app.models.message_version': 81, 'app.models.offline_package_artifact': 82, 'app.models.offline_package_lease': 83, 'app.models.project': 84, 'app.models.project_conversation': 85, 'app.models.reader_extension': 86, 'app.models.reading_content_baseline': 87, 'app.models.reading_position': 88, 'app.models.recent_item': 89, 'app.models.render_block': 90, 'app.models.search_document': 91, 'app.models.share': 92, 'app.models.share_snapshot': 93, 'app.models.skill_bundle': 94, 'app.models.source_artifact': 95, 'app.models.source_message_ref': 96, 'app.models.support_request': 97, 'app.models.task_execution_control': 98, 'app.models.user': 99, 'app.models.user_feature_entry': 100, 'app.models.user_preference': 101, 'app.models.user_skill': 102, 'app.models.worker_runtime_state': 103, 'app.schemas': 104, 'app.schemas.admin_runtime': 105, 'app.schemas.annotation': 106, 'app.schemas.attachment': 107, 'app.schemas.canonical': 108, 'app.schemas.content_cleanup': 109, 'app.schemas.conversation': 110, 'app.schemas.editing': 111, 'app.schemas.export': 112, 'app.schemas.import_schema': 113, 'app.schemas.message': 114, 'app.schemas.offline': 115, 'app.schemas.preferences': 116, 'app.schemas.project': 117, 'app.schemas.reading': 118, 'app.schemas.search': 119, 'app.schemas.share': 120, 'app.schemas.skills': 121, 'app.schemas.source_profile': 122, 'app.schemas.support_request': 123, 'app.schemas.task': 124, 'app.schemas.toc': 125, 'app.schemas.user_feature_entries': 126, 'app.services': 127, 'app.services.access': 128, 'app.services.account_storage': 129, 'app.services.adaptive_import': 130, 'app.services.adaptive_import.analysis': 131, 'app.services.adaptive_import.analysis_output': 132, 'app.services.adaptive_import.append_choices': 133, 'app.services.adaptive_import.append_scratch': 134, 'app.services.adaptive_import.archive_sources': 135, 'app.services.adaptive_import.bounded_io': 136, 'app.services.adaptive_import.catalog_index': 137, 'app.services.adaptive_import.context_archive': 138, 'app.services.adaptive_import.context_parts': 139, 'app.services.adaptive_import.contracts': 140, 'app.services.adaptive_import.disk_counter': 141, 'app.services.adaptive_import.html_transcript': 142, 'app.services.adaptive_import.json_disk_index': 143, 'app.services.adaptive_import.manifest_stream': 144, 'app.services.adaptive_import.memory_budget': 145, 'app.services.adaptive_import.native_append_links': 146, 'app.services.adaptive_import.native_append_source': 147, 'app.services.adaptive_import.normalization': 148, 'app.services.adaptive_import.normalization_cache': 149, 'app.services.adaptive_import.operations': 150, 'app.services.adaptive_import.ordering': 151, 'app.services.adaptive_import.profile_access': 152, 'app.services.adaptive_import.profile_identity': 153, 'app.services.adaptive_import.profiles': 154, 'app.services.adaptive_import.reader_package': 155, 'app.services.adaptive_import.reading_presets': 156, 'app.services.adaptive_import.reentry': 157, 'app.services.adaptive_import.resource_wait': 158, 'app.services.adaptive_import.selector': 159, 'app.services.adaptive_import.service': 160, 'app.services.adaptive_import.session_disposal': 161, 'app.services.adaptive_import.source_cleanup': 162, 'app.services.adaptive_import.source_preview': 163, 'app.services.adaptive_import.stream_enrichment': 164, 'app.services.adaptive_import.stream_markdown': 165, 'app.services.adaptive_import.stream_native_markdown': 166, 'app.services.adaptive_import.upload_receipts': 167, 'app.services.adaptive_import.web_upload': 168, 'app.services.adaptive_import.web_upload_cleanup': 169, 'app.services.admin_audit': 170, 'app.services.admin_execution': 171, 'app.services.admin_runtime': 172, 'app.services.admin_users': 173, 'app.services.administration': 174, 'app.services.annotations': 175, 'app.services.app_info': 176, 'app.services.artifact_lifecycle': 177, 'app.services.assets': 178, 'app.services.assets.asset_store': 179, 'app.services.assets.attachment_service': 180, 'app.services.assets.attachment_storage_integrity': 181, 'app.services.assets.derivatives': 182, 'app.services.assets.image_display': 183, 'app.services.assets.image_geometry': 184, 'app.services.assets.lifecycle': 185, 'app.services.assets.object_integrity': 186, 'app.services.assets.public_images': 187, 'app.services.assets.scanner': 188, 'app.services.assets.sensitive': 189, 'app.services.assets.text_search': 190, 'app.services.assets.upload_service': 191, 'app.services.auth': 192, 'app.services.auth_rate_limit': 193, 'app.services.background_jobs': 194, 'app.services.background_parallel': 195, 'app.services.canonical': 196, 'app.services.canonical.block_builder': 197, 'app.services.canonical.import_capacity': 198, 'app.services.canonical.persistence': 199, 'app.services.canonical.stream_persistence': 200, 'app.services.canonical.turns': 201, 'app.services.cleanup_comparison': 202, 'app.services.cleanup_learning': 203, 'app.services.cleanup_markdown': 204, 'app.services.cleanup_normalization': 205, 'app.services.cleanup_outcomes': 206, 'app.services.cleanup_protection': 207, 'app.services.cleanup_ranges': 208, 'app.services.cleanup_review': 209, 'app.services.cleanup_rule_access': 210, 'app.services.cleanup_rule_identity': 211, 'app.services.cleanup_scan_requests': 212, 'app.services.cleanup_scan_state': 213, 'app.services.content_cleanup': 214, 'app.services.context_cleanup': 215, 'app.services.context_dependencies': 216, 'app.services.context_protocol': 217, 'app.services.context_protocol.canonical_v2': 218, 'app.services.context_protocol.continuation_index': 219, 'app.services.context_protocol.current_doc': 220, 'app.services.context_protocol.extraction': 221, 'app.services.context_protocol.fingerprints': 222, 'app.services.context_protocol.inspection': 223, 'app.services.context_protocol.manifest': 224, 'app.services.context_protocol.model': 225, 'app.services.context_protocol.multipart': 226, 'app.services.context_protocol.safety': 227, 'app.services.context_protocol.source': 228, 'app.services.context_protocol.validation': 229, 'app.services.context_return': 230, 'app.services.context_return_jobs': 231, 'app.services.context_snapshot': 232, 'app.services.continuation_adoption': 233, 'app.services.continuation_candidates': 234, 'app.services.continuation_files': 235, 'app.services.continuation_guidance': 236, 'app.services.continuation_validation': 237, 'app.services.conversation_revision': 238, 'app.services.conversations.conversation_deletion': 239, 'app.services.core_backup_status': 240, 'app.services.database': 241, 'app.services.database.bulk_insert': 242, 'app.services.derived_rebuild': 243, 'app.services.diagnostics': 244, 'app.services.editing': 245, 'app.services.editing.attachment_integrity': 246, 'app.services.editing.attachment_reference_repair': 247, 'app.services.editing.attachment_reference_rewriter': 248, 'app.services.editing.conversation_merge_service': 249, 'app.services.editing.errors': 250, 'app.services.editing.history_index': 251, 'app.services.editing.history_locations': 252, 'app.services.editing.markdown_attachment_references': 253, 'app.services.editing.merge_attachment_recovery': 254, 'app.services.editing.merge_references': 255, 'app.services.editing.message_edit_service': 256, 'app.services.editing.organize_conversation': 257, 'app.services.editing.split_jobs': 258, 'app.services.editing.transient_upload_references': 259, 'app.services.email_change': 260, 'app.services.email_verification': 261, 'app.services.execution_control': 262, 'app.services.execution_reconciliation': 263, 'app.services.export_download': 264, 'app.services.export_retention': 265, 'app.services.exporting': 266, 'app.services.exporting.annotation_document': 267, 'app.services.exporting.archive_accounts': 268, 'app.services.exporting.archive_capacity': 269, 'app.services.exporting.archive_configuration_restore': 270, 'app.services.exporting.archive_context': 271, 'app.services.exporting.archive_jobs': 272, 'app.services.exporting.archive_preflight': 273, 'app.services.exporting.archive_reader_anchors': 274, 'app.services.exporting.archive_skill_bundles': 275, 'app.services.exporting.archive_support': 276, 'app.services.exporting.archive_task_status': 277, 'app.services.exporting.archive_transaction': 278, 'app.services.exporting.archive_user_features': 279, 'app.services.exporting.attachment_bundle': 280, 'app.services.exporting.attachment_download': 281, 'app.services.exporting.context_continuation': 282, 'app.services.exporting.context_package': 283, 'app.services.exporting.context_parts': 284, 'app.services.exporting.conversation_batch': 285, 'app.services.exporting.cr_archive': 286, 'app.services.exporting.export_service': 287, 'app.services.exporting.personal_archive': 288, 'app.services.exporting.personal_restore': 289, 'app.services.exporting.plain_export': 290, 'app.services.exporting.prepared_export': 291, 'app.services.exporting.project_scope': 292, 'app.services.exporting.selection_scope': 293, 'app.services.exporting.system_archive': 294, 'app.services.exporting.system_archive_configuration': 295, 'app.services.exporting.system_archive_jobs': 296, 'app.services.exporting.system_archive_preflight': 297, 'app.services.exporting.system_archive_user_view': 298, 'app.services.extension_access': 299, 'app.services.extension_append': 300, 'app.services.extension_catalog': 301, 'app.services.extension_import': 302, 'app.services.extension_pairing': 303, 'app.services.extension_parallel': 304, 'app.services.extension_release_feed': 305, 'app.services.extension_release_store': 306, 'app.services.extension_results': 307, 'app.services.extension_retry': 308, 'app.services.extension_targets': 309, 'app.services.extension_template': 310, 'app.services.extension_transfer': 311, 'app.services.feature_policies': 312, 'app.services.fixed_append_upload': 313, 'app.services.import_pipeline': 314, 'app.services.import_pipeline.canjson_errors': 315, 'app.services.import_pipeline.canjson_parser': 316, 'app.services.import_pipeline.canjson_v1_stream': 317, 'app.services.import_pipeline.canonical_draft': 318, 'app.services.import_pipeline.commit_progress': 319, 'app.services.import_pipeline.context_canjson_stream': 320, 'app.services.import_pipeline.draft_store': 321, 'app.services.import_pipeline.draft_units': 322, 'app.services.import_pipeline.exporter_aligner': 323, 'app.services.import_pipeline.exporter_json_parser': 324, 'app.services.import_pipeline.exporter_json_stream': 325, 'app.services.import_pipeline.exporter_markdown_parser': 326, 'app.services.import_pipeline.exporter_pair_stream': 327, 'app.services.import_pipeline.markdown_repair': 328, 'app.services.import_pipeline.official_json_parser': 329, 'app.services.import_pipeline.official_normalizer': 330, 'app.services.import_pipeline.official_primary_path': 331, 'app.services.import_pipeline.record_spool': 332, 'app.services.import_pipeline.source_detector': 333, 'app.services.import_pipeline.stream_draft': 334, 'app.services.import_pipeline.thinking_cleaner': 335, 'app.services.import_pipeline.transcript_markdown': 336, 'app.services.import_queue': 337, 'app.services.import_results': 338, 'app.services.navigation_order_lock': 339, 'app.services.offline_changes': 340, 'app.services.offline_continuation': 341, 'app.services.offline_download': 342, 'app.services.offline_packages': 343, 'app.services.ownership': 344, 'app.services.password_mail': 345, 'app.services.preferences': 346, 'app.services.processing_quotas': 347, 'app.services.projects': 348, 'app.services.projects.project_service': 349, 'app.services.quota_fields': 350, 'app.services.reader_locator': 351, 'app.services.reader_preview': 352, 'app.services.reader_turns': 353, 'app.services.reading': 354, 'app.services.reading.locator_fields': 355, 'app.services.reading.reading_service': 356, 'app.services.reading_content': 357, 'app.services.reading_list': 358, 'app.services.request_ownership': 359, 'app.services.retry_policy': 360, 'app.services.search': 361, 'app.services.search.annotation_indexer': 362, 'app.services.search.document_write': 363, 'app.services.search.personal_content_indexer': 364, 'app.services.search.projection_check': 365, 'app.services.search.search_indexer': 366, 'app.services.search.search_service': 367, 'app.services.selective_append': 368, 'app.services.sharing': 369, 'app.services.sharing.share_find': 370, 'app.services.sharing.share_revision': 371, 'app.services.sharing.share_service': 372, 'app.services.skill_bundles': 373, 'app.services.skill_cleanup': 374, 'app.services.skills': 375, 'app.services.storage': 376, 'app.services.storage.disk_admission': 377, 'app.services.storage.local_storage': 378, 'app.services.storage.upload_chunk': 379, 'app.services.subject_account': 380, 'app.services.support_notifications': 381, 'app.services.support_requests': 382, 'app.services.system_skills': 383, 'app.services.task_errors': 384, 'app.services.task_retention': 385, 'app.services.task_worker': 386, 'app.services.toc': 387, 'app.services.toc.heading_patch': 388, 'app.services.toc.toc_builder': 389, 'app.services.toc.toc_refresh': 390, 'app.services.toc.toc_service': 391, 'app.services.uploads': 392, 'app.services.user_deletion': 393, 'app.services.user_feature_entries': 394, 'app.services.worker_liveness': 395, 'app.services.worker_maintenance': 396, 'app.services.worker_queue': 397, 'app.services.worker_supervisor': 398, 'app.workers': 399, 'app.workers.compact_server': 400, 'app.workers.compact_web': 401, 'app.workers.execution_child': 402, 'app.workers.import_worker': 403, 'app.workers.offline_template': 404, 'app.workers.shutdown': 405, 'sqlalchemy': 406, 'psycopg': 407, 'pydantic': 408, 'cryptography': 409, 'fastapi': 410, 'asyncio': 411, 'email': 412, 'gzip': 413, 'urllib': 414, 'xml': 415, 'markdown_it': 416, 'PIL': 417, 'http': 418, 'starlette': 419, 'concurrent': 420, 'anyio': 421, 'zipfile': 422, 'html': 423, 'csv': 424, 'yaml': 425, 'httpx': 426, 'encodings': 427, 'jinja2': 428, 'lxml': 429, 'magic': 430, 'bs4': 431, 'multiprocessing': 432, 'chardet': 433, 'binascii': 434, 'uvicorn': 435, 'pydantic_core': 436, 'ssl': 437, 'json': 438, 'pytz': 439, 'pydantic_settings': 440, 'idna': 441, '_strptime': 442, 'defusedxml': 443, 'brotli': 444, 'mimetypes': 445, 'weakref': 446, 'rich': 447, 'tracemalloc': 448, 'collections': 449, 'io': 450, 'tzdata': 451, 'bcrypt': 452, 'argon2': 453}
    clock = time.process_time_ns
    durations = {}
    nested = [0]
    original = importlib._bootstrap._find_and_load
    def accumulate(category, name, elapsed):
        i = ids.get(name, ids.get(name.partition('.')[0], 0))
        key = category * 10000 + i
        durations[key] = durations.get(key, 0) + elapsed
    def load(name, *args, **kw):
        nested.append(0)
        t = clock()
        try:
            return original(name, *args, **kw)
        finally:
            elapsed = clock() - t
            accumulate(1, name, elapsed - nested.pop())
            nested[-1] += elapsed
    old = ClauseElement._compiler
    def compile_one(*args, **kw):
        frame = sys._getframe(1)
        while frame is not None and not frame.f_globals.get('__name__', '').startswith('app.'):
            frame = frame.f_back
        name = frame.f_globals.get('__name__','') if frame is not None else ''
        t = clock()
        try:
            return old(*args, **kw)
        finally:
            accumulate(2, name, clock()-t)
    importlib._bootstrap._find_and_load = load
    ClauseElement._compiler = compile_one
    gc_time = [0,0]
    def monitor(phase, info):
        if phase == 'start': gc_time[0] = clock()
        else: gc_time[1] += clock() - gc_time[0]
    gc.callbacks.append(monitor)
    t0 = clock()
    result = _execute(kind, task_id, token, offline_child, compact_serial=compact_serial)
    total = clock() - t0
    gc.callbacks.remove(monitor)
    importlib._bootstrap._find_and_load = original
    ClauseElement._compiler = old
    values = [_sample_kind, total//1000, gc_time[1]//1000, nested[0]//1000, sum(v for k,v in durations.items() if k >= 20000)//1000]
    for cat in (1,2):
        for elapsed, key in sorted(((v,k) for k,v in durations.items() if k//10000==cat), reverse=True)[:18]:
            values.extend([key,elapsed//1000])
    os.write(2, ('timing_fork ' + ' '.join(map(str,values)) + '\n').encode())
    if forked:
        # All task context managers (including lease and heartbeat) have
        # exited. Avoid dirtying the shared interpreter heap on finalization.
        engine.dispose()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(result)
    return result


def _execute(kind, task_id, token, offline_child, *, compact_serial=False):
    from app.core.database import SessionLocal, engine
    from app.services.execution_control import EXECUTION_LOCK, ExecutionStopped, monitor_execution, session_lease
    from app.services.execution_reconciliation import finish_under_lease
    if kind not in {"import", "job", "maintenance", "recovery"}:
        return 3
    lock, bounded = EXECUTION_LOCK, False
    if kind in {"import", "job"}:
        from app.models.task_execution_control import TaskExecutionControl
        from app.services.execution_control import lock_for
        from app.models.import_record import ImportRecord
        from app.models.background_job import BackgroundJob
        with SessionLocal() as db:
            control = db.query(TaskExecutionControl).filter_by(token=token, task_id=task_id, task_kind=kind, finished_at=None).one_or_none()
            if control is None:
                return 3
            lock = lock_for(control.slot)
            if compact_serial and lock != EXECUTION_LOCK:
                return 3
            row = db.get(ImportRecord if kind == "import" else BackgroundJob, task_id)
            if offline_child and (row is None or row.job_type != "offline_package"):
                return 3
            if not compact_serial and row is not None:
                from app.services.extension_parallel import signature
                bounded = signature(db, kind, row) is not None
    with session_lease(engine, lock) as lease:
        if lease is None:
            return 3
        _select_model_registration(kind, task_id)
        if kind == "maintenance":
            from pathlib import Path
            from app.core.config import get_settings
            from app.services.worker_maintenance import run_worker_maintenance
            run_worker_maintenance(SessionLocal, Path(get_settings().export_storage_dir), should_continue=lambda: True,
                                   start_lane=task_id.int)
            return 0
        if kind == "recovery":
            from app.core.config import get_settings
            from app.services.background_jobs import recover_stale_jobs
            from app.services.import_queue import recover_stale_imports
            from app.services.worker_maintenance import bound_worker_transaction
            with SessionLocal() as db:
                bound_worker_transaction(db)
                recover_stale_imports(db, get_settings().import_stale_after_seconds)
                recover_stale_jobs(db, get_settings().import_stale_after_seconds)
                db.commit()
            return 0
        if "--reconcile" not in sys.argv:
            try:
                with monitor_execution(token, SessionLocal, lease, bounded_plugin=bounded, compact_serial=compact_serial):
                    if kind == "import":
                        from app.services.import_queue import process_import
                        process_import(task_id)
                    else:
                        from app.models.background_job import BackgroundJob
                        from app.services.background_jobs import process_background_job
                        with SessionLocal() as db:
                            row = db.get(BackgroundJob, task_id)
                            if row is None or (row.payload or {}).get("execution_token") != token.hex:
                                raise ExecutionStopped()
                            execution = (row.attempt_count, row.started_at, token.hex)
                        process_background_job(task_id, expected_execution=execution)
            except ExecutionStopped:
                pass
        return 0 if finish_under_lease(kind, task_id, token, SessionLocal) else 2


if __name__ == "__main__":
    raise SystemExit(main())
