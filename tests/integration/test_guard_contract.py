"""HTTP contract tests with mocked dependencies, NOT an end-to-end storage test."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from services.format_guard.app import create_app
from shared.contracts import GuardEnvelope
from shared.signing import verify_verdict


class Dependencies:
    def __init__(self, settings, failure=None, invalid=False):
        self.settings, self.failure, self.invalid = settings, failure, invalid
        self.calls = []

    def __call__(self, request):
        body = json.loads(request.content)
        path = request.url.path
        self.calls.append((path, body))
        if self.failure == path:
            raise httpx.ConnectError("Dependency unavailable")
        if path == "/internal/events":
            assert request.headers["authorization"] == f"Bearer {self.settings.audit_token}"
            return httpx.Response(201, json={"saved": True})
        envelope = GuardEnvelope.model_validate(body)
        assert verify_verdict(envelope.verdict, envelope.signature, self.settings.signing_key)
        validator = path == "/internal/validate"
        token = self.settings.validator_token if validator else self.settings.router_token
        assert request.headers["authorization"] == f"Bearer {token}"
        if not validator:
            assert envelope.verdict.format_result == "BLOCK"
        return httpx.Response(200, json={
            "object_id": str(envelope.object.object_id), "sha256": envelope.verdict.sha256,
            "validation_result": ("INVALID" if self.invalid else "VALID") if validator else "NOT_RUN",
            "destination": "MAIN" if validator and not self.invalid else "QUARANTINE",
            "reason": "SCHEMA_INVALID" if self.invalid else envelope.verdict.reason,
        })


def submit(client, settings, obj):
    return client.post("/internal/check", json=obj.model_dump(mode="json"),
                       headers={"Authorization": f"Bearer {settings.ingestion_token}"})


@pytest.mark.parametrize("data,declared,path,decision", [
    (b'{"id":1}', "JSON", "/internal/validate", "STORED"),
    (b'<r/>', "JSON", "/internal/quarantine", "BLOCK"),
    (b'unknown', "TXT", "/internal/quarantine", "BLOCK"),
    (b'', "JSON", "/internal/quarantine", "BLOCK"),
    (b'a,b;c\n1,2;3', "CSV", "/internal/quarantine", "BLOCK"),
])
def test_routes_by_server_verdict(settings, make_object, data, declared, path, decision):
    dependencies = Dependencies(settings)
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        response = submit(client, settings, make_object(data, declared))
    assert response.status_code == 200
    assert response.json()["decision"] == decision
    assert [p for p, _ in dependencies.calls] == ["/internal/events", path]


def test_invalid_schema_receipt(settings, make_object):
    with TestClient(create_app(settings, httpx.MockTransport(Dependencies(settings, invalid=True)))) as client:
        result = submit(client, settings, make_object()).json()
    assert result["verdict"]["format_result"] == "MATCH"
    assert result["validation_result"] == "INVALID"
    assert result["destination"] == "QUARANTINE"


@pytest.mark.parametrize("failure", ["/internal/validate", "/internal/quarantine", "/internal/events"])
def test_dependency_failure(settings, make_object, failure):
    dependencies = Dependencies(settings, failure=failure)
    data = b'unknown' if failure == "/internal/quarantine" else b'{}'
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        response = submit(client, settings, make_object(data))
    assert response.json()["decision"] == "BLOCK"
    assert response.json()["destination"] != "MAIN"
    if failure == "/internal/events":
        assert not response.json()["audit_delivered"]
        assert "/internal/validate" not in [p for p, _ in dependencies.calls]
    else:
        assert response.status_code == 503


def test_tc05_rule_change_denied_and_event_sent(settings):
    dependencies = Dependencies(settings)
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        response = client.put("/internal/rules", json={"allow_unknown": True})
    assert response.status_code == 403
    assert dependencies.calls[0][1]["event"] == "RULE_CHANGE_DENIED"


def test_cannot_inject_verdict(settings, make_object):
    dependencies = Dependencies(settings)
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        payload = make_object().model_dump(mode="json")
        payload["format_result"] = "MATCH"
        response = client.post("/internal/check", json=payload, headers={"Authorization": f"Bearer {settings.ingestion_token}"})
    assert response.status_code == 422
    assert not dependencies.calls


def test_unauthorized(settings, make_object):
    dependencies = Dependencies(settings)
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        response = client.post("/internal/check", json=make_object().model_dump(mode="json"))
    assert response.status_code == 401
    assert [p for p, _ in dependencies.calls] == ["/internal/events"]


def test_body_limit_even_without_content_length(settings):
    dependencies = Dependencies(settings)
    with TestClient(create_app(settings, httpx.MockTransport(dependencies))) as client:
        response = client.post("/internal/check", content=iter([b'x' * 1_500_000]),
                               headers={"Authorization": f"Bearer {settings.ingestion_token}"})
    assert response.status_code == 413
    assert not dependencies.calls


def test_invalid_base64(settings, make_object):
    with TestClient(create_app(settings, httpx.MockTransport(Dependencies(settings)))) as client:
        payload = make_object().model_dump(mode="json")
        payload["content_base64"] = "not base64!"
        response = client.post("/internal/check", json=payload, headers={"Authorization": f"Bearer {settings.ingestion_token}"})
    assert response.status_code == 422


def test_health_and_metrics(settings, make_object):
    with TestClient(create_app(settings, httpx.MockTransport(Dependencies(settings)))) as client:
        assert client.get("/health").status_code == 200
        submit(client, settings, make_object())
        submit(client, settings, make_object(b'unknown'))
        metrics = client.get("/metrics").text
    assert "format_guard_requests_total 2.0" in metrics
    assert "format_guard_accepted_total 1.0" in metrics
    assert 'format_guard_blocked_total{reason="UNKNOWN"} 1.0' in metrics
    assert "format_guard_unknown_total 1.0" in metrics
    assert "format_guard_errors_total" in metrics
    assert "format_guard_duration_seconds_count 2.0" in metrics


def test_reject_forged_main_receipt(settings, make_object):
    base = Dependencies(settings)

    def dishonest(request):
        response = base(request)
        if request.url.path == "/internal/quarantine":
            body = response.json()
            body.update(destination="MAIN", validation_result="VALID")
            return httpx.Response(200, json=body)
        return response

    with TestClient(create_app(settings, httpx.MockTransport(dishonest))) as client:
        response = submit(client, settings, make_object(b'unknown'))
    assert response.status_code == 503
    assert response.json()["decision"] == "BLOCK"
