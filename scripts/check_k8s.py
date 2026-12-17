"""Disruptive checks for the dedicated Minikube lab. Preserve PVCs and restore replicas."""
import hashlib
import json
import subprocess
import time
from uuid import UUID

import httpx

from check_compose import APIS, CASES, ROOT

K = ["kubectl", "--context=format-guard", "-n", "format-guard"]
GUARD = "format-guard"


def run(*args):
    return subprocess.check_output([*K, *args], text=True, timeout=220).strip()


def execute(target, *command):
    return run("exec", target, "--", *command)


def sql(query):
    return execute("postgres-0", "psql", "-U", "postgres", "-d", "formatguard", "-Atc", query)


def verify(key, target, sha):
    code = """
import hashlib, os, sys
from minio import Minio
from minio.error import S3Error
client = Minio('minio:9000', os.environ['MINIO_ACCESS_KEY'], os.environ['MINIO_SECRET_KEY'], secure=False)
key, target, sha = sys.argv[1:]
for dest in ['MAIN', 'QUARANTINE']:
    try:
        stream = client.get_object('formatguard-' + dest.lower(), key)
    except S3Error as exc:
        assert dest != target and exc.code in ('NoSuchKey', 'NoSuchObject'), exc.code
    else:
        assert dest == target
        assert hashlib.sha256(stream.read()).hexdigest() == sha
        stream.close()
        stream.release_conn()
"""
    execute("deploy/storage-router", "python", "-c", code, key, target, sha)
    receipt = sql(f"SELECT receipt->>'destination' FROM fg_router.stored_objects WHERE object_id='{key}'")
    assert receipt == ("" if target == "NONE" else target)
    events = int(sql(f"SELECT count(*) FROM fg_audit.audit_events WHERE object_id='{key}'"))
    assert events >= (1 if target == "NONE" else 4)
    print(key, target, "bucket contents and receipt OK, audit rows", events, "sha256", sha)


def ready(app, count):
    for _ in range(90):
        pods = json.loads(run("get", "pod", "-l", "app=" + app, "-o", "json"))["items"]
        names = {p["metadata"]["name"] for p in pods if not p["metadata"].get("deletionTimestamp")
                 and any(x["type"] == "Ready" and x["status"] == "True" for x in p["status"].get("conditions", []))}
        if len(pods) == len(names) == count:
            print(app, count, sorted(names))
            return names
        time.sleep(2)
    raise TimeoutError(app)


def scale(app, count):
    print(run("scale", "deployment/" + app, "--replicas=" + str(count)))
    return ready(app, count)


def network():
    code = """
import socket, sys, httpx
with httpx.Client(trust_env=False) as c:
    for app in sys.argv[1:]:
        url = 'http://' + app + ':8000'
        assert c.get(url + '/health').json()['status'] == 'ok'
        assert '_requests_total' in c.get(url + '/metrics').raise_for_status().text
        print(app, 'health and metrics OK')
    assert c.post('http://storage-router:8000/internal/route', json={}).status_code == 401
    print('unauthenticated route 401')
"""
    print(execute("deploy/web", "python", "-c", code, *APIS))
    for src, dst, port, allowed in [
        ("storage-router", "minio", 9000, True), ("web", "postgres", 5432, True),
        ("web", "minio", 9000, False), ("ingestion", "postgres", 5432, False),
        ("format-guard", "minio", 9000, False), ("audit-alert", "ingestion", 8000, False),
    ]:
        result = execute("deploy/" + src, "python", "-c", """
import socket, sys
addr = socket.gethostbyname(sys.argv[1])
try:
    socket.create_connection((addr, int(sys.argv[2])), 3).close()
except TimeoutError:
    print('timeout')
else:
    print('connected')
""", dst, str(port))
        print(src, dst, port, result)
        assert result == ("connected" if allowed else "timeout")


def case(client, n):
    file, actual, guard, validation, dest = CASES[n-1]
    row = client.post(f"/ui-api/demo/TC-0{n}/").raise_for_status().json()
    key = str(UUID(row["object_id"]))
    result = row["result"]
    assert (result["verdict"]["actual_format"], result["verdict"]["format_result"],
            result["validation_result"], result["destination"]) == (actual, guard, validation, dest)
    digest = hashlib.sha256((ROOT / "demo" / file).read_bytes()).hexdigest()
    print(f"TC-0{n}", actual, guard, validation)
    verify(key, dest, digest)
    return key, dest, digest


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    for args in [("nodes",), ("ns", "format-guard"), ("pods,deploy,sts,svc,pvc,networkpolicy",)]:
        print(run("get", *args))
    for app in (GUARD, "schema-validator"):
        ready(app, 1)
    network()
    env = dict(s.split("=", 1) for s in (ROOT / ".env.k8s").read_text().splitlines())
    with httpx.Client(base_url="http://127.0.0.1:18080", trust_env=False, timeout=40) as c:
        c.get("/login/").raise_for_status()
        assert c.post("/login/", data={"username": "admin", "password": env["WEB_ADMIN_PASSWORD"],
                      "csrfmiddlewaretoken": c.cookies["csrftoken"]}).status_code == 302
        c.headers["X-CSRFToken"] = c.cookies["csrftoken"]
        assert all(s["available"] for s in c.get("/ui-api/health/").json()["services"])
        saved = [case(c, n) for n in range(1, 5)]
        count = "SELECT count(*) FROM fg_audit.audit_events WHERE alert AND payload->>'event'='RULE_CHANGE_DENIED'"
        before = int(sql(count))
        rules = c.get("/ui-api/rules/").raise_for_status().json()
        denied = c.post("/ui-api/demo/TC-05/").raise_for_status().json()
        assert denied["upstream_status"] == 403 and denied["audit_delivered"]
        assert int(sql(count)) == before + 1 and c.get("/ui-api/rules/").json() == rules
        print("TC-05 upstream 403, PostgreSQL alert +1, rules unchanged")
        for app in (GUARD, "schema-validator"):
            try:
                scale(app, 0)
                response = c.post("/ui-api/demo/TC-01/")
                assert response.status_code == 503
                row = response.json()
                assert row["result"]["decision"] == "BLOCK" and row["result"]["destination"] == "NONE"
                print(app, "503 BLOCK")
                verify(str(UUID(row["object_id"])), "NONE", "-")
            finally:
                scale(app, 1)
        try:
            old = scale(GUARD, 3)
            case(c, 1)
            victim = sorted(old)[0]
            print(run("delete", "pod", victim, "--timeout=90s"))
            new = ready(GUARD, 3)
            assert victim not in new and len(new - old) == 1
            print("replacement", new - old)
            case(c, 1)
        finally:
            scale(GUARD, 1)
        for app in ("postgres", "minio"):
            resource = "statefulset/" + app
            uid = run("get", "pod", app + "-0", "-o", "jsonpath={.metadata.uid}")
            print(run("rollout", "restart", resource))
            print(run("rollout", "status", resource, "--timeout=180s"))
            assert uid != run("get", "pod", app + "-0", "-o", "jsonpath={.metadata.uid}")
        for item in saved:
            verify(*item)
        assert c.get("/ui-api/rules/").raise_for_status().json() == rules
        case(c, 1)
        print("Persistence OK")
        print(run("get", "pods,pvc"))


if __name__ == "__main__":
    main()
