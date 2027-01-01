FROM node:22.13.1-bookworm-slim AS nodebase
FROM nodebase AS web
ENV PNPM_HOME=/pnpm PATH=/pnpm:$PATH NEXT_TELEMETRY_DISABLED=1 NEXT_BUILD_CPUS=1 NEXT_STANDALONE=1 API_INTERNAL_URL=http://127.0.0.1:8000 NEXT_PUBLIC_COMPLEX_ATTACHMENT_PREVIEW_ENABLED=false
WORKDIR /src
RUN npm install --global corepack@0.34.0 && corepack enable && corepack prepare pnpm@9.15.4 --activate
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/package.json
COPY packages/shared/package.json packages/shared/package.json
COPY patches ./patches
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY apps/web apps/web
COPY packages/shared packages/shared
ARG BUILD_REVISION
ENV BUILD_REVISION=${BUILD_REVISION}
RUN NODE_OPTIONS=--max-old-space-size=1536 pnpm --filter web build

FROM python:3.11-slim-trixie AS api
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
COPY apps/api/requirements-runtime.lock apps/api/requirements-build.lock ./
RUN pip install --require-hashes -r requirements-runtime.lock -r requirements-build.lock
COPY apps/api/ ./
ARG BUILD_REVISION
RUN python -B -m scripts.write_build_metadata "$BUILD_REVISION" && pip install --no-deps --no-build-isolation .

FROM postgres:16-trixie AS lab
ARG RUNNER_UID
RUN apt-get update && apt-get install -y --no-install-recommends nginx libmagic1 libffi8 libexpat1 libsqlite3-0 liblzma5 libbz2-1.0 libreadline8t64 libstdc++6 && rm -rf /var/lib/apt/lists/* \
    && useradd -u "$RUNNER_UID" -U -M -d /app -s /bin/bash chatreader && command -v gosu
COPY --from=nodebase /usr/local/bin/node /usr/local/bin/node
COPY --from=api /usr/local/ /usr/local/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 API_INTERNAL_URL=http://127.0.0.1:8000
RUN ldconfig && python -B -c 'import sqlalchemy, fastapi, psycopg, magic, sqlite3, uvicorn, PIL, gzip, argon2' && node -v
COPY --from=web --chown=chatreader:chatreader /src/apps/web/.next/standalone /front/
COPY --from=web --chown=chatreader:chatreader /src/apps/web/.next/static /front/apps/web/.next/static
COPY --from=web --chown=chatreader:chatreader /src/apps/web/public /front/apps/web/public
COPY --from=api --chown=chatreader:chatreader /app/ /app/
COPY matrix.nginx.conf /etc/nginx/nginx.conf
COPY boot.sh /lab/boot.sh
COPY preload.py /lab/preload.py
ARG BUILD_REVISION
ARG TREE_SHA256
LABEL reader.matrix.source="${TREE_SHA256}" reader.matrix.revision="${BUILD_REVISION}"
WORKDIR /app
ARG READER_PYC=off
LABEL reader.matrix.pyc="${READER_PYC}"
RUN test -z "$(find app -name '*.pyc' -print -quit)" && \
    if [ "$READER_PYC" = checked ]; then \
      python -B -m compileall --invalidation-mode checked-hash -f -q -j 1 app && \
      python -B -c 'from importlib.util import cache_from_source, source_hash; from pathlib import Path; sources=list(Path("app").rglob("*.py")); assert sources; assert all(Path(cache_from_source(str(p))).read_bytes()[4:16]==bytes([3,0,0,0])+source_hash(p.read_bytes()) for p in sources); print("verified", len(sources))'; \
    else test "$READER_PYC" = off; fi
RUN test -s /front/apps/web/server.js && gosu chatreader python -B -c \
    'from app.main import app; import app.services.storage.disk_admission, app.services.adaptive_import.web_upload, app.services.extension_transfer, app.workers.import_worker, app.workers.execution_child'
ENTRYPOINT ["/bin/bash", "/lab/boot.sh"]
