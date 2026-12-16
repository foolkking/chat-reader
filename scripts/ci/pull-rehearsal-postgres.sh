#!/bin/sh
# Pull one pinned Docker Official PostgreSQL image from its verified mirrors.
set -eu

digest='sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea'
for registry in public.ecr.aws/docker/library docker.io/library; do
  source="$registry/postgres:16-alpine@$digest"
  if timeout --kill-after=10s 120s docker pull --platform linux/amd64 "$source"; then
    platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$source")
    if [ "$platform" != linux/amd64 ]; then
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
