"""Environment and process helpers for the Django front end."""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def read_env(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))


def environment():
    integration = read_env(ROOT / ".env.integration")
    values = {key: value for key, value in os.environ.items() if key in {"PATH", "HOME", "TMPDIR", "LANG"}}
    values.update({key: value for key, value in integration.items() if key in {
        "APP_USER_TOKEN", "APP_ADMIN_TOKEN", "GUARD_URL", "VALIDATOR_URL", "ROUTER_URL", "AUDIT_URL"}})
    values.update(read_env(ROOT / ".env.web"))
    values.update(WEB_DATABASE_URL=integration["DATABASE_URL"], DJANGO_SETTINGS_MODULE="web.config.settings",
                  INGESTION_URL="http://127.0.0.1:8101", DJANGO_ALLOWED_HOSTS="127.0.0.1,localhost")
    return values


def manage(*arguments, env=None):
    subprocess.run([sys.executable, "web/manage.py", *arguments], cwd=ROOT, env=env or environment(), check=True)


class WebServer:
    def __init__(self, env=None):
        self.env = env or environment()

    def __enter__(self):
        import socket
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", 8000))
        (ROOT / ".runtime").mkdir(exist_ok=True)
        self.log = (ROOT / ".runtime/django.log").open("w")
        self.process = subprocess.Popen([sys.executable, "web/manage.py", "runserver", "127.0.0.1:8000", "--noreload"],
            cwd=ROOT, env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                for _ in range(100):
                    if self.process.poll() is not None:
                        raise RuntimeError("Django exited; inspect .runtime/django.log")
                    try:
                        if client.get("http://127.0.0.1:8000/login/").status_code == 200:
                            return self
                    except httpx.HTTPError:
                        pass
                    time.sleep(.1)
            raise RuntimeError("Django did not become ready")
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.log.close()
