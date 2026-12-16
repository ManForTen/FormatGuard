"""Small common HTTP/auth/audit utilities; no storage or validation decisions here."""
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from starlette.concurrency import run_in_threadpool

from services.format_guard.app import BodyLimit

log = logging.getLogger(__name__)


def secret(name):
    value = os.environ.get(name, "")
    if len(value) < 32:
        raise ValueError(f"{name} must contain at least 32 characters")
    return value


def tokens(**roles):
    result = {role: secret(variable) for role, variable in roles.items()}
    if len(set(result.values())) != len(result):
        raise ValueError("Role tokens must be distinct")
    return result


def url(name, default):
    value = os.getenv(name, default).rstrip("/")
    parsed = httpx.URL(value)
    if parsed.scheme not in {"http", "https"} or not parsed.host or parsed.userinfo or parsed.query or parsed.fragment:
        raise ValueError(f"Invalid URL: {name}")
    return value


def call(app, method, target, token, **kwargs):
    response = app.state.http.request(method, target, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    if response.status_code >= 500:
        raise RuntimeError("Dependency unavailable")
    if response.status_code >= 400:
        raise HTTPException(response.status_code, "DEPENDENCY_REJECTED")
    if not 200 <= response.status_code < 300:
        raise RuntimeError("Unexpected downstream response")
    return response.json()


def event(service, name, result, reason, **fields):
    return {"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": service, "event": name, "result": result, "reason": reason,
            "object_id": None, "declared_format": None, "actual_format": None, **fields}


def emit(app, name, result, reason, **fields):
    payload = event(app.state.service, name, result, reason, **fields)
    if app.state.local_audit:
        app.state.local_audit(payload)
    else:
        call(app, "POST", app.state.audit_url + "/internal/events", app.state.audit_token, json=payload)


def require(request, *roles):
    if request.state.principal not in roles:
        delivered = True
        try:
            emit(request.app, "ACCESS_DENIED", "BLOCK", "FORBIDDEN")
        except Exception:
            delivered = False
        raise HTTPException(403, {"reason": "FORBIDDEN", "audit_delivered": delivered})


def build_app(service, role_tokens, audit_token=None, initialize=None, local_audit=None):
    registry = CollectorRegistry()
    requests = Counter("service_requests_total", "HTTP requests", ["service", "status"], registry=registry)
    errors = Counter("service_errors_total", "Unhandled processing/dependency errors", ["service"], registry=registry)
    duration = Histogram("service_request_duration_seconds", "HTTP request duration", ["service"], registry=registry)

    @asynccontextmanager
    async def lifespan(app):
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            app.state.http = client
            if initialize:
                await run_in_threadpool(initialize)
            yield

    app = FastAPI(title=service, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.service = service
    app.state.local_audit = local_audit
    app.state.audit_url = url("AUDIT_URL", "http://audit-alert:8000")
    app.state.audit_token = audit_token
    app.add_middleware(BodyLimit, limit=1_450_000)

    @app.middleware("http")
    async def authenticate(request, call_next):
        with duration.labels(service).time():
            try:
                if request.url.path not in {"/health", "/metrics"}:
                    supplied = request.headers.get("authorization", "").encode()
                    principal = next((role for role, token in role_tokens.items()
                                      if hmac.compare_digest(supplied, f"Bearer {token}".encode())), None)
                    if principal is None:
                        try:
                            await run_in_threadpool(emit, app, "ACCESS_DENIED", "BLOCK", "UNAUTHORIZED")
                        except Exception:
                            log.warning("%s: unable to audit denied access", service)
                        response = JSONResponse({"detail": "UNAUTHORIZED"}, status_code=401)
                    else:
                        request.state.principal = principal
                        response = await call_next(request)
                else:
                    response = await call_next(request)
            except Exception:
                errors.labels(service).inc()
                log.error("%s: processing failed; request content and credentials omitted", service)
                response = JSONResponse({"detail": "DEPENDENCY_OR_INTERNAL_ERROR", "decision": "BLOCK"}, status_code=503)
            requests.labels(service, str(response.status_code)).inc()
            return response

    @app.get("/health")
    def health():
        return {"status": "ok", "service": service}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    return app
