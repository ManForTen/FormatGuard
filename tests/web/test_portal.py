import uuid
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from web.portal import gateway
from web.portal.models import Submission

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return get_user_model().objects.create_user("alice", password=uuid.uuid4().hex)


@pytest.fixture
def admin():
    return get_user_model().objects.create_user("operator", password=uuid.uuid4().hex, is_staff=True)


@pytest.fixture
def logged(client, user):
    client.force_login(user)
    return client


@pytest.mark.parametrize("path", ["/", "/checks/", "/events/", "/storage/", "/rules/"])
def test_login_required(client, path):
    assert client.get(path).status_code == 302


@pytest.mark.parametrize("path", ["/events/", "/rules/", "/storage/?destination=QUARANTINE",
                                  "/ui-api/events/", "/ui-api/rules/", "/ui-api/objects/?destination=QUARANTINE"])
def test_user_cannot_access_admin_data(logged, path):
    with patch.object(gateway, "request") as upstream:
        assert logged.get(path).status_code == 403
        upstream.assert_not_called()


def test_only_owner_can_read_submission(logged, admin, user):
    own = Submission.objects.create(owner=user, filename="own.json", declared_format="JSON")
    other = Submission.objects.create(owner=admin, filename="private.json", declared_format="JSON")
    assert logged.get(f"/ui-api/submissions/{other.id}/").status_code == 404
    result = logged.get("/ui-api/submissions/").json()
    assert [row["id"] for row in result["items"]] == [str(own.id)]


def test_admin_can_view_all_submissions(client, admin, user):
    Submission.objects.create(owner=user, filename="own.json", declared_format="JSON")
    client.force_login(admin)
    assert len(client.get("/ui-api/submissions/").json()["items"]) == 1


def test_upload_csrf_required(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    with patch.object(gateway, "request") as upstream:
        response = client.post("/ui-api/upload/", {"file": SimpleUploadedFile("a.json", b'{}'), "declared_format": "JSON"})
        assert response.status_code == 403
        upstream.assert_not_called()


def test_request_cannot_supply_owner_or_role(logged, user, admin):
    ident = str(uuid.uuid4())
    upstream_result = {"object_id": ident, "verdict": {"format_result": "BLOCK"}, "decision": "BLOCK", "destination": "QUARANTINE"}
    with patch.object(gateway, "request", return_value=(200, upstream_result)) as upstream:
        response = logged.post("/ui-api/upload/", {"file": SimpleUploadedFile("a.json", b'{}'), "declared_format": "JSON", "owner": admin.pk, "is_staff": "true"})
    assert response.status_code == 200
    assert Submission.objects.get().owner == user
    assert upstream.call_args.kwargs["admin"] is False


def test_timeout_never_marks_upload_success(logged):
    with patch.object(gateway, "request", side_effect=gateway.GatewayError("offline")):
        response = logged.post("/ui-api/upload/", {"file": SimpleUploadedFile("a.json", b'{}'), "declared_format": "JSON"})
    assert response.status_code == 503
    assert response.json()["result"]["destination"] == "NONE"
    assert Submission.objects.get().http_status == 503


def test_tc05_admin_demo_uses_restricted_role(client, admin):
    client.force_login(admin)
    with patch.object(gateway, "request", return_value=(403, {"detail": {"audit_delivered": True}})) as upstream:
        response = client.post("/ui-api/demo/TC-05/")
    assert response.json()["denied"] is True
    assert upstream.call_args.kwargs["admin"] is False


def test_foreign_object_excluded_from_user_stats(logged, user):
    own, other = str(uuid.uuid4()), str(uuid.uuid4())
    Submission.objects.create(owner=user, object_id=own, filename="own", declared_format="JSON")
    rows = [{"payload": {"object_id": obj, "event": "FORMAT_CHECKED", "result": "BLOCK"}} for obj in [own, other]]
    with patch.object(gateway, "audit_events", return_value=rows):
        response = logged.get("/ui-api/dashboard/")
    assert response.json()["stats"]["total"] == 1


def test_api_failure_does_not_return_fake_zero(logged):
    with patch.object(gateway, "audit_events", side_effect=gateway.GatewayError("offline")):
        response = logged.get("/ui-api/dashboard/")
    assert response.status_code == 503
    assert "stats" not in response.json()


def test_statistics_deduplicate_and_preserve_uncertainty():
    events = [{"payload": p} for p in [
        {"object_id": "a", "event": "FORMAT_CHECKED", "result": "MATCH"},
        {"object_id": "a", "event": "FORMAT_CHECKED", "result": "MATCH"},
        {"object_id": "a", "event": "PROCESSING_FAILED", "result": "BLOCK"},
        {"object_id": "b", "event": "FORMAT_CHECKED", "result": "BLOCK"},
        {"object_id": "c", "event": "FORMAT_CHECKED", "result": "MATCH"},
        {"object_id": "c", "event": "OBJECT_ROUTED", "result": "STORED", "details": {"destination": "MAIN"}},
    ]]
    assert gateway.statistics(events) == {"total": 3, "accepted": 1, "blocked": 1, "unconfirmed": 1, "blocked_percent": 33.3}


def test_user_storage_requests_only_owned_ids(logged, user):
    ident = uuid.uuid4()
    Submission.objects.create(owner=user, object_id=ident, filename="own", declared_format="JSON")
    with patch.object(gateway, "request", return_value=(200, {"destination": "MAIN", "sha256": "a" * 64})) as upstream:
        response = logged.get("/ui-api/objects/")
    assert response.status_code == 200
    assert upstream.call_args.args[1] == f"/api/objects/{ident}"


def test_script_filename_is_json_data_not_html(logged, user):
    Submission.objects.create(owner=user, filename='<img src=x onerror=alert(1)>', declared_format="JSON")
    response = logged.get("/ui-api/submissions/")
    assert response["Content-Type"] == "application/json"
    assert "script-src 'self'" in response["Content-Security-Policy"]
    assert response["Cache-Control"] == "no-store"


def test_unknown_demo_does_not_read_arbitrary_file(logged):
    assert logged.post("/ui-api/demo/SECRET/").status_code == 404


def test_bad_event_filters_rejected_before_upstream(client, admin):
    client.force_login(admin)
    with patch.object(gateway, "request") as upstream:
        assert client.get("/ui-api/events/?object_id=not-a-uuid").status_code == 400
        upstream.assert_not_called()


def test_event_filters_result_format_time(client, admin):
    client.force_login(admin)
    rows = [{"payload": {"timestamp": "2026-12-17T10:00:00+00:00", "result": result, "actual_format": fmt}} for result, fmt in [("BLOCK", "XML"), ("MATCH", "JSON")]]
    with patch.object(gateway, "get", return_value={"items": rows, "next_after": 2}):
        response = client.get("/ui-api/events/", {"result": "BLOCK", "format": "XML", "start": "2026-12-17T09:00:00Z", "end": "2026-12-17T11:00:00Z"})
    assert len(response.json()["items"]) == 1


def test_user_rule_write_uses_user_role(logged):
    with patch.object(gateway, "request", return_value=(403, {})) as upstream:
        response = logged.post("/ui-api/rules/", data='{"max_value":10}', content_type="application/json")
    assert response.status_code == 403
    assert upstream.call_args.kwargs["admin"] is False


def test_oversized_http_body_rejected_before_forwarding(logged):
    with patch.object(gateway, "request") as upstream:
        response = logged.post("/ui-api/upload/", data=b"x" * 1_200_001, content_type="application/octet-stream")
    assert response.status_code == 413
    upstream.assert_not_called()
