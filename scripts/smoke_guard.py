"""Real Uvicorn/HTTP smoke test. No substitute validator, audit or storage."""

import base64
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]


def main():
    # Keep one port bound but not listening, to guarantee failed dependency connects.
    with socket.socket() as unavailable, socket.socket() as candidate:
        unavailable.bind(("127.0.0.1", 0))
        dependency_port = unavailable.getsockname()[1]
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
        candidate.close()
        env = os.environ.copy()
        for key in ("INGESTION_GUARD_TOKEN", "GUARD_VALIDATOR_TOKEN", "GUARD_ROUTER_TOKEN", "GUARD_AUDIT_TOKEN", "GUARD_SIGNING_KEY"):
            env[key] = secrets.token_hex(32)
        for key in ("VALIDATOR_URL", "ROUTER_URL", "AUDIT_URL"):
            env[key] = f"http://127.0.0.1:{dependency_port}"
        env.update(ALLOWED_FORMATS="JSON,XML,CSV,TXT", MAX_FILE_BYTES="1048576", DOWNSTREAM_TIMEOUT_SECONDS="0.2")
        with tempfile.TemporaryFile(mode="w+") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "services.format_guard.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT, env=env, stdout=log, stderr=log,
            )
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3, trust_env=False) as client:
                    for _ in range(100):
                        if process.poll() is not None:
                            raise RuntimeError("Uvicorn exited before becoming ready")
                        try:
                            health = client.get("/health")
                            if health.status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(0.05)
                    else:
                        raise RuntimeError("Uvicorn did not become ready")
                    print("PASS: real HTTP GET /health -> 200")
                    response = client.post("/internal/check", headers={"Authorization": f"Bearer {env['INGESTION_GUARD_TOKEN']}"}, json={
                        "object_id": str(uuid4()), "declared_format": "JSON",
                        "content_base64": base64.b64encode(b'{"id":1}').decode(),
                    })
                    assert response.status_code == 503, response.text
                    body = response.json()
                    assert body["verdict"]["format_result"] == "MATCH"
                    assert body["decision"] == "BLOCK" and body["destination"] == "NONE"
                    assert body["audit_delivered"] is False
                    print("PASS: real HTTP POST /internal/check -> 503, BLOCK when dependencies are absent")
                    metrics = client.get("/metrics")
                    assert metrics.status_code == 200 and "format_guard_requests_total 1.0" in metrics.text
                    print("PASS: real HTTP GET /metrics -> 200, request counted")
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
