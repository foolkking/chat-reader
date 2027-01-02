#!/bin/bash
set -euo pipefail
# All paths below exist only inside a fresh container with --network none.
export HOSTNAME=127.0.0.1 MALLOC_ARENA_MAX=2 TEMP=/tmp TMP=/tmp PGDATA=/var/lib/postgresql/data/synth
export APP_ENV=test AUTH_ENABLED=true AUTH_COOKIE_SECURE=false PUBLIC_WEB_BASE_URL=http://matrix.invalid
export ADMIN_EMAIL=matrix@matrix.invalid AUTH_SESSION_SECRET="$(cat /proc/sys/kernel/random/uuid)$(cat /proc/sys/kernel/random/uuid)"
export ATTACHMENT_CURSOR_SECRET="$(cat /proc/sys/kernel/random/uuid)$(cat /proc/sys/kernel/random/uuid)"
export DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/chat_reader
export IMPORT_STORAGE_DIR=/data/imports EXPORT_STORAGE_DIR=/data/exports OFFLINE_STORAGE_DIR=/data/offline ASSET_STORAGE_DIR=/data/assets
export WEB_CONCURRENCY=1 UPLOAD_MAX_ACTIVE_ANALYSIS=1
stage() { printf '%s\n' "$1" > /probe/step; }
trap 'printf "%d\n" "$LINENO" > /probe/error-line' ERR
finish() {
    trap - EXIT ERR
    cat /sys/fs/cgroup/memory.events > /probe/last-events || true
    cat /sys/fs/cgroup/memory.peak > /probe/last-peak || true
    printf '%s\n' "$1" > /probe/stopped
    sleep 45
    exit "$1"
}
trap 'finish "$?"' EXIT
stage check
[[ "$(cat /proc/self/cgroup)" == '0::/' && "$(cat /sys/fs/cgroup/cpu.max)" == '100000 100000' ]]
[[ "$(cat /sys/fs/cgroup/memory.max)" == "$GROUP_BYTES" && "$(cat /sys/fs/cgroup/memory.swap.max)" == 0 ]]
[[ -n "$ADMIN_PASSWORD" && ! -e "$PGDATA" && ! -e /app/.env ]]
mkdir -p /data/{imports,assets,offline,exports} /probe/db
chown chatreader:chatreader /data/{imports,assets,offline,exports}
chown postgres:postgres /var/lib/postgresql/data
chown chatreader:postgres /probe/db
chmod 0770 /probe/db
stage initdb
gosu postgres initdb -A trust -E UTF8 --locale=C.UTF-8 -D "$PGDATA" >/dev/null
buffers=12MB
if [[ "${MATRIX_COMPACT_WEB:-}" == 1 ]]; then
    [[ "${MATRIX_PRELOAD:-}" != 1 ]]
    case "$GROUP_BYTES:${MATRIX_MULTI_USER:-0}:${MATRIX_OPERATIONS:-0}:${MATRIX_ARCHIVE:-0}" in
        268435456:1:0:0|268435456:0:1:0|536870912:0:1:0) buffers=4MB ;;
        268435456:0:0:1|536870912:0:0:1) buffers=4MB ;;
        *) echo "invalid compact profile" >&2; exit 2 ;;
    esac
elif [[ "${MATRIX_PRELOAD:-}" == 1 ]]; then
    [[ "$GROUP_BYTES" == 268435456 ]]
    buffers=4MB
fi
pg_options=()
if [[ "${MATRIX_SQL:-}" == 1 ]]; then
    pg_options+=(-c shared_preload_libraries=pg_stat_statements -c pg_stat_statements.max=2000)
fi
gosu postgres postgres -h 127.0.0.1 -k /probe/db -c max_connections=24 -c shared_buffers="$buffers" -c work_mem=1MB -c maintenance_work_mem=8MB -c jit=off -c max_parallel_workers_per_gather=0 -c wal_buffers=512kB -c log_min_messages=warning "${pg_options[@]}" & pg=$!
until pg_isready -h 127.0.0.1 -U postgres -q; do kill -0 "$pg"; sleep .2; done
gosu postgres createdb -h 127.0.0.1 chat_reader
if [[ "${MATRIX_SQL:-}" == 1 ]]; then
    gosu postgres psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -d chat_reader -c 'CREATE EXTENSION pg_stat_statements'
fi
stage migration
gosu chatreader python -B -m alembic upgrade head
stage account
gosu chatreader python -B -m scripts.owner_auth ensure-configured
unset ADMIN_PASSWORD
stage quota
gosu chatreader python -B - <<'PY'
import json, os
from sqlalchemy import text
from app.core.database import SessionLocal
from app.core.memory import effective_total_memory_bytes
from app.services.feature_policies import get_feature_policy, scoped_policy
from app.services.processing_quotas import processing_values, get_settings
from app.services.account_storage import policy
from app.models.auth import AuthPrincipal
with SessionLocal() as db:
    schema = db.scalar(text('SELECT version_num FROM alembic_version'))
    if schema != '20261219_0074': raise SystemExit('unexpected schema')
    if db.scalar(text('SELECT count(*) FROM conversations')): raise SystemExit('database not empty')
    owner = db.get(AuthPrincipal, 'owner').user_id
    row = get_feature_policy(db)
    defaults = scoped_policy(db, owner)
    row.storage_quota_enabled = True
    row.maximum_storage_bytes = 8 * 1024 ** 3
    db.commit()
    cfg = scoped_policy(db, owner)
    account = policy(db, owner)
    keys = ('import_size_mb','import_total_mb','bundle_entries','bundle_objects','bundle_compressed_mb','bundle_expanded_mb')
    if any(cfg[k] != 0 for k in keys) or not cfg['storage_quota_enabled'] or account['limit_bytes']!=8*1024**3:
        raise SystemExit('effective storage policy mismatch')
    actual = effective_total_memory_bytes()
    if actual != int(os.environ['GROUP_BYTES']): raise SystemExit('effective memory mismatch')
    with processing_values(cfg):
        p = get_settings()
        doc = dict(schema=schema, effective_memory_bytes=actual, account_capacity_bytes=account['limit_bytes'],
                   defaults={k:defaults[k] for k in keys}, effective={k:cfg[k] for k in keys},
                   parser={k:getattr(p,'bundle_max_'+k) for k in ('entries','objects','compressed_bytes','expanded_bytes','compression_ratio','path_depth')})
    with open('/data/imports/matrix-proof.tmp','x') as f: json.dump(doc,f)
PY
mv /data/imports/matrix-proof.tmp /probe/proof.json
if [[ "${MATRIX_SQL:-}" == 1 ]]; then
    gosu postgres psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -d chat_reader -c 'SELECT pg_stat_statements_reset()'
fi
stage start
if [[ "${MATRIX_MULTI_USER:-}" == 1 || "${MATRIX_OPERATION_BURST:-}" == 1 ]]; then
    # The Unix listener must be able to queue the whole synchronized burst.
    # A full listen queue returns EAGAIN before any HTTP request is submitted,
    # even when the worker still has room for both ends of every proxy pair.
    # Keep the single-archive comparison on its original gateway settings.
    sed -i -e 's/worker_connections 256;/worker_connections 4096;/' \
        -e 's|listen unix:/probe/gateway.sock;|listen unix:/probe/gateway.sock backlog=2048;|' \
        /etc/nginx/nginx.conf
    nginx -t
fi
if [[ "${MATRIX_OPERATIONS:-}" == 1 ]]; then
    # Synthetic PKCE client, only in the disconnected operations container.
    export READER_EXTENSION_IDS=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
fi
if [[ "${MATRIX_COMPACT_WEB:-}" == 1 ]]; then
    gosu chatreader python -B -m app.workers.compact_server --web-entry /front/apps/web/server.js & api=$!
    worker=""
    web=""
elif [[ "${MATRIX_PRELOAD:-}" == 1 ]]; then
    gosu chatreader python -B /lab/preload.py & api=$!
    worker=""
    gosu chatreader node --optimize-for-size --max-semi-space-size=1 --max-old-space-size=48 /front/apps/web/server.js & web=$!
else
    entry=app.main:app
    if [[ "${MATRIX_PROGRESS_CLOCK:-}" == 1 ]]; then
        entry=measure_progress:app
    fi
    gosu chatreader python -B -m uvicorn "$entry" --host 127.0.0.1 --port 8000 --no-access-log & api=$!
    gosu chatreader python -B -m app.workers.import_worker & worker=$!
    gosu chatreader node /front/apps/web/server.js & web=$!
fi
nginx -g 'daemon off;' & gateway=$!
stage services
set +e
trap - ERR
wait -n -p exited "$pg" "$api" ${worker:+"$worker"} ${web:+"$web"} "$gateway"
rc=$?
case "${exited:-}" in
    "$pg") service=postgres ;;
    "$api") service=api; if [[ -z "$web" ]]; then service=compact; elif [[ -z "$worker" ]]; then service=preload; fi ;;
    "$worker") service=worker ;;
    "$web") service=web ;;
    "$gateway") service=nginx ;;
    *) service=unknown ;;
esac
printf '%s %d\n' "$service" "$rc" > /probe/service-exit
stage service_exit
exit "$((rc == 0 ? 3 : rc))"
