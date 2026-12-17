#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mk=${MINIKUBE:-minikube}
if [ "${1:-}" = build ]; then
    docker compose build
    docker image inspect postgres:16-alpine >/dev/null 2>&1 || docker pull postgres:16-alpine
fi
for component in postgres minio audit-alert storage-router schema-validator format-guard ingestion web; do
    image=formatguard-$component:stage5-v1
    source=formatguard-$component:latest
    if [ "$component" = postgres ]; then source=postgres:16-alpine; fi
    docker tag "$source" "$image"
    "$mk" -p format-guard image load --daemon --overwrite=true "$image"
done
