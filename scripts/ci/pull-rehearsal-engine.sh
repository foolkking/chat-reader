#!/usr/bin/env bash
set -euo pipefail

# Both registries carry this exact Docker Official Image index.
pin='docker:27-dind@sha256:aa3df78ecf320f5fafdce71c659f1629e96e9de0968305fe1de670e0ca9176ce'
for registry in public.ecr.aws/docker/library docker.io/library; do
  image="$registry/$pin"
  if timeout --kill-after=10s 120s docker pull --platform linux/amd64 "$image" >&2; then
    platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")
    if [[ "$platform" != linux/amd64 ]]; then
      echo "Unexpected rehearsal engine platform: $platform" >&2
      exit 1
    fi
    printf '%s\n' "$image"
    exit 0
  fi
done
echo 'Could not pull the pinned rehearsal engine from either official registry.' >&2
exit 1
