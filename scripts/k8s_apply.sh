#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
k() { kubectl --context=format-guard -n format-guard "$@"; }
kubectl --context=format-guard wait --for=condition=Ready node/format-guard --timeout=600s
kubectl --context=format-guard -n kube-system rollout status daemonset/calico-node --timeout=600s
kubectl --context=format-guard -n kube-system rollout status deployment/coredns --timeout=300s
k apply -f k8s/00-namespace.yaml
k apply -f k8s/01-network.yaml
k apply -f k8s/02-services.yaml -f k8s/03-config.yaml
k create configmap postgres-init --from-file=roles.sql=docker/postgres.sql --dry-run=client -o yaml | k apply -f -
python3 scripts/k8s_secrets.py apply
k apply -f k8s/04-storage.yaml
for app in postgres minio; do k rollout status statefulset/$app --timeout=240s; done
k apply -f k8s/05-apps.yaml
k rollout status deployment --timeout=240s
k get pods,svc,pvc
