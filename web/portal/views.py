import json
from functools import wraps
from uuid import UUID

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_http_methods, require_POST

from . import gateway
from .forms import EventFilters, UploadForm
from .models import Submission

DEMO_FILES = {"TC-01": ("tc01_valid.json", "JSON"), "TC-02": ("tc02_xml_as_json.json", "JSON"),
              "TC-03": ("tc03_unknown.dat", "TXT"), "TC-04": ("tc04_invalid_schema.json", "JSON")}


def api(*, admin=False):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Войдите в систему."}, status=401)
            if admin and not request.user.is_staff:
                return JsonResponse({"error": "Доступ разрешён только администратору."}, status=403)
            try:
                return view(request, *args, **kwargs)
            except gateway.GatewayError as exc:
                return JsonResponse({"error": str(exc)}, status=503)
        return wrapped
    return decorate


def visible(user):
    return Submission.objects.all() if user.is_staff else Submission.objects.filter(owner=user)


def page(request, template, title, section, admin=False):
    if admin and not request.user.is_staff:
        raise PermissionDenied
    return render(request, template, {"title": title, "section": section})


@login_required
def dashboard(request):
    return page(request, "dashboard.html", "Обзор защиты", "dashboard")


@login_required
def checks(request):
    return page(request, "checks.html", "Проверка файлов", "checks")


@login_required
def journal(request):
    return page(request, "events.html", "Журнал безопасности", "events", admin=True)


@login_required
def storage_page(request):
    if request.GET.get("destination") == "QUARANTINE" and not request.user.is_staff:
        raise PermissionDenied
    return page(request, "storage.html", "Хранилища", "storage")


@login_required
def rules_page(request):
    return page(request, "rules.html", "Правила проверки", "rules", admin=True)


@api()
@require_http_methods(["GET"])
def health_data(request):
    return JsonResponse({"services": gateway.health()})


@api()
@require_http_methods(["GET"])
def dashboard_data(request):
    events = gateway.audit_events(admin=request.user.is_staff)
    if not request.user.is_staff:
        owned = {str(value) for value in visible(request.user).exclude(object_id=None).values_list("object_id", flat=True)}
        events = [row for row in events if row["payload"].get("object_id") in owned]
    return JsonResponse({"stats": gateway.statistics(events), "scope": "all" if request.user.is_staff else "own"})


def serialize(row):
    return {"id": str(row.id), "object_id": str(row.object_id) if row.object_id else None,
            "filename": row.filename, "declared_format": row.declared_format,
            "created_at": row.created_at.isoformat(), "http_status": row.http_status, "result": row.response}


def submit(user, filename, declared, content):
    # Store ownership BEFORE sending bytes. Neither ownership nor role comes from browser fields.
    row = Submission.objects.create(owner=user, filename=filename[:255], declared_format=declared)
    try:
        status, response = gateway.request("POST", "/api/upload", admin=user.is_staff,
            files={"file": (filename[:255], content, "application/octet-stream")},
            data={"declared_format": declared, "metadata": json.dumps({"source": "django", "submission_id": str(row.id)})})
        if response.get("object_id"):
            row.object_id = UUID(response["object_id"])
        # Only expose the documented result fields, never an arbitrary upstream response.
        keys = ("verdict", "decision", "validation_result", "destination", "processing_reason", "audit_delivered")
        row.response = {key: response[key] for key in keys if key in response}
        row.http_status = status
        if status != 200:
            row.response["error"] = "Обработка не подтверждена. Объект не считается успешно принятым."
        if status == 200 and (not row.object_id or not isinstance(row.response.get("verdict"), dict)):
            raise gateway.GatewayError("Сервис вернул неполный результат проверки.")
    except (gateway.GatewayError, ValueError, TypeError):
        row.http_status = 503
        row.response = {"decision": "BLOCK", "destination": "NONE", "error": "Сервис недоступен или ответ не подтверждён. Успешная запись не подтверждена."}
    row.save()
    return row


@api()
@require_POST
def upload(request):
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return JsonResponse({"error": "Выберите файл и заявленный формат.", "fields": form.errors.get_json_data()}, status=400)
    file = form.cleaned_data["file"]
    if file.size > 1048576:
        return JsonResponse({"error": "Файл превышает лимит загрузки 1 МиБ."}, status=413)
    row = submit(request.user, file.name, form.cleaned_data["declared_format"], file.read())
    return JsonResponse(serialize(row), status=200 if row.http_status == 200 else 503)


@api()
@require_POST
def demo(request, scenario):
    if scenario == "TC-05":
        # Always exercise the real restricted role, including when an admin launches the demo.
        status, result = gateway.request("PUT", "/api/rules", admin=False, json={"allow_unknown": True})
        detail = result.get("detail", {})
        delivered = detail.get("audit_delivered", False) if isinstance(detail, dict) else False
        return JsonResponse({"scenario": scenario, "upstream_status": status, "denied": status == 403,
                             "audit_delivered": delivered}, status=200 if status == 403 else 503)
    if scenario not in DEMO_FILES:
        return JsonResponse({"error": "Неизвестный сценарий."}, status=404)
    filename, declared = DEMO_FILES[scenario]
    row = submit(request.user, filename, declared, (settings.PROJECT_ROOT / "demo" / filename).read_bytes())
    return JsonResponse(serialize(row), status=200 if row.http_status == 200 else 503)


@api()
@require_http_methods(["GET"])
def submissions(request):
    return JsonResponse({"items": [serialize(row) for row in visible(request.user)[:50]]})


@api()
@require_http_methods(["GET"])
def submission_detail(request, submission_id):
    row = get_object_or_404(visible(request.user), pk=submission_id)
    data = serialize(row)
    data["events"] = []
    if row.object_id:
        try:
            rows = gateway.audit_events(admin=request.user.is_staff, object_id=row.object_id)
            data["events"] = [item for item in rows if item["payload"].get("object_id") == str(row.object_id)]
        except gateway.GatewayError:
            data["audit_error"] = "Журнал сейчас недоступен. Ниже сохранён последний ответ проверки."
    return JsonResponse(data)


@api(admin=True)
@require_http_methods(["GET"])
def events(request):
    form = EventFilters(request.GET)
    if not form.is_valid():
        return JsonResponse({"error": "Проверьте UUID, период и значения фильтров."}, status=400)
    values = form.cleaned_data
    params = {"after": values.get("after") or 0, "limit": 500}
    if values.get("object_id"):
        params["object_id"] = str(values["object_id"])
    response = gateway.get("/api/events", admin=True, params=params)
    return JsonResponse({"items": gateway.filter_events(response["items"], values),
                         "next_after": response["next_after"], "has_more": len(response["items"]) == 500})


@api()
@require_http_methods(["GET"])
def objects(request):
    destination = request.GET.get("destination", "MAIN")
    if destination not in {"MAIN", "QUARANTINE"}:
        return JsonResponse({"error": "Неизвестное хранилище."}, status=400)
    if destination == "QUARANTINE" and not request.user.is_staff:
        return JsonResponse({"error": "Карантин доступен только администратору."}, status=403)
    try:
        offset = max(0, int(request.GET.get("offset", "0")))
    except ValueError:
        return JsonResponse({"error": "Некорректная страница."}, status=400)
    if request.user.is_staff:
        data = gateway.get("/api/objects", admin=True, params={"destination": destination, "offset": offset, "limit": 50})
        return JsonResponse({"items": data["items"], "has_more": len(data["items"]) == 50, "next_offset": offset + 50})
    # Only request receipts for objects owned by this user; never return a global list.
    records = list(visible(request.user).exclude(object_id=None)[offset:offset + 25])
    items = []
    for row in records:
        status, receipt = gateway.request("GET", f"/api/objects/{row.object_id}")
        if status == 404:
            continue
        if status != 200:
            raise gateway.GatewayError("Хранилище сейчас недоступно.")
        if receipt.get("destination") == "MAIN":
            items.append({"object_id": str(row.object_id), "sha256": receipt.get("sha256"), "receipt": receipt,
                          "created_at": row.created_at.isoformat()})
    return JsonResponse({"items": items, "has_more": len(records) == 25, "next_offset": offset + 25})


@api()
@require_http_methods(["GET", "POST"])
def rules(request):
    if request.method == "GET":
        if not request.user.is_staff:
            return JsonResponse({"error": "Доступ разрешён только администратору."}, status=403)
        return JsonResponse(gateway.get("/api/rules", admin=True))
    try:
        payload = json.loads(request.body)
    except ValueError:
        return JsonResponse({"error": "Некорректный JSON запроса."}, status=400)
    # Authorization and semantic rule validation remain in Ingestion/Validator.
    status, data = gateway.request("PUT", "/api/rules", admin=request.user.is_staff, json=payload)
    if status != 200:
        return JsonResponse({"error": "Изменение запрещено." if status == 403 else "Правила не подтверждены сервисом. Проверьте значения и обновите страницу."}, status=status if status in {403, 422} else 503)
    return JsonResponse(data)
