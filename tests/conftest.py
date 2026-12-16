import base64
import secrets
from uuid import uuid4

import pytest

from services.format_guard.config import Settings
from shared.contracts import ObjectRequest


@pytest.fixture
def settings():
    return Settings(**{name: secrets.token_hex(32) for name in (
        "ingestion_token", "validator_token", "router_token", "audit_token", "signing_key"
    )})


@pytest.fixture
def make_object():
    def make(data=b'{"id":1,"name":"Example"}', declared="JSON", filename="object"):
        return ObjectRequest(object_id=uuid4(), declared_format=declared, filename=filename,
                             content_base64=base64.b64encode(data).decode())
    return make
