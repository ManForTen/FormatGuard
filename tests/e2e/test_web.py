"""Real Django + real five-service chain + PostgreSQL/MinIO; browser tests are opt-in."""
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from minio.error import S3Error

from web_runtime import WebServer, environment

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:8000"


@pytest.fixture(scope="session")
def web_app(stack):
    subprocess.run([sys.executable, "scripts/setup_web.py"], cwd=ROOT, check=True)
    env = environment()
    with WebServer(env):
        yield env


def session(env, role):
    client = httpx.Client(base_url=BASE, timeout=40, trust_env=False, follow_redirects=True)
    client.get("/login/").raise_for_status()
    response = client.post("/login/", data={"username": role, "password": env[f"WEB_{role.upper()}_PASSWORD"],
                          "csrfmiddlewaretoken": client.cookies["csrftoken"]})
    assert response.status_code == 200 and response.url.path == "/"
    client.headers["X-CSRFToken"] = client.cookies["csrftoken"]
    return client


@pytest.fixture
def web_user(web_app):
    client = session(web_app, "user")
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def web_admin(web_app):
    client = session(web_app, "admin")
    try:
        yield client
    finally:
        client.close()


def absent(storage, bucket, key):
    with pytest.raises(S3Error) as error:
        storage.stat_object(bucket, key)
    assert error.value.code in {"NoSuchKey", "NoSuchObject"}


@pytest.mark.parametrize("scenario,destination", [("TC-01", "MAIN"), ("TC-02", "QUARANTINE"), ("TC-03", "QUARANTINE"), ("TC-04", "QUARANTINE")])
def test_web_scenarios_real_storage(web_user, storage, scenario, destination):
    response = web_user.post(f"/ui-api/demo/{scenario}/")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["result"]["destination"] == destination
    storage.stat_object("formatguard-" + destination.lower(), result["object_id"])
    absent(storage, "formatguard-" + ("quarantine" if destination == "MAIN" else "main"), result["object_id"])
    detail = web_user.get(f"/ui-api/submissions/{result['id']}/").json()
    assert any(row["payload"]["event"] == "OBJECT_ROUTED" for row in detail["events"])


def test_web_tc05_real_audit(web_user, stack):
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        seq = db.execute("SELECT COALESCE(max(sequence),0) FROM audit_events").fetchone()[0]
    response = web_user.post("/ui-api/demo/TC-05/")
    assert response.status_code == 200
    assert response.json()["denied"] and response.json()["audit_delivered"]
    with psycopg.connect(stack.env["DATABASE_URL"]) as db:
        assert db.execute("SELECT count(*) FROM audit_events WHERE sequence>%s AND payload->>'event'='RULE_CHANGE_DENIED' AND alert", (seq,)).fetchone()[0] == 1


def test_web_upload_counts_and_user_isolation(web_user, web_admin):
    before = web_user.get("/ui-api/dashboard/").json()["stats"]
    private = web_admin.post("/ui-api/demo/TC-01/").json()
    assert web_user.get(f"/ui-api/submissions/{private['id']}/").status_code == 404
    assert web_user.get("/ui-api/dashboard/").json()["stats"] == before
    response = web_user.post("/ui-api/upload/", files={"file": ("valid.json", (ROOT / "demo/tc01_valid.json").read_bytes())}, data={"declared_format": "JSON"})
    assert response.status_code == 200
    after = web_user.get("/ui-api/dashboard/").json()["stats"]
    assert after["total"] == before["total"] + 1
    assert after["accepted"] == before["accepted"] + 1
    visible = web_user.get("/ui-api/submissions/").json()["items"]
    assert private["id"] not in {row["id"] for row in visible}


@pytest.mark.parametrize("path", ["/events/", "/rules/", "/ui-api/events/", "/ui-api/objects/?destination=QUARANTINE", "/storage/?destination=QUARANTINE"])
def test_real_user_cannot_access_admin_sections(web_user, path):
    assert web_user.get(path).status_code == 403


def test_real_csrf_protection(web_user):
    response = web_user.post("/ui-api/demo/TC-01/", headers={"X-CSRFToken": "wrong"})
    assert response.status_code == 403


def test_real_journal_filters_and_storage(web_admin):
    result = web_admin.post("/ui-api/demo/TC-02/").json()
    data = web_admin.get("/ui-api/events/", params={"object_id": result["object_id"], "result": "BLOCK", "format": "XML",
                          "start": "2020-01-01T00:00:00Z", "end": "2099-01-01T00:00:00Z"}).json()
    assert data["items"]
    assert all(row["payload"]["object_id"] == result["object_id"] and row["payload"]["result"] == "BLOCK" for row in data["items"])
    data = web_admin.get("/ui-api/objects/?destination=QUARANTINE")
    assert data.status_code == 200 and data.json()["items"]


def test_real_admin_rule_change_and_user_denial(web_admin, web_user):
    before = web_admin.get("/ui-api/rules/").json()
    value = {"max_value": 10, "txt_max_lines": 1000}
    assert web_user.post("/ui-api/rules/", json=value).status_code == 403
    try:
        response = web_admin.post("/ui-api/rules/", json=value)
        assert response.status_code == 200
        assert response.json()["version"] > before["version"]
        result = web_user.post("/ui-api/demo/TC-01/").json()
        assert result["result"]["validation_result"] == "INVALID"
    finally:
        assert web_admin.post("/ui-api/rules/", json={"max_value": before["max_value"], "txt_max_lines": before["txt_max_lines"]}).status_code == 200


def test_real_ingestion_outage_not_success(web_user, stack):
    stack.stop("ingestion")
    try:
        response = web_user.post("/ui-api/demo/TC-01/")
        assert response.status_code == 503
        assert response.json()["result"]["destination"] == "NONE"
        assert web_user.get("/ui-api/dashboard/").status_code == 503
        services = web_user.get("/ui-api/health/").json()["services"]
        assert next(row for row in services if row["name"] == "Ingestion")["available"] is False
    finally:
        stack.start("ingestion")


@pytest.fixture(scope="session")
def browser(web_app):
    if os.getenv("RUN_BROWSER") != "1":
        pytest.skip("Set RUN_BROWSER=1 to run real Chromium interaction tests")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as tool:
        browser = tool.chromium.launch()
        yield browser
        browser.close()


def login(page, env, role):
    page.goto(BASE + "/login/")
    page.get_by_label("Имя пользователя").fill(role)
    page.get_by_label("Пароль", exact=True).fill(env[f"WEB_{role.upper()}_PASSWORD"])
    page.get_by_role("button", name="Войти в Format Guard").click()
    page.wait_for_url(BASE + "/")


def test_browser_upload_pipeline_xss_and_no_direct_connections(browser, web_app):
    from playwright.sync_api import expect
    page = browser.new_page(viewport={"width": 1440, "height": 1100})
    urls, errors = [], []
    page.on("request", lambda request: urls.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        login(page, web_app, "user")
        page.goto(BASE + "/checks/")
        page.locator("#file-input").set_input_files({"name": '<img src=x onerror=window.pwned=1>.json', "mimeType": "application/json", "buffer": (ROOT / "demo/tc01_valid.json").read_bytes()})
        page.get_by_role("button", name="Отправить на проверку").click()
        expect(page.locator("#result-heading")).to_have_text("Объект принят в основное хранилище", timeout=30000)
        expect(page.locator('[data-stage="guard"]')).to_have_class("guard-stage good")
        expect(page.locator('[data-stage="validator"] .stage-result')).to_have_text("VALID")
        expect(page.locator("#result-events")).to_contain_text("OBJECT_ROUTED", timeout=15000)
        assert page.evaluate("window.pwned") is None
        assert page.locator("#recent-body img").count() == 0
        assert all(url.startswith(BASE + "/") for url in urls)
        assert not errors
        directory = ROOT / ".runtime/screenshots"
        directory.mkdir(exist_ok=True)
        page.screenshot(path=str(directory / "checks-desktop.png"), full_page=True)
    finally:
        page.close()


def test_browser_demo_block_and_tc05(browser, web_app):
    from playwright.sync_api import expect
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
    try:
        login(page, web_app, "user")
        page.goto(BASE + "/checks/")
        page.locator('[data-scenario="TC-02"]').click()
        expect(page.locator("#result-heading")).to_have_text("Объект заблокирован и изолирован", timeout=30000)
        expect(page.locator('[data-stage="guard"] .stage-result')).to_have_text("BLOCK")
        expect(page.locator('[data-stage="validator"] .stage-result')).to_have_text("Не выполнялся")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        directory = ROOT / ".runtime/screenshots"
        directory.mkdir(exist_ok=True)
        page.screenshot(path=str(directory / "checks-mobile.png"), full_page=True)
        expect(page.locator('[data-scenario="TC-05"]')).to_be_enabled(timeout=10000)
        page.locator('[data-scenario="TC-05"]').click()
        expect(page.locator("#result-heading")).to_have_text("Изменение правил запрещено", timeout=15000)
        expect(page.locator("#result-events")).to_contain_text("подтвердил регистрацию")
    finally:
        page.close()


def test_browser_admin_dashboard_journal_quarantine_rules(browser, web_app):
    from playwright.sync_api import expect
    page = browser.new_page(viewport={"width": 1440, "height": 1100})
    try:
        login(page, web_app, "admin")
        expect(page.locator("#stat-total")).not_to_have_text("—", timeout=30000)
        expect(page.locator(".service-row")).to_have_count(5)
        directory = ROOT / ".runtime/screenshots"
        directory.mkdir(exist_ok=True)
        page.screenshot(path=str(directory / "dashboard-desktop.png"), full_page=True)
        page.get_by_role("link", name="Журнал событий").click()
        page.locator("#event-result").select_option("BLOCK")
        page.get_by_role("button", name="Применить фильтры").click()
        expect(page.locator("#events-body")).to_contain_text("BLOCK", timeout=15000)
        page.get_by_role("link", name="Хранилища", exact=False).click()
        page.locator('[data-destination="QUARANTINE"]').click()
        expect(page.locator("#objects-body")).to_contain_text("QUARANTINE", timeout=15000)
        page.get_by_role("link", name="Правила проверки").click()
        expect(page.locator("#max-value")).not_to_have_value("", timeout=10000)
        page.get_by_role("button", name="Сохранить правила").click()
        expect(page.locator("#rules-feedback")).to_contain_text("Изменение подтверждено", timeout=15000)
    finally:
        page.close()
