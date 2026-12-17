"""Small closed-loop Django experiment for the existing format-guard Minikube lab."""
import argparse
import asyncio
import csv
import hashlib
import json
import math
import statistics as stats
import subprocess
import time
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from check_k8s import CASES, GUARD, K, ROOT, execute, ready, scale, sql, verify
from check_monitoring import PROM, query, targets, wait_for

BASE = "http://127.0.0.1:18080"
FILES = [(ROOT / "demo" / case[0]).read_bytes() for case in CASES]


def save(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def latency(values):
    values = sorted(values)
    if not values:
        return dict(mean_ms=None, p50_ms=None, p95_ms=None)
    return dict(mean_ms=stats.mean(values), p50_ms=stats.median(values),
                p95_ms=values[math.ceil(0.95 * len(values)) - 1])


async def login(client):
    env = dict(x.split("=", 1) for x in (ROOT / ".env.k8s").read_text().splitlines())
    (await client.get("/login/")).raise_for_status()
    response = await client.post("/login/", data={"username": "user", "password": env["WEB_USER_PASSWORD"],
                                                 "csrfmiddlewaretoken": client.cookies["csrftoken"]})
    assert response.status_code == 302
    client.headers["X-CSRFToken"] = client.cookies["csrftoken"]
    assert all(s["available"] for s in (await client.get("/ui-api/health/")).json()["services"])


async def batch(client, n, level, trial, size):
    gate = asyncio.Semaphore(level)
    jobs = [(i % 4, str(uuid4())) for i in range(size)]

    async def upload(i, name):
        _, actual, guard, validation, dest = CASES[i]
        row = dict(replicas=n, parallel=level, trial=trial, case=i+1, upload=name,
                   object_id="", status=0, ms=None, outcome="unfinished", destination="", error="")
        async with gate:
            start = time.perf_counter()
            try:
                response = await client.post(
                    "/ui-api/upload/", data={"declared_format": "JSON"},
                    files={"file": (name+".json", FILES[i], "application/octet-stream")},
                )
                row.update(status=response.status_code, ms=(time.perf_counter()-start)*1000, outcome="technical")
                data = response.json()
                row["object_id"] = str(UUID(data["object_id"]))
                result = data["result"]
                row["destination"] = result["destination"]
                if response.status_code == 200:
                    v = result["verdict"]
                    expected = (actual, guard, validation, dest, "STORED" if i == 0 else "BLOCK")
                    got = (v["actual_format"], v["format_result"], result["validation_result"],
                           result["destination"], result["decision"])
                    row["outcome"] = "correct" if got == expected else "wrong"
                else:
                    if n == 0:
                        assert result["decision"] == "BLOCK"
                    row["error"] = result.get("processing_reason", "HTTP failure")
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                row["error"] = type(exc).__name__
        return row

    epoch = time.time()
    start = time.perf_counter()
    rows = await asyncio.gather(*(upload(*job) for job in jobs))
    seconds = time.perf_counter()-start
    completed = [r["ms"] for r in rows if r["ms"] is not None]
    summary = dict(replicas=n, parallel=level, trial=trial, start_unix=epoch, seconds=seconds,
                   sent=size, completed=len(completed), rps=len(completed)/seconds,
                   **latency(completed), technical=sum(r["outcome"] == "technical" for r in rows),
                   unfinished=size-len(completed), wrong=sum(r["outcome"] == "wrong" for r in rows),
                   correct=sum(r["outcome"] == "correct" for r in rows),
                   main=sum(r["destination"] == "MAIN" for r in rows),
                   quarantine=sum(r["destination"] == "QUARANTINE" for r in rows))
    print(time.strftime("%T"), json.dumps(summary), flush=True)
    return summary, rows


def verify_batch(rows):
    keys = [str(UUID(row["object_id"])) for row in rows]
    assert len(set(keys)) == len(rows) == len({row["upload"] for row in rows})
    assert all(row["outcome"] == "correct" for row in rows)
    expected = [(r["object_id"], r["destination"], hashlib.sha256(FILES[r["case"]-1]).hexdigest()) for r in rows]
    check_buckets(expected)
    check_receipts(rows, keys, expected)
    print("Verified", len(keys), "unique UUIDs, both buckets, SHA-256, receipts and audit", flush=True)


def check_buckets(expected):
    # Verify both buckets and the byte digest from the existing Router Pod.
    program = """
import hashlib, json, os, sys
from minio import Minio
from minio.error import S3Error
client = Minio('minio:9000', os.environ['MINIO_ACCESS_KEY'], os.environ['MINIO_SECRET_KEY'], secure=False)
for key, expected, digest in json.load(sys.stdin):
    for bucket in ['MAIN', 'QUARANTINE']:
        try:
            stream = client.get_object('formatguard-'+bucket.lower(), key)
        except S3Error as exc:
            assert bucket != expected and exc.code in ('NoSuchKey', 'NoSuchObject'), (key,bucket,exc.code)
        else:
            assert bucket == expected and hashlib.sha256(stream.read()).hexdigest() == digest, key
            stream.close()
            stream.release_conn()
"""
    subprocess.run([*K, "exec", "-i", "deploy/storage-router", "-c", "storage-router", "--", "python", "-c", program],
                   input=json.dumps(expected), text=True, timeout=180, check=True)


def check_receipts(rows, keys, expected):
    for offset in range(0, len(keys), 80):
        ids = ",".join(f"'{k}'" for k in keys[offset:offset+80])
        raw = sql(f"""SELECT s.object_id, s.sha256, s.receipt->>'destination', s.receipt->>'validation_result',
          string_agg((e.payload->>'event')||':'||(e.payload->>'result'), ',')
          FROM fg_router.stored_objects s JOIN fg_audit.audit_events e ON s.object_id=e.object_id
          WHERE s.object_id IN ({ids}) GROUP BY s.object_id,s.sha256,s.receipt""")
        db = {parts[0]: parts[1:] for parts in (line.split('|') for line in raw.splitlines())}
        for row, (key, dest, sha) in zip(rows[offset:offset+80], expected[offset:offset+80]):
            _, _, guard, validation, _ = CASES[row["case"]-1]
            digest, stored, schema, events = db[key]
            assert (digest, stored, schema) == (sha, dest, validation), key
            events = events.split(",")
            assert "FORMAT_CHECKED:"+guard in events and "UPLOAD_RECEIVED:INFO" in events
            assert "OBJECT_ROUTED:"+("STORED" if dest == "MAIN" else "BLOCK") in events
            assert [v for v in events if v.startswith("SCHEMA_CHECKED:")] == (
                [] if validation == "NOT_RUN" else ["SCHEMA_CHECKED:"+validation])


def snapshot():
    return {r["metric"]["pod"]: float(r["value"][1]) for r in query(
        'format_guard_requests_total{namespace="format-guard"}')}


def sample(n, level, end, pods, baseline):
    sel = '{namespace="format-guard",container="format-guard",pod=~"'+'|'.join(sorted(pods))+'"}'
    def series(expr):
        data = httpx.get(PROM+"query", params={"query":expr,"time":end}, trust_env=False,
                         timeout=20).raise_for_status().json()["data"]["result"]
        return {r["metric"].get("pod",""): float(r["value"][1]) for r in data}

    cpu = series("sum by(pod)(rate(container_cpu_usage_seconds_total"+sel+"[60s])) * 1000")
    ram = series("sum by(pod)(avg_over_time(container_memory_working_set_bytes"+sel+"[60s]))/1048576")
    assert set(cpu) == set(ram) == pods, (cpu, ram, pods)
    after = snapshot()
    details = [dict(replicas=n, parallel=level, pod=p, cpu_m=cpu[p], ram_mib=ram[p],
                    checks=after[p]-baseline[p]) for p in sorted(pods)]
    print("Resource window", end-60, end, details, flush=True)
    total = sum(d["checks"] for d in details)
    result = dict(replicas=n, parallel=level, end_unix=end, checks=total,
                  cpu_m=sum(cpu.values()), ram_mib=sum(ram.values()),
                  node_cpu_pct=series('100*(1-avg(rate(node_cpu_seconds_total{mode="idle"}[60s])))')[""],
                  node_ram_mib=series('sum(avg_over_time(node_memory_MemTotal_bytes[60s])'
                                      '-avg_over_time(node_memory_MemAvailable_bytes[60s]))/1048576')[""])
    return result, details


async def experiment(client, path):
    groups, raw, resources, pod_data = [], [], [], []
    try:
        for n in (1, 3):
            pods = ready(GUARD, 1) if n == 1 else scale(GUARD, 3)
            wait_for(f"{n} Guard UP", lambda: targets(n) and set(snapshot()) == pods)
            _, warm = await batch(client, n, 4, 0, 4)
            verify_batch(warm)
            raw.extend(warm)
            for level in (1, 5, 10):
                await asyncio.sleep(21)
                baseline = snapshot()
                assert set(baseline) == pods and targets(n)
                begin = time.time()
                for trial in range(1, 4):
                    await asyncio.sleep(max(0, begin+(trial-1)*11-time.time()))
                    summary, rows = await batch(client, n, level, trial, 24)
                    groups.append(summary)
                    raw.extend(rows)
                    save(path/"requests.csv", raw)
                    save(path/"results.csv", groups)
                    if summary["wrong"] or summary["technical"] or summary["unfinished"]:
                        raise RuntimeError("Unexpected response; stop and inspect requests.csv")
                assert time.time()-begin < 32, "Measurement exceeded reserved time"
                await asyncio.sleep(max(0, begin+47-time.time()))
                result, details = sample(n, level, begin+44, pods, baseline)
                resources.append(result)
                pod_data.extend(details)
                save(path/"resources.csv", resources)
                save(path/"pods.csv", pod_data)
                print(result, flush=True)
                assert targets(n) and result["checks"] == 72
    finally:
        if int(json.loads(subprocess.check_output([*K, "get", "deploy", GUARD, "-o", "json"]))
               ["spec"]["replicas"]) != 1:
            scale(GUARD, 1)
    verify_batch(raw)
    print("All batches verified. One replica restored.")


async def controls(client, path):
    key = str(uuid4())
    code = """
import httpx, os, sys
r = httpx.post('http://storage-router:8000/internal/route',
               headers={'Authorization': 'Bearer '+os.environ['APP_USER_TOKEN']},
               json={'object_id':sys.argv[1], 'format_result':'MATCH', 'validation_result':'VALID'})
print(r.status_code)
"""
    assert execute("deploy/web", "python", "-c", code, key) == "401"
    print("Direct Router with user role and client-supplied flags: 401", key)
    check_buckets([(key, "NONE", "-")])
    assert sql(f"SELECT count(*) FROM fg_router.stored_objects WHERE object_id='{key}'") == "0"
    print("No object or receipt for the untrusted request")
    try:
        scale(GUARD, 0)
        _, rows = await batch(client, 0, 4, 0, 4)
        save(path/"outage.csv", rows)
        for row in rows:
            assert row["status"] == 503 and row["destination"] == "NONE" and row["error"] and row["outcome"] == "technical"
            verify(str(UUID(row["object_id"])), "NONE", "-")
        print("Fail Closed: 503 BLOCK, no receipt, absent from both buckets")
    finally:
        scale(GUARD, 1)
    wait_for("Guard restored", lambda: targets(1))
    _, rows = await batch(client, 1, 1, 0, 1)
    verify_batch(rows)
    print("Recovery: MAIN OK")


async def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--controls", action="store_true", help="Temporarily stop Guard to verify Fail Closed")
    mode.add_argument("--experiment", action="store_true", help="Run 1 and 3 replicas; default is four uploads")
    parser.add_argument("--output", type=Path, default=ROOT / ".runtime" / ("load-"+str(uuid4())))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    print("Output", args.output)
    ready(GUARD, 1)
    async with httpx.AsyncClient(base_url=BASE, timeout=45, trust_env=False) as client:
        await login(client)
        if args.controls:
            await controls(client, args.output)
            return
        if not args.experiment:
            _, rows = await batch(client, 1, 1, 0, 4)
            save(args.output / "pilot.csv", rows)
            verify_batch(rows)
            return
        await experiment(client, args.output)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    asyncio.run(main())
