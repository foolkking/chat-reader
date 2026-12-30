"""A reviewed publication, one consistent COPY baseline and transactional pgoutput deltas."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import io
import re
import struct
import uuid

import psycopg
from psycopg import pq, sql
from psycopg.conninfo import make_conninfo

from .logical_replication import (Begin, Commit, Delete, Insert, Relation, Transaction, Update,
                                  parse_lsn, parse_message)
from .logical_replay import transaction_statements
from .storage import BLOCK, BackupError, encoded, exact_dir, require

# Neither new application tables nor unexpected foreign keys are implicitly admitted.
CORE = frozenset('''
annotation_sync_receipts archive_preference_adoptions archive_restore_receipts asset_objects
attachment_public_links attachments auth_principals content_cleanup_exceptions content_cleanup_rule_aliases
content_cleanup_rule_grants content_cleanup_rule_preferences content_cleanup_rule_publications
content_cleanup_rule_revisions content_cleanup_rules context_bindings context_member_objects
continuation_candidates continuation_revisions continuation_states continuation_validations
conversation_annotations conversation_append_items conversation_events conversation_notebooks
conversation_split_receipts conversations extension_sources headings import_profile_aliases
import_profile_grants import_profile_preferences import_profile_publications import_profile_revisions
import_profiles instance_access_settings instance_feature_policies message_version_attachments
message_versions messages preference_sync_receipts project_conversations projects
reading_content_baseline_messages reading_content_baselines reading_position_sync_receipts
reading_positions recent_items render_blocks share_snapshots shares skill_bundle_members
skill_bundle_revisions skill_file_objects source_message_refs support_messages support_requests
system_skills user_feature_entries user_limit_overrides user_preferences user_skill_selections user_skills users
'''.split())
EXCLUDED = frozenset('''
account_invitations admin_audit_logs archive_restore_accounts asset_derivatives asset_object_leases
attachment_upload_items attachment_upload_sessions auth_login_throttles auth_rate_limits auth_sessions
background_jobs content_cleanup_occurrences content_cleanup_scan_rules content_cleanup_scan_targets
content_cleanup_scans context_export_receipts email_verification_grants export_artifact_leases
export_artifacts extension_devices extension_pairings import_input_groups import_structure_families
imports offline_package_artifacts offline_package_leases password_reset_grants search_documents
share_unlock_sessions source_artifacts system_backup_records task_execution_controls user_deletion_requests
worker_runtime_states
'''.split())
OMIT = {('attachments', 'import_id'), ('support_messages', 'notification_job_id')}
OBJECTS = {
    'asset_objects': '''id IN (SELECT asset_object_id FROM public.attachments WHERE asset_object_id IS NOT NULL
                            UNION SELECT source_asset_object_id FROM public.attachment_public_links)''',
    'skill_file_objects': 'sha256 IN (SELECT object_sha256 FROM public.skill_bundle_members)',
    'context_member_objects': '''sha256 IN (SELECT current_sha256 FROM public.continuation_revisions
        UNION SELECT index_sha256 FROM public.continuation_revisions
        UNION SELECT current_sha256 FROM public.continuation_candidates
        UNION SELECT index_sha256 FROM public.continuation_candidates
        UNION SELECT manifest_sha256 FROM public.continuation_candidates)''',
}


def catalog(db):
    revision, = db.execute('SELECT version_num FROM public.alembic_version').fetchall()
    rows = db.execute('''SELECT c.relname, a.attname, a.atttypid, a.atttypmod,
        coalesce(a.attnum = ANY(i.indkey), false), c.relreplident, a.attgenerated
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
        LEFT JOIN pg_catalog.pg_index i ON i.indrelid=c.oid AND i.indisprimary
        WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p')
        AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum''').fetchall()
    require({r[0] for r in rows} == CORE | EXCLUDED | {'alembic_version'}, 'schema_changed')
    columns = {}
    for table, field, oid, modifier, key, identity, generated in rows:
        if table in CORE and (table, field) not in OMIT:
            require(identity == 'd' and not generated, 'schema_changed')
            columns.setdefault(table, []).append([field, oid, modifier, key])
    require(all(any(c[3] for c in fields) for fields in columns.values()), 'schema_changed')
    return {'revision': revision[0], 'columns': columns}


def fields(columns):
    return sql.SQL(',').join(sql.Identifier(c[0]) for c in columns)


def publication(db, name, schema, create):
    tables = schema['columns']
    if create:
        entries = sql.SQL(',').join(sql.SQL('public.{} ({})').format(sql.Identifier(t), fields(cols))
                                     for t, cols in tables.items())
        db.execute(sql.SQL('CREATE PUBLICATION {} FOR TABLE {}').format(sql.Identifier(name), entries))
    flags = db.execute('''SELECT puballtables, pubinsert, pubupdate, pubdelete, pubtruncate
        FROM pg_publication WHERE pubname=%s''', (name,)).fetchone()
    rows = db.execute('''SELECT schemaname, tablename, attnames::text[], rowfilter
        FROM pg_publication_tables WHERE pubname=%s''', (name,)).fetchall()
    require(flags == (False, True, True, True, True) and len(rows) == len(tables)
            and all(ns == 'public' and t in tables and not predicate and names == [c[0] for c in tables[t]]
                    for ns, t, names, predicate in rows), 'publication_changed')


def slot_status(db, name):
    row = db.execute('''SELECT confirmed_flush_lsn::text, wal_status,
        pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)::bigint,
        pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)::bigint, active
        FROM pg_replication_slots WHERE slot_name=%s AND plugin='pgoutput' AND database=current_database()''',
        (name,)).fetchone()
    require(row and row[0] and row[1] in ('reserved', 'extended') and row[3] is not None, 'slot_lost')
    return row


@contextmanager
def cut(dsn, name, first):
    # A second, temporary slot gives the asset inventory the exact same cut as the WAL stream.
    slot = name if first else 'crb_cut_' + uuid.uuid4().hex
    mode = '' if first else 'TEMPORARY '
    conn = pq.PGconn.connect(make_conninfo(dsn, replication='database', connect_timeout=10).encode())
    try:
        require(conn.status == pq.ConnStatus.OK, 'database_unavailable')
        result = conn.exec_(f'CREATE_REPLICATION_SLOT {slot} {mode}LOGICAL pgoutput EXPORT_SNAPSHOT'.encode())
        require(result.status == pq.ExecStatus.TUPLES_OK and result.ntuples == 1, 'snapshot_failed')
        boundary, token = (result.get_value(0, i).decode() for i in (1, 2))
        with psycopg.connect(dsn, autocommit=True) as snapshot, snapshot.transaction():
            snapshot.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            snapshot.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(token)))
            conn.finish()
            yield snapshot, boundary
    finally:
        if conn.status != pq.ConnStatus.BAD:
            conn.finish()


def guard_relation(relation, schema):
    require(relation.namespace == 'public' and relation.replica_identity == 'd'
            and [[c.name, c.type_oid, c.type_modifier, c.is_key] for c in relation.columns]
            == schema['columns'].get(relation.name), 'schema_changed')


def changes(messages, schema, start, end, *, replay=None):
    # One row at a time even when an import commits 30,000 messages in one transaction.
    relations, current, previous = {}, None, parse_lsn(start)
    for raw in messages:
        event = parse_message(raw)
        if isinstance(event, Begin):
            require(current is None and previous < event.final_lsn <= parse_lsn(end), 'invalid_transaction')
            current = event
        elif isinstance(event, Commit):
            require(current and not event.flags and current.final_lsn == event.commit_lsn
                    and event.commit_lsn < event.end_lsn <= parse_lsn(end), 'invalid_transaction')
            previous, current = event.commit_lsn, None
        elif isinstance(event, Relation):
            guard_relation(event, schema)
            relations[event.relation_id] = event
        elif isinstance(event, (Insert, Update, Delete)):
            require(current and event.relation_id in relations, 'invalid_transaction')
            relation = relations[event.relation_id]
            tx = Transaction(current, (event,), (relation,), Commit(0, 0, 0, 0))
            for statement, params in transaction_statements(tx, CORE):
                if replay is not None:
                    require(replay.execute(statement, params).rowcount == 1, 'replay_mismatch')
        else:
            raise BackupError('unsupported_change')
        yield raw
    require(current is None, 'incomplete_transaction')


def delta(db, store, schema, start, end):
    def frames():
        with db.cursor() as cursor:
            rows = cursor.stream('''SELECT data FROM pg_logical_slot_peek_binary_changes(
                %s,%s::pg_lsn,NULL,'proto_version','1','publication_names',%s)''', (store.name, end, store.name))
            for raw in changes((row[0] for row in rows), schema, start, end):
                yield struct.pack('!I', len(raw))
                yield raw
    return {'start': start, 'end': end, 'blocks': store.blocks(frames())}


def messages(store, blocks):
    pending = io.BytesIO()
    size = 4
    header = True
    for block in blocks:
        data = memoryview(store.read(block))
        while data:
            count = min(len(data), size - pending.tell())
            pending.write(data[:count])
            data = data[count:]
            if pending.tell() == size:
                if header:
                    size, = struct.unpack('!I', pending.getvalue())
                    require(size > 0, 'invalid_transaction')
                else:
                    yield pending.getvalue()
                    size = 4
                header = not header
                pending = io.BytesIO()
    require(header and not pending.tell(), 'incomplete_transaction')


def copy_baseline(snapshot, store, schema):
    base = {}
    for table, columns in schema['columns'].items():
        query = sql.SQL('COPY (SELECT {} FROM public.{} ORDER BY {}) TO STDOUT').format(
            fields(columns), sql.Identifier(table), fields([c for c in columns if c[3]]))
        with snapshot.cursor().copy(query) as stream:
            base[table] = store.blocks(stream)
    return base


def inventory(db):
    for table, condition in OBJECTS.items():
        backend = 'storage_backend' if table == 'asset_objects' else "'local'"
        with db.cursor(name='core_object_catalog') as cursor:
            cursor.execute(f'SELECT storage_key,sha256,byte_size,{backend} FROM public.{table} '
                           f'WHERE {condition} ORDER BY storage_key')
            for key, digest, size, backend in cursor:
                require(backend == 'local', 'unsupported_backend')
                require(re.fullmatch(r'(?:skills/|context/)?objects/[0-9a-f]{2}/[0-9a-f]{32}', key)
                        and re.fullmatch('[a-f0-9]{64}', digest) and size >= 0, 'invalid_asset')
                yield key, digest, size


def copy_assets(snapshot, store, root, previous):
    objects, pack, waiting = {}, bytearray(), []
    fingerprint = hashlib.sha256()

    def flush():
        if pack:
            ref = store.put(bytes(pack))
            for digest, start, size in waiting:
                objects[digest].append([ref, start, size])
            pack.clear()
            waiting.clear()

    for key, digest, size in inventory(snapshot):
        fingerprint.update(encoded([key, digest, size]))
        if digest in objects:
            continue
        if digest in previous:
            objects[digest] = previous[digest]
            continue
        path = root / key
        require(path.resolve() == path and path.is_file(), 'missing_asset')
        objects[digest] = []
        actual, total = hashlib.sha256(), 0
        with path.open('rb') as stream:
            while data := stream.read(BLOCK - len(pack)):
                actual.update(data)
                total += len(data)
                waiting.append((digest, len(pack), len(data)))
                pack.extend(data)
                if len(pack) == BLOCK:
                    flush()
        require(total == size and actual.hexdigest() == digest, 'asset_mismatch')
    flush()
    return objects, fingerprint.hexdigest()


def acknowledge(db, name, point):
    confirmed, _, _, _, active = slot_status(db, name)
    require(not active, 'slot_busy')
    if confirmed != point['end']:
        require(confirmed == point['prior'], 'slot_gap')
        advanced, = db.execute('SELECT end_lsn::text FROM pg_replication_slot_advance(%s,%s::pg_lsn)',
                               (name, point['end'])).fetchone()
        require(advanced == point['end'], 'slot_gap')


def database_origin(db):
    return list(db.execute('''SELECT system_identifier::text,(SELECT oid FROM pg_database
        WHERE datname=current_database()) FROM pg_control_system()''').fetchone())


def capture(dsn, store, assets, *, compact=False, operation=None):
    assets = exact_dir(assets)
    require(not assets.is_relative_to(store.root) and not store.root.is_relative_to(assets), 'invalid_config')
    with psycopg.connect(dsn, autocommit=True) as db, store.writing(assets):
        require(db.execute('SHOW wal_level').fetchone()[0] == 'logical', 'logical_required')
        require(db.execute('SHOW server_encoding').fetchone()[0] == 'UTF8', 'invalid_encoding')
        require(db.execute('SELECT pg_try_advisory_lock(hashtext(%s))', ('crb:' + store.name,)).fetchone()[0], 'busy')
        origin = database_origin(db)
        store.available()
        _, previous = store.latest()
        schema = catalog(db)
        if previous:
            require(previous['origin'] == origin and previous['schema'] == schema, 'schema_changed')
            store.check(previous)
            publication(db, store.name, schema, False)
            acknowledge(db, store.name, previous)
            if operation and previous.get('operation') == operation:
                # The previous process published this exact request and lost its
                # receipt. The validated manifest and matching slot are sufficient.
                return previous
        else:
            require(not db.execute('SELECT 1 FROM pg_replication_slots WHERE slot_name=%s', (store.name,)).fetchone(),
                    'missing_point')
            publication(db, store.name, schema, not db.execute(
                'SELECT 1 FROM pg_publication WHERE pubname=%s', (store.name,)).fetchone())
        first_cut = None
        try:
            with cut(dsn, store.name, previous is None) as (snapshot, end):
                if previous is None:
                    first_cut = end
                require(schema == catalog(snapshot), 'schema_changed')
                prior = previous['end'] if previous else end
                point = dict(format=1, slot=store.name, origin=origin, schema=schema, prior=prior, end=end,
                             generation=previous['generation'] + 1 if previous else 1,
                             created=datetime.now(timezone.utc).isoformat())
                if operation:
                    point['operation'] = operation
                if not previous or compact:
                    point.update(base=copy_baseline(snapshot, store, schema), start=end, segments=[])
                else:
                    point.update(base=previous['base'], start=previous['start'], segments=[*previous['segments'],
                                 delta(db, store, schema, prior, end)])
                point['assets'], point['inventory'] = copy_assets(snapshot, store, assets, (previous or {}).get('assets', {}))
                point['sequences'] = {table: list(snapshot.execute(
                    f'SELECT last_value,is_called FROM public.{table}_id_seq').fetchone())
                    for table in ('instance_feature_policies', 'instance_access_settings')}
            store.prepare(point, previous)
            require(catalog(db) == schema and slot_status(db, store.name)[0] == prior, 'slot_gap')
            publication(db, store.name, schema, False)
            # No destructive read from the slot. A crash after publish is retried by acknowledge above.
        except Exception:
            # Never drop a pre-existing slot, or one with a possibly published
            # manifest. Only release our own failed first cut before publication.
            if first_cut:
                db.execute("""SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots
                    WHERE slot_name=%s AND plugin='pgoutput' AND database=current_database()
                    AND NOT active AND confirmed_flush_lsn=%s::pg_lsn""", (store.name, first_cut))
            raise
        store.publish(point, previous)
        acknowledge(db, store.name, point)
        return point
