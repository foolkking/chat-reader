#!/usr/bin/env bash
# Pull one pinned Docker Official PostgreSQL image from its verified mirrors.
set -euo pipefail

digest='sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea'
sources=(
  "public.ecr.aws/docker/library/postgres:16-alpine@$digest"
  "docker.io/library/postgres:16-alpine@$digest"
)
for source in "${sources[@]}"; do
  if timeout --kill-after=10s 120s docker pull --platform linux/amd64 "$source"; then
    platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$source")
    if [[ "$platform" != linux/amd64 ]]; then
      echo "Unexpected rehearsal PostgreSQL platform: $platform" >&2
      exit 1
    fi
    docker tag "$source" postgres:16-alpine
    exit 0
  fi
  echo "Pinned PostgreSQL pull failed; trying the verified mirror: $source" >&2
done
echo 'Could not pull the pinned PostgreSQL image from either official registry.' >&2
exit 1
