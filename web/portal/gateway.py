"""Server-only gateway. No client-supplied URLs, tokens or identity assertions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx
from django.conf import settings


class GatewayError(Exception):
    pass


def request(method, path, *, admin=False, **kwargs):
    token = settings.APP_ADMIN_TOKEN if admin else settings.APP_USER_TOKEN
    if len(token) < 32:
        raise GatewayError("Серверный доступ к Ingestion не настроен.")
    try:
        with httpx.Client(timeout=25, trust_env=False, follow_redirects=False) as client:
            response = client.request(method, settings.INGESTION_URL + path,
                headers={"Authorization": f"Bearer {token}"}, **kwargs)
        value = response.json()
        if not isinstance(value, dict):
            raise ValueError()
        return response.status_code, value
    except (httpx.HTTPError, ValueError):
        raise GatewayError("Не удалось получить подтверждённый ответ сервиса. Попробуйте обновить данные.") from None


def get(path, *, admin=False, params=None):
    status, data = request("GET", path, admin=admin, params=params)
    if status != 200:
        raise GatewayError("Данные сервиса сейчас недоступны. Успешная обработка не подтверждена.")
    return data


def health():
    def check(item):
        name, url = item
        try:
            with httpx.Client(timeout=1.5, trust_env=False, follow_redirects=False) as client:
                response = client.get(url)
                available = response.status_code == 200 and response.json().get("status") == "ok"
        except (httpx.HTTPError, ValueError, AttributeError):
            available = False
        return {"name": name, "available": available}
    with ThreadPoolExecutor(max_workers=5) as pool:
        return list(pool.map(check, settings.SERVICE_HEALTH_URLS.items()))


def audit_events(*, admin=False, object_id=None):
    result, after = [], 0
    while True:
        params = {"after": after, "limit": 500}
        if object_id:
            params["object_id"] = str(object_id)
        data = get("/api/events", admin=admin, params=params)
        rows = data.get("items")
        if not isinstance(rows, list):
            raise GatewayError("Некорректный ответ журнала.")
        result.extend(rows)
        if len(result) > settings.AUDIT_SCAN_LIMIT:
            raise GatewayError("Журнал превышает лимит выборки. Полная статистика недоступна.")
        if not rows or len(rows) < 500:
            return result
        next_after = data.get("next_after", 0)
        if next_after <= after:
            raise GatewayError("Некорректный курсор журнала.")
        after = next_after


def statistics(events):
    """Aggregate actual audit evidence, deduplicating retries by UUID."""
    checked, stored, blocked = set(), set(), set()
    for row in events:
        payload = row["payload"]
        ident, event, result = payload.get("object_id"), payload.get("event"), payload.get("result")
        if not ident:
            continue
        if event == "FORMAT_CHECKED":
            checked.add(ident)
            if result == "BLOCK":
                blocked.add(ident)
        if event == "SCHEMA_CHECKED" and result == "INVALID":
            blocked.add(ident)
        if event == "OBJECT_ROUTED":
            destination = payload.get("details", {}).get("destination")
            if destination == "MAIN" and result == "STORED":
                stored.add(ident)
            elif destination == "QUARANTINE":
                blocked.add(ident)
    stored &= checked
    blocked = (blocked & checked) - stored
    total = len(checked)
    return {"total": total, "accepted": len(stored), "blocked": len(blocked),
            "unconfirmed": total - len(stored) - len(blocked),
            "blocked_percent": round(100 * len(blocked) / total, 1) if total else 0}


def filter_events(rows, values):
    result = []
    for row in rows:
        p = row["payload"]
        if values.get("result") and p.get("result") != values["result"]:
            continue
        if values.get("format") and values["format"] not in (p.get("actual_format"), p.get("declared_format")):
            continue
        timestamp = datetime.fromisoformat(p["timestamp"].replace("Z", "+00:00"))
        if values.get("start") and timestamp < values["start"]:
            continue
        if values.get("end") and timestamp > values["end"]:
            continue
        result.append(row)
    return result
