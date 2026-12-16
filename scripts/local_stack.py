"""Run five real HTTP processes on loopback; inject only each service's required secrets."""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"audit_alert": 8105, "schema_validator": 8103, "storage_router": 8104, "format_guard": 8102, "ingestion": 8101}
SERVICE_ENV = {
    "audit_alert": {"DATABASE_URL", "GUARD_AUDIT_TOKEN", "INGESTION_AUDIT_TOKEN", "VALIDATOR_AUDIT_TOKEN", "ROUTER_AUDIT_TOKEN", "AUDIT_READ_TOKEN"},
    "schema_validator": {"DATABASE_URL", "GUARD_SIGNING_KEY", "VALIDATOR_SIGNING_KEY", "GUARD_VALIDATOR_TOKEN", "RULES_ADMIN_TOKEN", "RULES_READ_TOKEN", "VALIDATOR_ROUTER_TOKEN", "VALIDATOR_AUDIT_TOKEN", "ROUTER_URL", "AUDIT_URL"},
    "storage_router": {"DATABASE_URL", "GUARD_SIGNING_KEY", "VALIDATOR_SIGNING_KEY", "GUARD_ROUTER_TOKEN", "VALIDATOR_ROUTER_TOKEN", "ROUTER_READ_TOKEN", "ROUTER_AUDIT_TOKEN", "AUDIT_URL", "MINIO_ENDPOINT", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "MINIO_SECURE", "MINIO_MAIN_BUCKET", "MINIO_QUARANTINE_BUCKET"},
    "format_guard": {"INGESTION_GUARD_TOKEN", "GUARD_VALIDATOR_TOKEN", "GUARD_ROUTER_TOKEN", "GUARD_AUDIT_TOKEN", "GUARD_SIGNING_KEY", "VALIDATOR_URL", "ROUTER_URL", "AUDIT_URL", "DOWNSTREAM_TIMEOUT_SECONDS"},
    "ingestion": {"APP_USER_TOKEN", "APP_ADMIN_TOKEN", "INGESTION_GUARD_TOKEN", "INGESTION_AUDIT_TOKEN", "AUDIT_READ_TOKEN", "ROUTER_READ_TOKEN", "RULES_ADMIN_TOKEN", "RULES_READ_TOKEN", "GUARD_URL", "VALIDATOR_URL", "ROUTER_URL", "AUDIT_URL"},
}


def load_env():
    return dict(line.split("=", 1) for line in (ROOT / ".env.integration").read_text().splitlines() if line and not line.startswith("#"))


class LocalStack:
    def __init__(self, env=None):
        self.env = env or load_env()
        self.processes, self.logs = {}, {}

    def start(self, service):
        import socket
        port = SERVICES[service]
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
        # Do not leak signing keys or storage credentials to Ingestion.
        environment = {key: value for key, value in os.environ.items()
                       if key in {"PATH", "HOME", "TMPDIR", "LANG", "SYSTEMROOT"}}
        environment.update({key: value for key, value in self.env.items() if key in SERVICE_ENV[service]})
        logdir = ROOT / ".runtime"
        logdir.mkdir(exist_ok=True, mode=0o700)
        self.logs[service] = (logdir / f"{service}.log").open("w")
        self.processes[service] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", f"services.{service}.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=environment, stdout=self.logs[service], stderr=subprocess.STDOUT)
        with httpx.Client(timeout=0.5, trust_env=False) as client:
            for _ in range(150):
                if self.processes[service].poll() is not None:
                    raise RuntimeError(f"{service} exited; inspect .runtime/{service}.log")
                try:
                    if client.get(f"http://127.0.0.1:{port}/health").status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
        raise RuntimeError(f"{service} did not become ready")

    def stop(self, service):
        process = self.processes.pop(service, None)
        if process:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            self.logs.pop(service).close()

    def __enter__(self):
        try:
            for service in SERVICES:
                self.start(service)
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        for service in list(reversed(self.processes)):
            self.stop(service)


if __name__ == "__main__":
    try:
        with LocalStack():
            print("Five services ready. Ingestion: http://127.0.0.1:8101. Ctrl+C to stop.", flush=True)
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
