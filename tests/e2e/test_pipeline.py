import base64
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from minio.error import S3Error

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]


def upload(api, filename, declared, **kwargs):
    return api.post("/api/upload", files={"file": (filename, (ROOT / "demo" / filename).read_bytes(), "application/octet-stream")},
                    data={"declared_format": declared, "metadata": '{"source":"e2e"}'}, **kwargs)


def assert_absent(storage, destination, object_id):
    with pytest.raises(S3Error) as error:
        storage.stat_object("formatguard-" + destination, object_id)
    assert error.value.code in {"NoSuchKey", "NoSuchObject"}


@pytest.mark.parametrize("case,filename,declared,actual,validation,destination", [
    ("TC-01", "tc01_valid.json", "JSON", "JSON", "VALID", "MAIN"),
    ("TC-02", "tc02_xml_as_json.json", "JSON", "XML", "NOT_RUN", "QUARANTINE"),
    ("TC-03", "tc03_unknown.dat", "TXT", None, "NOT_RUN", "QUARANTINE"),
    ("TC-04", "tc04_invalid_schema.json", "JSON", "JSON", "INVALID", "QUARANTINE"),
    ("XML", "tc02_xml_as_json.json", "XML", "XML", "VALID", "MAIN"),
    ("CSV", "valid.csv", "CSV", "CSV", "VALID", "MAIN"),
    ("TXT", "valid.txt", "TXT", "TXT", "VALID", "MAIN"),
    ("AMBIGUOUS", "ambiguous.csv", "CSV", None, "NOT_RUN", "QUARANTINE"),
    ("DAMAGED", "damaged.json", "JSON", None, "NOT_RUN", "QUARANTINE"),
])
def test_pipeline_real_storage(api, stack, storage, case, filename, declared, actual, validation, destination):
    response = upload(api, filename, declared)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["verdict"]["actual_format"] == actual
    assert result["validation_result"] == validation
    assert result["destination"] == destination
    assert result["decision"] == ("STORED" if destination == "MAIN" else "BLOCK")
    object_id = result["object_id"]
    stored = storage.get_object("formatguard-" + destination.lower(), object_id)
    try:
        assert stored.read() == (ROOT / "demo" / filename).read_bytes()
    finally:
        stored.close()
        stored.release_conn()
    assert_absent(storage, "quarantine" if destination == "MAIN" else "main", object_id)
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        count = db.execute("SELECT count(*) FROM audit_events WHERE object_id=%s", (object_id,)).fetchone()[0]
        assert count >= 4
    events = api.get("/api/events", params={"object_id": object_id}).json()["items"]
    assert any(e["payload"]["event"] == "OBJECT_ROUTED" for e in events)
    status = api.get(f"/api/objects/{object_id}")
    assert status.status_code == 200 and status.json()["destination"] == destination


def test_tc05_denied_logged_and_admin_allowed(api, stack, storage):
    before = api.get("/api/rules").json()
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        sequence = db.execute("SELECT COALESCE(max(sequence),0) FROM audit_events").fetchone()[0]
    counts = [len(list(storage.list_objects("formatguard-" + dest))) for dest in ("main", "quarantine")]
    response = api.put("/api/rules", json={"max_value": 10, "txt_max_lines": 1000})
    assert response.status_code == 403
    assert response.json()["detail"]["audit_delivered"] is True
    assert api.get("/api/rules").json() == before
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        assert db.execute("SELECT count(*) FROM audit_events WHERE sequence>%s AND payload->>'event'='RULE_CHANGE_DENIED' AND alert", (sequence,)).fetchone()[0] == 1
    alerts = api.get("/api/alerts", params={"after": sequence}).json()["items"]
    assert any(item["payload"]["event"] == "RULE_CHANGE_DENIED" for item in alerts)
    assert counts == [len(list(storage.list_objects("formatguard-" + dest))) for dest in ("main", "quarantine")]
    headers = {"Authorization": f"Bearer {stack.env['APP_ADMIN_TOKEN']}"}
    try:
        updated = api.put("/api/rules", json={"max_value": 10, "txt_max_lines": 1000}, headers=headers)
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] > before["version"]
        result = upload(api, "tc01_valid.json", "JSON").json()
        assert result["validation_result"] == "INVALID" and result["destination"] == "QUARANTINE"
        assert_absent(storage, "main", result["object_id"])
        storage.stat_object("formatguard-quarantine", result["object_id"])
    finally:
        restored = api.put("/api/rules", json={"max_value": before["max_value"], "txt_max_lines": before["txt_max_lines"]}, headers=headers)
        assert restored.status_code == 200


def test_direct_main_bypass_rejected(api, stack, storage):
    object_id = str(uuid4())
    with httpx.Client(trust_env=False) as client:
        response = client.post("http://127.0.0.1:8104/internal/route", headers={"Authorization": f"Bearer {stack.env['APP_USER_TOKEN']}"},
                               json={"object_id": object_id, "format_result": "MATCH", "validation_result": "VALID"})
    assert response.status_code == 401
    assert_absent(storage, "main", object_id)
    assert_absent(storage, "quarantine", object_id)


def test_forged_guard_and_validator_proofs_rejected(stack, storage):
    import time
    object_id = str(uuid4())
    data = b'{"id":1,"name":"A","value":1}'
    envelope = {"object": {"object_id": object_id, "declared_format": "JSON", "content_base64": base64.b64encode(data).decode()},
        "verdict": {"object_id": object_id, "declared_format": "JSON", "actual_format": "JSON", "sha256": hashlib.sha256(data).hexdigest(),
                    "format_result": "MATCH", "reason": "FORMAT_MATCH", "policy_version": "1"}, "signature": "0" * 64}
    with httpx.Client(trust_env=False) as client:
        response = client.post("http://127.0.0.1:8103/internal/validate", headers={"Authorization": f"Bearer {stack.env['GUARD_VALIDATOR_TOKEN']}"}, json=envelope)
        assert response.status_code == 403
        payload = {"guard": envelope, "validation": {"object_id": object_id, "sha256": envelope["verdict"]["sha256"],
            "guard_signature": envelope["signature"], "actual_format": "JSON", "validation_result": "VALID", "reason": "SCHEMA_VALID",
            "rules_version": 1, "expires_at": int(time.time()) + 120}, "signature": "0" * 64}
        response = client.post("http://127.0.0.1:8104/internal/route", headers={"Authorization": f"Bearer {stack.env['VALIDATOR_ROUTER_TOKEN']}"}, json=payload)
        assert response.status_code == 403
    assert_absent(storage, "main", object_id)
    assert_absent(storage, "quarantine", object_id)


def test_idempotent_retry_and_content_conflict(api, storage):
    headers = {"Idempotency-Key": str(uuid4())}
    first = upload(api, "tc01_valid.json", "JSON", headers=headers)
    second = upload(api, "tc01_valid.json", "JSON", headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["object_id"] == second.json()["object_id"]
    conflict = api.post("/api/upload", headers=headers, files={"file": ("changed.json", b'{"id":2,"name":"Other","value":1}')}, data={"declared_format": "JSON"})
    assert conflict.status_code == 503 and conflict.json()["decision"] == "BLOCK"
    key = first.json()["object_id"]
    obj = storage.get_object("formatguard-main", key)
    try:
        assert obj.read() == (ROOT / "demo/tc01_valid.json").read_bytes()
    finally:
        obj.close()
        obj.release_conn()
    assert_absent(storage, "quarantine", key)


@pytest.mark.parametrize("service", ["format_guard", "schema_validator", "storage_router", "audit_alert"])
def test_real_service_unavailable(api, stack, storage, service):
    stack.stop(service)
    try:
        response = upload(api, "tc01_valid.json", "JSON")
        assert response.status_code == 503, response.text
        assert response.json()["decision"] == "BLOCK"
        object_id = response.json()["object_id"]
        assert_absent(storage, "main", object_id)
        assert_absent(storage, "quarantine", object_id)
    finally:
        stack.start(service)


def test_health_and_metrics_all_services(stack):
    from local_stack import SERVICES
    with httpx.Client(trust_env=False) as client:
        for port in SERVICES.values():
            assert client.get(f"http://127.0.0.1:{port}/health").status_code == 200
            metrics = client.get(f"http://127.0.0.1:{port}/metrics")
            assert metrics.status_code == 200
            assert "_requests_total" in metrics.text


def test_rules_invalid_configuration_cannot_disable_checks(api, stack):
    response = api.put("/api/rules", headers={"Authorization": f"Bearer {stack.env['APP_ADMIN_TOKEN']}"},
                       json={"max_value": 1000001, "allow_unknown": True})
    assert response.status_code == 422


def test_user_cannot_hide_rule_attempt_in_invalid_fields(api, stack):
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        sequence = db.execute("SELECT COALESCE(max(sequence),0) FROM audit_events").fetchone()[0]
    response = api.put("/api/rules", json={"allow_unknown": True, "skip_guard": True})
    assert response.status_code == 403
    alerts = api.get("/api/alerts", params={"after": sequence}).json()["items"]
    assert any(item["payload"]["event"] == "RULE_CHANGE_DENIED" for item in alerts)


def test_upload_size_limit(api):
    response = api.post("/api/upload", files={"file": ("large.txt", b'x' * (1048576 + 1))}, data={"declared_format": "TXT"})
    assert response.status_code == 413


def test_empty_file_quarantined(api, storage):
    response = api.post("/api/upload", files={"file": ("empty", b'')}, data={"declared_format": "JSON"})
    assert response.status_code == 200
    result = response.json()
    assert result["destination"] == "QUARANTINE"
    assert storage.stat_object("formatguard-quarantine", result["object_id"]).size == 0
    assert_absent(storage, "main", result["object_id"])


@pytest.mark.parametrize("attack", ["forged", "expired", "stale_rules", "changed_content"])
def test_router_requires_fresh_independent_validation(api, stack, storage, attack):
    import time
    from shared.contracts import GuardEnvelope, GuardVerdict, ObjectRequest
    from shared.signing import sign_verdict
    from shared.validation import ValidatedEnvelope, ValidationVerdict, sign_validation
    object_id = uuid4()
    data = b'{"id":1,"name":"A","value":1}'
    obj = ObjectRequest(object_id=object_id, declared_format="JSON", content_base64=base64.b64encode(data).decode())
    verdict = GuardVerdict(object_id=object_id, sha256=hashlib.sha256(data).hexdigest(), declared_format="JSON",
                           actual_format="JSON", format_result="MATCH", reason="FORMAT_MATCH")
    guard = GuardEnvelope(object=obj, verdict=verdict, signature=sign_verdict(verdict, stack.env["GUARD_SIGNING_KEY"]))
    version = api.get("/api/rules").json()["version"]
    validation = ValidationVerdict(object_id=object_id, sha256=verdict.sha256, guard_signature=guard.signature,
        actual_format="JSON", validation_result="VALID", reason="SCHEMA_VALID",
        rules_version=version + 1 if attack == "stale_rules" else version,
        expires_at=int(time.time()) - 10 if attack == "expired" else int(time.time()) + 120)
    payload = ValidatedEnvelope(guard=guard, validation=validation, signature=sign_validation(validation, stack.env["VALIDATOR_SIGNING_KEY"]))
    if attack == "forged":
        payload.signature = "0" * 64
    if attack == "changed_content":
        payload.guard.object.content_base64 = base64.b64encode(b'{"id":999}').decode()
    with httpx.Client(trust_env=False) as client:
        response = client.post("http://127.0.0.1:8104/internal/route", headers={"Authorization": f"Bearer {stack.env['VALIDATOR_ROUTER_TOKEN']}"},
                               json=payload.model_dump(mode="json"))
    assert response.status_code == (409 if attack == "stale_rules" else 403), response.text
    assert_absent(storage, "main", str(object_id))
    assert_absent(storage, "quarantine", str(object_id))
