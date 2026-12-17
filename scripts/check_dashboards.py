"""Verify provisioned panels and targets after running check_monitoring.py."""
import argparse
import json
import math
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PROM = "http://127.0.0.1:19090/api/v1/"
GRAFANA = "http://127.0.0.1:13000/api/"


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    args = argparse.ArgumentParser()
    args.add_argument("--end", type=int, default=int(time.time()), help="Unix timestamp")
    args.add_argument("--seconds", type=int, default=900)
    window = args.parse_args()
    env = dict(s.split("=", 1) for s in (ROOT / ".env.grafana").read_text().splitlines())
    auth = (env["admin-user"], env["admin-password"])
    with httpx.Client(timeout=30, trust_env=False) as client:
        def api(path, **params):
            return client.get(PROM + path, params=params).raise_for_status().json()["data"]

        def grafana(path):
            return client.get(GRAFANA + path, auth=auth).raise_for_status().json()

        assert client.get(GRAFANA + "search").status_code == 401
        assert grafana("datasources/uid/fg-prometheus/health")["status"] == "OK"
        print("Grafana anonymous 401, Prometheus datasource OK")
        targets = api("targets")["activeTargets"]
        for target in targets:
            print(target["health"], target["labels"]["job"], target["scrapeUrl"])
        assert targets and all(t["health"] == "up" for t in targets)
        assert {"ingestion", "format-guard", "audit-alert", "storage-router", "schema-validator",
                "node-exporter", "kubelet", "kube-state-metrics"} <= {t["labels"]["job"] for t in targets}
        for group in api("rules")["groups"]:
            for rule in group["rules"]:
                print("Rule", rule["name"], rule["health"], rule.get("state", "recording"))
                assert rule["health"] == "ok"

        print("Query window", window.end - window.seconds, window.end)
        for path in sorted((ROOT / "monitoring/dashboards").glob("*.json")):
            obj = json.loads(path.read_text())
            live = grafana("dashboards/uid/" + obj["uid"])["dashboard"]
            print(live["title"], live["uid"])
            assert len(obj["panels"]) == len(live["panels"])
            for expected, panel in zip(obj["panels"], live["panels"]):
                assert expected.get("targets") == panel.get("targets"), panel["title"]
                for target in panel.get("targets", []):
                    data = api("query_range", query=target["expr"], start=window.end - window.seconds,
                               end=window.end, step=5)["result"]
                    values = [float(v) for row in data for _, v in row["values"] if math.isfinite(float(v))]
                    assert values, panel["title"]
                    print(panel["title"], target["refId"], "series", len(data),
                          "finite values", len(values), "max", round(max(values), 5))
        for q in ['sum(rate(container_cpu_usage_seconds_total{namespace="monitoring",container!="",container!="POD"}[2m]))',
                  'sum(container_memory_working_set_bytes{namespace="monitoring",container!="",container!="POD"})/1048576',
                  'sum(kube_pod_status_ready{namespace="monitoring",condition="true"})',
                  'sum(up{app="format-guard"})']:
            print(q, [x["value"][1] for x in api("query", query=q)["result"]])


if __name__ == "__main__":
    main()
