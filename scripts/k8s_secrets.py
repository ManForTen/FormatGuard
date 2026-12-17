"""Generate independent local credentials and send per-component secrets via stdin."""
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
path = root / ".env.k8s"
templates = json.loads((root / "k8s/secret-keys.json").read_text())
keys = sorted(set(re.findall(r"{([A-Z_]+)}", json.dumps(templates))))
if sys.argv[1:] == ["init"]:
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        for key in keys:
            print(key, secrets.token_hex(32), sep="=", file=out)
    print("Created .env.k8s (0600)")
elif sys.argv[1:] == ["apply"]:
    if path.stat().st_mode & 0o077:
        raise SystemExit("Require chmod 600 .env.k8s")
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    if not all(re.fullmatch("[a-f0-9]{64}", values.get(k, "")) for k in keys):
        raise SystemExit("Missing or invalid credential")
    for name, template in templates.items():
        doc = dict(apiVersion="v1", kind="Secret", metadata=dict(name=name, namespace="format-guard"),
                   immutable=True, stringData={k: v.format(**values) for k, v in template.items()})
        result = subprocess.run(["kubectl", "--context=format-guard", "apply", "--server-side", "-f", "-"],
                                input=json.dumps(doc), text=True, capture_output=True)
        if result.returncode:
            raise SystemExit(f"Cannot apply {name}. Check context and original .env.k8s.")
        print(name, "Secret applied")
else:
    raise SystemExit("Usage: k8s_secrets.py init|apply")
