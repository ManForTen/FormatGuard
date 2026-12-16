"""Generate local test secrets once; never print them or overwrite existing files."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = ["INGESTION_GUARD_TOKEN", "GUARD_VALIDATOR_TOKEN", "GUARD_ROUTER_TOKEN", "GUARD_AUDIT_TOKEN",
        "GUARD_SIGNING_KEY", "VALIDATOR_SIGNING_KEY", "VALIDATOR_ROUTER_TOKEN", "INGESTION_AUDIT_TOKEN",
        "VALIDATOR_AUDIT_TOKEN", "ROUTER_AUDIT_TOKEN", "AUDIT_READ_TOKEN", "ROUTER_READ_TOKEN",
        "RULES_ADMIN_TOKEN", "RULES_READ_TOKEN", "APP_USER_TOKEN", "APP_ADMIN_TOKEN", "POSTGRES_PASSWORD", "MINIO_SECRET_KEY"]


def main():
    path = ROOT / ".env.integration"
    values = {key: secrets.token_hex(32) for key in KEYS}
    values.update(MINIO_ACCESS_KEY="formatguard-test", POSTGRES_PORT="55432", MINIO_PORT="59000",
                  MINIO_ENDPOINT="127.0.0.1:59000", MINIO_SECURE="false",
                  DATABASE_URL=f"postgresql://formatguard:{values['POSTGRES_PASSWORD']}@127.0.0.1:55432/formatguard",
                  GUARD_URL="http://127.0.0.1:8102", VALIDATOR_URL="http://127.0.0.1:8103",
                  ROUTER_URL="http://127.0.0.1:8104", AUDIT_URL="http://127.0.0.1:8105")
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write("".join(f"{key}={value}\n" for key, value in values.items()))
    print("Created .env.integration (0600); secrets omitted")


if __name__ == "__main__":
    main()
