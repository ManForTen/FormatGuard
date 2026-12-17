"""Destructive only to availability: stops services briefly, retains all test data."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID

import httpx

ROOT = Path(__file__).resolve().parents[1]
APIS = ["ingestion", "format-guard", "schema-validator", "storage-router", "audit-alert"]
CASES = [
    ("tc01_valid.json", "JSON", "MATCH", "VALID", "MAIN"),
    ("tc02_xml_as_json.json", "XML", "BLOCK", "NOT_RUN", "QUARANTINE"),
    ("tc03_unknown.dat", None, "BLOCK", "NOT_RUN", "QUARANTINE"),
    ("tc04_invalid_schema.json", "JSON", "MATCH", "INVALID", "QUARANTINE"),
]


def compose(*args):
    return subprocess.check_output(["docker", "compose", *args], cwd=ROOT, text=True, timeout=160).strip()


def sql(query):
    return compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "formatguard", "-Atc", query)


def verify_object(key, destination, digest):
    code = """
import os, hashlib, sys
from minio import Minio
from minio.error import S3Error
key, expected, digest = sys.argv[1:]
client = Minio('minio:9000', os.environ['MINIO_ACCESS_KEY'], os.environ['MINIO_SECRET_KEY'], secure=False)
for target in ['MAIN', 'QUARANTINE']:
    try:
        stream = client.get_object('formatguard-' + target.lower(), key)
    except S3Error as exc:
        assert target != expected and exc.code in ('NoSuchKey', 'NoSuchObject'), exc.code
    else:
        assert target == expected
        assert hashlib.sha256(stream.read()).hexdigest() == digest
        stream.close()
        stream.release_conn()
"""
    compose("exec", "-T", "storage-router", "python", "-c", code, key, destination, digest)


def check_stack(port):
    rows = [json.loads(line) for line in compose("ps", "--format", "json").splitlines()]
    assert {row["Service"] for row in rows} == set(APIS + ["web", "postgres", "minio"])
    for row in rows:
        assert row["Health"] == "healthy", row["Service"]
        bindings = json.loads(subprocess.check_output(
            ["docker", "inspect", "--format", "{{json .HostConfig.PortBindings}}", row["ID"]]))
        if row["Service"] == "web":
            assert bindings == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": port}]}
        else:
            assert not bindings
    code = """
import httpx, os, sys
assert os.getuid() != 0
with httpx.Client(trust_env=False) as c:
    for name in sys.argv[1:]:
        url = 'http://' + name + ':8000'
        assert c.get(url + '/health').json()['status'] == 'ok'
        assert '_requests_total' in c.get(url + '/metrics').raise_for_status().text
    assert c.post('http://storage-router:8000/internal/route', json={}).status_code == 401
"""
    compose("exec", "-T", "web", "python", "-c", code, *APIS)
    for service in APIS:
        assert compose("exec", "-T", service, "id", "-u") != "0"
    print("8 healthy, only web published on loopback, 6 non-root, 5 health/metrics OK, direct route 401")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    env = dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines() if "=" in line)
    port = os.getenv("WEB_PORT", env.get("WEB_PORT", "8000"))
    check_stack(port)
    with httpx.Client(base_url="http://127.0.0.1:" + port, trust_env=False, timeout=40) as client:
        client.get("/login/").raise_for_status()
        assert client.get("/static/portal/app.js").status_code == 200
        login = client.post("/login/", data={"username": "admin", "password": env["WEB_ADMIN_PASSWORD"],
                            "csrfmiddlewaretoken": client.cookies["csrftoken"]})
        assert login.status_code == 302
        client.headers["X-CSRFToken"] = client.cookies["csrftoken"]
        assert all(s["available"] for s in client.get("/ui-api/health/").json()["services"])
        saved = []
        for n, (file, actual, guard, validation, dest) in enumerate(CASES, 1):
            row = client.post(f"/ui-api/demo/TC-0{n}/").raise_for_status().json()
            key = str(UUID(row["object_id"]))
            r = row["result"]
            assert (r["verdict"]["actual_format"], r["verdict"]["format_result"],
                    r["validation_result"], r["destination"]) == (actual, guard, validation, dest)
            digest = hashlib.sha256((ROOT / "demo" / file).read_bytes()).hexdigest()
            verify_object(key, dest, digest)
            saved.append((key, dest, digest))
            print(f"TC-0{n} {key} {guard} {validation} {dest} SHA-256 OK, opposite bucket absent")
        count = "SELECT count(*) FROM fg_audit.audit_events WHERE alert AND payload->>'event'='RULE_CHANGE_DENIED'"
        before = int(sql(count))
        rules = client.get("/ui-api/rules/").raise_for_status().json()
        denied = client.post("/ui-api/demo/TC-05/").raise_for_status().json()
        assert denied["upstream_status"] == 403 and denied["audit_delivered"]
        assert int(sql(count)) == before + 1 and client.get("/ui-api/rules/").json() == rules
        print("TC-05 upstream 403, PostgreSQL alert +1, rules unchanged")
        for service in ("format-guard", "schema-validator"):
            try:
                compose("stop", service)
                response = client.post("/ui-api/demo/TC-01/")
                assert response.status_code == 503
                row = response.json()
                assert row["result"]["decision"] == "BLOCK" and row["result"]["destination"] == "NONE"
                key = str(UUID(row["object_id"]))
                verify_object(key, "NONE", "-")
                print(service, "stopped", key, "503 BLOCK, both buckets absent")
            finally:
                compose("up", "-d", "--wait", "--no-deps", service)
        compose("stop")
        compose("up", "-d", "--wait")
        check_stack(port)
        for key, dest, digest in saved:
            verify_object(key, dest, digest)
            assert sql(f"SELECT receipt->>'destination' FROM fg_router.stored_objects WHERE object_id='{key}'") == dest
            assert int(sql(f"SELECT count(*) FROM fg_audit.audit_events WHERE object_id='{key}'")) >= 4
        assert client.get("/ui-api/rules/").raise_for_status().json() == rules
        print("Restart OK: 4 objects, receipts, audit, rules and Django session persisted")


if __name__ == "__main__":
    main()
