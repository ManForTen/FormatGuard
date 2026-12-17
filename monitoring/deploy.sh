#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .runtime
export PATH="$PWD/.runtime:$PATH"
k() { kubectl --context=format-guard "$@"; }
mon() { k -n monitoring "$@"; }
k get namespace format-guard >/dev/null
k get node format-guard >/dev/null
chart=.runtime/stack.tgz
if [[ ! -s $chart ]]; then
  curl -fsSL --retry 3 https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-96.6.0/kube-prometheus-stack-96.6.0.tgz -o "$chart"
fi
echo "126cc78bfd5fc34bd54e1d4532338cc0d17109b0ac279511d77153233c50e8ba  $chart" | shasum -a 256 -c -
k create namespace monitoring --dry-run=client -o yaml | k apply -f -
k apply -f monitoring/network.yaml
# Obtain the public issuing CA from the trusted local Docker node, never via an unverified endpoint.
docker exec format-guard sh -ec '
  cert=/var/lib/kubelet/pki/kubelet.crt
  openssl verify -CAfile "$cert" -verify_hostname format-guard "$cert" >&2
  awk "/BEGIN CERTIFICATE/{n++} n==2{print} /END CERTIFICATE/ && n==2{exit}" "$cert"
' > .runtime/kubelet-ca.pem
openssl x509 -in .runtime/kubelet-ca.pem -noout -checkend 0
mon create configmap kubelet-ca --from-file=ca.crt=.runtime/kubelet-ca.pem --dry-run=client -o yaml | mon apply -f -
if [[ ! -f .env.grafana ]]; then
  if [[ -n $(mon get secret fg-grafana-admin --ignore-not-found -o name) ]]; then
    echo "Restore .env.grafana before redeploying" >&2
    exit 1
  fi
  (umask 077; set -C; printf 'admin-user=admin\nadmin-password=%s\n' "$(openssl rand -hex 32)" > .env.grafana)
fi
mon create secret generic fg-grafana-admin --from-env-file=.env.grafana --dry-run=client -o yaml | mon apply --server-side -f -
mon create configmap fg-dashboards --from-file=monitoring/dashboards --dry-run=client -o yaml | mon apply -f -
helm upgrade --install fg "$chart" --kube-context format-guard -n monitoring -f monitoring/values.yaml --timeout 12m --hide-notes
k -n format-guard label service ingestion format-guard schema-validator storage-router audit-alert fg-metrics=enabled --overwrite
mon apply -f monitoring/services.yaml
mon apply -f monitoring/rules.yaml
