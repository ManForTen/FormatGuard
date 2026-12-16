"""Initialize Django's PostgreSQL schema and local accounts, without printing secrets."""
import os
import secrets
from pathlib import Path

import psycopg

from web_runtime import ROOT, environment, manage


def main():
    path = ROOT / ".env.web"
    if not path.exists():
        values = {"DJANGO_SECRET_KEY": secrets.token_hex(32), "WEB_USER_PASSWORD": secrets.token_urlsafe(24),
                  "WEB_ADMIN_PASSWORD": secrets.token_urlsafe(24)}
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write("".join(f"{key}={value}\n" for key, value in values.items()))
        print("Created .env.web (0600). Passwords are stored locally; not printed.")
    env = environment()
    with psycopg.connect(env["WEB_DATABASE_URL"]) as db:
        db.execute("CREATE SCHEMA IF NOT EXISTS formatguard_web")
    manage("migrate", "--noinput", env=env)
    manage("bootstrap_web", env=env)
    manage("collectstatic", "--noinput", env=env)
    manage("check", env=env)


if __name__ == "__main__":
    main()
