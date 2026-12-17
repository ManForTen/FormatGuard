"""Generate independent Compose credentials without overwriting existing secrets."""
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
keys = [line.split("=", 1)[0] for line in (root / ".env.example").read_text().splitlines()
        if line.endswith("=") and line.endswith(("_PASSWORD=", "_TOKEN=", "_KEY="))
        and not line.startswith("MINIO_ACCESS_KEY=")]
with os.fdopen(os.open(root / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
    for key in keys:
        stream.write(f"{key}={secrets.token_hex(32)}\n")
print("Created .env with mode 0600")
