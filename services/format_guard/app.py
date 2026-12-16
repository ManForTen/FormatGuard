import hmac
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from shared.contracts import GuardEnvelope, GuardResponse, ObjectRequest, RoutingReceipt
from shared.signing import sign_verdict

from .config import Settings
from .engine import evaluate
from .metrics import Metrics

logger = logging.getLogger(__name__)


class BodyLimit:
    """Bound the actual ASGI stream, including requests without Content-Length."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > self.limit:
                return await JSONResponse({"detail": "REQUEST_TOO_LARGE"}, status_code=413)(scope, receive, send)
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        consumed = False

        async def bounded_receive():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        await self.app(scope, bounded_receive, send)


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    config = settings or Settings.from_env()
    metrics = Metrics()

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(timeout=config.timeout_seconds, transport=transport, follow_redirects=False, trust_env=False) as client:
            app.state.http = client
            yield

    app = FastAPI(title="Format Guard — механизм защиты", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.metrics = metrics
    app.add_middleware(BodyLimit, limit=4 * ((config.max_file_bytes + 2) // 3) + 16384)

    async def audit(event: dict) -> bool:
        try:
            response = await app.state.http.post(
                config.audit_url + "/internal/events",
                headers={"Authorization": f"Bearer {config.audit_token}"},
                json={"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(),
                      "service": "format-guard", **event},
            )
            response.raise_for_status()
            if response.is_redirect:
                raise ValueError("Audit redirect refused")
            return True
        except Exception:
            metrics.errors.labels(stage="audit").inc()
            logger.error("Audit delivery failed (payload omitted)")
            return False

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        if request.url.path in {"/health", "/metrics"} and request.method == "GET":
            return await call_next(request)
        if request.url.path == "/internal/rules":
            delivered = await audit({"event": "RULE_CHANGE_DENIED", "object_id": None,
                                     "declared_format": None, "actual_format": None,
                                     "result": "BLOCK", "reason": "RULES_IMMUTABLE"})
            return JSONResponse({"detail": "RULES_IMMUTABLE", "audit_delivered": delivered}, status_code=403)
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(supplied.encode(), f"Bearer {config.ingestion_token}".encode()):
            delivered = await audit({"event": "ACCESS_DENIED", "object_id": None,
                                     "declared_format": None, "actual_format": None,
                                     "result": "BLOCK", "reason": "UNAUTHORIZED"})
            return JSONResponse({"detail": "UNAUTHORIZED", "audit_delivered": delivered}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    async def health():
        # Liveness is deliberately independent of downstream availability.
        return {"status": "ok", "service": "format-guard", "policy_version": "1"}

    @app.get("/metrics")
    async def prometheus():
        return Response(generate_latest(metrics.registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    async def route(envelope: GuardEnvelope, validator: bool) -> RoutingReceipt:
        url = config.validator_url + "/internal/validate" if validator else config.router_url + "/internal/quarantine"
        token = config.validator_token if validator else config.router_token
        response = await app.state.http.post(url, json=envelope.model_dump(mode="json"),
                                             headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        receipt = RoutingReceipt.model_validate(response.json())
        if receipt.object_id != envelope.object.object_id or receipt.sha256 != envelope.verdict.sha256:
            raise ValueError("Receipt does not match object")
        if receipt.destination == "MAIN" and (not validator or receipt.validation_result != "VALID"):
            raise ValueError("Unsafe routing receipt")
        if receipt.destination == "QUARANTINE" and receipt.validation_result == "VALID":
            raise ValueError("Inconsistent routing receipt")
        return receipt

    @app.post("/internal/check", response_model=GuardResponse)
    async def check(obj: ObjectRequest):
        # CPU-bound parsers execute off the event loop; file size/depth are bounded.
        from starlette.concurrency import run_in_threadpool

        verdict = await run_in_threadpool(evaluate, obj, config, metrics)
        delivered = await audit({"event": "FORMAT_CHECKED", **verdict.model_dump(mode="json"), "result": verdict.format_result})
        reason = verdict.reason
        use_validator = verdict.format_result == "MATCH" and delivered
        if not delivered:
            reason = "AUDIT_UNAVAILABLE"
        # The failure path has its own signed BLOCK; a MATCH receipt must not authorize it.
        forwarding_verdict = verdict if use_validator else verdict.model_copy(update={"format_result": "BLOCK", "reason": reason})
        envelope = GuardEnvelope(object=obj, verdict=forwarding_verdict, signature=sign_verdict(forwarding_verdict, config.signing_key))
        try:
            receipt = await route(envelope, validator=use_validator)
        except Exception:
            stage = "validator" if use_validator else "router"
            metrics.errors.labels(stage=stage).inc()
            reason = "VALIDATOR_UNAVAILABLE" if use_validator else "QUARANTINE_UNAVAILABLE"
            delivered = await audit({"event": "PROCESSING_FAILED", **verdict.model_dump(mode="json"), "result": "BLOCK", "reason": reason}) and delivered
            # A validator timeout is an uncertain commit: do not claim a quarantine
            # write or retry a potentially completed operation. Ingestion must reuse ID.
            return JSONResponse(GuardResponse(verdict=verdict, decision="BLOCK", processing_reason=reason,
                                               audit_delivered=delivered).model_dump(mode="json"), status_code=503)
        return GuardResponse(verdict=verdict, decision="STORED" if receipt.destination == "MAIN" else "BLOCK",
                             validation_result=receipt.validation_result, destination=receipt.destination,
                             processing_reason=receipt.reason, audit_delivered=delivered)

    return app
