"""Privileges for the dedicated production database. Never grant on ALL or by default."""
from __future__ import annotations

from psycopg import sql

API = "reader_api"
WORKER = "reader_worker"
MIGRATOR = "reader_migrator"
ROLES = (API, WORKER, MIGRATOR)
SEQUENCES = {"instance_access_settings_id_seq", "instance_feature_policies_id_seq"}

# A new model must be reviewed here, even if Alembic has already created it.
SHARED = frozenset("""
annotation_sync_receipts archive_preference_adoptions archive_restore_accounts archive_restore_receipts
asset_derivatives asset_object_leases asset_objects attachment_public_links attachment_upload_items
attachment_upload_sessions attachments background_jobs content_cleanup_exceptions content_cleanup_occurrences
content_cleanup_rule_aliases content_cleanup_rule_grants content_cleanup_rule_preferences
content_cleanup_rule_publications content_cleanup_rule_revisions content_cleanup_rules content_cleanup_scan_rules
content_cleanup_scan_targets content_cleanup_scans context_bindings context_export_receipts context_member_objects
continuation_candidates continuation_revisions continuation_states continuation_validations conversation_annotations
conversation_append_items conversation_events conversation_notebooks conversation_split_receipts conversations
export_artifact_leases export_artifacts extension_sources headings import_input_groups import_profile_aliases
import_profile_grants import_profile_preferences import_profile_publications import_profile_revisions import_profiles
import_structure_families imports instance_access_settings instance_feature_policies message_version_attachments
message_versions messages offline_package_artifacts offline_package_leases preference_sync_receipts
project_conversations projects reading_content_baseline_messages reading_content_baselines
reading_position_sync_receipts reading_positions recent_items render_blocks search_documents share_snapshots
shares skill_bundle_members skill_bundle_revisions skill_file_objects source_artifacts source_message_refs
support_messages support_requests system_backup_records system_skills task_execution_controls user_deletion_requests
user_feature_entries user_limit_overrides user_preferences user_skill_selections user_skills users
""".split())
API_ONLY = frozenset("""
account_invitations auth_login_throttles auth_rate_limits auth_sessions email_verification_grants
extension_pairings password_reset_grants share_unlock_sessions
""".split())
TABLES = SHARED | API_ONLY | {
    "worker_runtime_states", "auth_principals", "extension_devices", "admin_audit_logs", "alembic_version",
}


def require(value, code):
    if not value:
        raise RuntimeError(code)


def names(items):
    return sql.SQL(", ").join(sql.Identifier("public", name) for name in sorted(items))


def role_marker(db):
    oid, = db.execute("SELECT oid FROM pg_database WHERE datname=current_database()").fetchone()
    return f"chat-reader:database:{oid}:v1"


def check_role(db, role, *, allow_absent=False, session=False):
    require(role in ROLES, "unknown_database_role")
    row = db.execute("""
        SELECT rolcanlogin AND NOT (rolsuper OR rolreplication OR rolcreatedb OR rolcreaterole
               OR rolbypassrls OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid)),
               shobj_description(oid,'pg_authid') = 'chat-reader:database:' ||
                   (SELECT oid::text FROM pg_database WHERE datname=current_database()) || ':v1',
               has_database_privilege(oid,current_database(),'CREATE'),
               has_schema_privilege(oid,'public','CREATE'),
               current_user=rolname AND session_user=rolname
        FROM pg_roles r WHERE rolname=%s
    """, (role,)).fetchone()
    if not row and allow_absent:
        return False
    if session:
        require(row and row[4], "database_identity_mismatch")
    require(row and row[0] and row[1] and not row[2]
            and row[3] == (role == MIGRATOR), "unsafe_database_role")
    return True


def check_session(db, role):
    check_role(db, role, session=True)


def check_boundaries(db):
    """Check effective privileges, including PUBLIC and column grants, once per deployment."""
    for role in (API, WORKER):
        forbidden = {"alembic_version"} | (API_ONLY if role == WORKER else set())
        require(not db.execute("SELECT has_function_privilege(%s,'pg_catalog.pg_control_system()','EXECUTE')",
                               (role,)).fetchone()[0], "unexpected_control_access")
        require(not db.execute("""
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND (
                c.relowner=%s::regrole OR has_table_privilege(%s,c.oid,'TRUNCATE,TRIGGER,REFERENCES')
                OR (c.relname=ANY(%s) AND (has_table_privilege(%s,c.oid,'DELETE')
                    OR has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))))
        """, (role, role, sorted(forbidden), role, role)).fetchone(), "unsafe_table_privileges")
        require(not db.execute("""
            SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','public','information_schema')
               AND nspname !~ '^pg_(toast|temp_)'
               AND (nspname <> 'chat_reader_backup' OR %s <> 'reader_api')
               AND has_schema_privilege(%s,oid,'USAGE,CREATE')
        """, (role, role)).fetchone(), "unexpected_schema_access")
        require(not db.execute("""
            SELECT 1 FROM pg_default_acl d, LATERAL aclexplode(d.defaclacl) acl
            WHERE d.defaclrole='reader_migrator'::regrole AND d.defaclobjtype IN ('r','S')
              AND acl.grantee IN (0,%s::regrole)
        """, (role,)).fetchone(), "unexpected_default_grant")
        require(not db.execute("""
            SELECT 1 FROM pg_proc WHERE prosecdef AND pronamespace='public'::regnamespace
                AND has_function_privilege(%s,oid,'EXECUTE')
        """, (role,)).fetchone(), "unexpected_definer_function")
        require(not db.execute("""
            SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace
              AND CASE WHEN relkind='S' THEN has_sequence_privilege(%s,oid,'UPDATE') ELSE false END
        """, (role,)).fetchone(), "unsafe_sequence_privileges")
    require(not db.execute("""
        SELECT 1 FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND (
            (c.relname='worker_runtime_states' AND (has_table_privilege('reader_api',c.oid,'DELETE')
                OR has_any_column_privilege('reader_api',c.oid,'INSERT,UPDATE')))
            OR (c.relname='admin_audit_logs' AND (has_table_privilege('reader_api',c.oid,'DELETE')
                OR has_table_privilege('reader_worker',c.oid,'DELETE')
                OR has_any_column_privilege('reader_api',c.oid,'UPDATE')
                OR has_any_column_privilege('reader_worker',c.oid,'UPDATE')))
            OR (c.relname='auth_principals' AND has_any_column_privilege('reader_worker',c.oid,'UPDATE'))
            OR (c.relname='extension_devices' AND (has_table_privilege('reader_worker',c.oid,'DELETE')
                OR has_any_column_privilege('reader_worker',c.oid,'INSERT')
                OR EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=c.oid AND attnum>0 AND NOT attisdropped
                    AND attname<>'device_name' AND has_column_privilege('reader_worker',c.oid,attnum,'UPDATE')))))
    """).fetchone(), "unsafe_service_privileges")
    require(not db.execute("""
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='chat_reader_backup' AND c.relkind IN ('r','p','v','m','f')
          AND (has_schema_privilege('reader_api',n.oid,'CREATE')
            OR has_table_privilege('reader_api',c.oid,'DELETE,TRUNCATE,TRIGGER,REFERENCES')
            OR has_any_column_privilege('reader_api',c.oid,'INSERT,REFERENCES')
            OR (c.relname <> 'control' AND has_any_column_privilege('reader_api',c.oid,'SELECT'))
            OR EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=c.oid AND attnum>0 AND NOT attisdropped
                AND (c.relname <> 'control' OR attname <> 'requested')
                AND has_column_privilege('reader_api',c.oid,attnum,'UPDATE')))
    """).fetchone(), "unsafe_mailbox_privileges")


def catalog(db):
    return {name: (kind, owner) for name, kind, owner in db.execute("""
        SELECT relname,relkind,pg_get_userbyid(relowner) FROM pg_class
        WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p','S','v','m','f')
    """)}


def validate_catalog(objects, owners):
    require(set(objects) == TABLES | SEQUENCES and all(
        kind == ("S" if name in SEQUENCES else "r") and owner in owners
        for name, (kind, owner) in objects.items()), "unexpected_database_objects")


def grant_business(db):
    """Called inside the migration transaction, before owner provisioning."""
    check_session(db, MIGRATOR)
    for role in (API, WORKER):
        check_role(db, role)
    validate_catalog(catalog(db), {MIGRATOR})
    db.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON {} TO reader_api,reader_worker").format(names(SHARED)))
    db.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON {} TO reader_api").format(
        names(API_ONLY | {"auth_principals", "extension_devices"})))
    db.execute("GRANT SELECT,INSERT ON public.admin_audit_logs TO reader_api,reader_worker")
    db.execute("GRANT SELECT ON public.worker_runtime_states TO reader_api")
    db.execute("GRANT SELECT,INSERT,UPDATE ON public.worker_runtime_states TO reader_worker")
    # Archive restore creates reset-required principals. Account removal deletes them.
    db.execute("GRANT SELECT,INSERT,DELETE ON public.auth_principals TO reader_worker")
    # Extension imports recheck the grant with SELECT FOR UPDATE/SHARE, which
    # requires UPDATE on at least one column. Never grant token/expiry changes.
    db.execute("GRANT SELECT,UPDATE(device_name) ON public.extension_devices TO reader_worker")
    db.execute(sql.SQL("GRANT USAGE ON SEQUENCE {} TO reader_api,reader_worker").format(names(SEQUENCES)))
    check_boundaries(db)
