import os
import sys
from pathlib import Path

import httpx
import pytest
from minio import Minio

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from local_stack import LocalStack, load_env


@pytest.fixture(scope="session")
def stack():
    if os.getenv("RUN_E2E") != "1":
        pytest.skip("Set RUN_E2E=1 and start real PostgreSQL/MinIO; see docs/STAGE_2.md")
    with LocalStack(load_env()) as running:
        yield running


@pytest.fixture(scope="session")
def storage(stack):
    return Minio(stack.env["MINIO_ENDPOINT"], access_key=stack.env["MINIO_ACCESS_KEY"], secret_key=stack.env["MINIO_SECRET_KEY"], secure=False)


@pytest.fixture
def api(stack):
    with httpx.Client(base_url="http://127.0.0.1:8101", headers={"Authorization": f"Bearer {stack.env['APP_USER_TOKEN']}"}, timeout=30, trust_env=False) as client:
        yield client
