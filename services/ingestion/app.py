import base64
import hashlib
import json
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from fastapi import Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from shared.contracts import GuardResponse, ObjectRequest
from shared.runtime import build_app, call, emit, require, secret, tokens, url
from services.schema_validator.rules import Rules


def create_app():
    guard_token, audit_read = secret("INGESTION_GUARD_TOKEN"), secret("AUDIT_READ_TOKEN")
    router_read = secret("ROUTER_READ_TOKEN")
    rules_admin, rules_read = secret("RULES_ADMIN_TOKEN"), secret("RULES_READ_TOKEN")
    guard_url = url("GUARD_URL", "http://format-guard:8000")
    validator_url = url("VALIDATOR_URL", "http://schema-validator:8000")
    router_url = url("ROUTER_URL", "http://storage-router:8000")
    app = build_app("ingestion", tokens(user="APP_USER_TOKEN", admin="APP_ADMIN_TOKEN"), secret("INGESTION_AUDIT_TOKEN"))

    @app.post("/api/upload")
    def upload(request: Request, file: UploadFile = File(...), declared_format: str = Form(..., max_length=32),
               metadata: str = Form("{}", max_length=4096), idempotency_key: str | None = Header(None, max_length=128)):
        require(request, "user", "admin")
        object_id = uuid5(NAMESPACE_URL, f"formatguard/{request.state.principal}/{idempotency_key}") if idempotency_key else uuid4()
        try:
            meta = json.loads(metadata)
            if not isinstance(meta, dict) or len(meta) > 20:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, "INVALID_METADATA")
        data = file.file.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            emit(app, "UPLOAD_REJECTED", "BLOCK", "SIZE_LIMIT", object_id=str(object_id))
            raise HTTPException(413, "SIZE_LIMIT")
        obj = ObjectRequest(object_id=object_id, declared_format=declared_format,
                            filename=(file.filename or "object")[:255], content_base64=base64.b64encode(data).decode())
        try:
            emit(app, "UPLOAD_RECEIVED", "INFO", "RECEIVED", object_id=str(object_id),
                 declared_format=obj.declared_format, details={"metadata": meta, "filename": obj.filename})
            response = app.state.http.post(guard_url + "/internal/check", headers={"Authorization": f"Bearer {guard_token}"},
                                           json=obj.model_dump(mode="json"))
            if response.status_code not in {200, 503}:
                raise RuntimeError("Guard rejected internal request")
            result = GuardResponse.model_validate(response.json())
            if (result.verdict.object_id != object_id or result.verdict.sha256 != hashlib.sha256(data).hexdigest()
                    or result.verdict.declared_format != obj.declared_format
                    or (result.decision == "STORED" and (result.verdict.format_result != "MATCH"
                        or result.validation_result != "VALID" or result.destination != "MAIN"))):
                raise RuntimeError("Invalid Guard response")
            return JSONResponse({"object_id": str(object_id), **result.model_dump(mode="json")}, status_code=response.status_code)
        except Exception:
            try:
                emit(app, "PROCESSING_FAILED", "BLOCK", "GUARD_OR_AUDIT_UNAVAILABLE", object_id=str(object_id))
            except Exception:
                pass
            return JSONResponse({"object_id": str(object_id), "decision": "BLOCK", "destination": "NONE",
                                 "processing_reason": "GUARD_OR_AUDIT_UNAVAILABLE"}, status_code=503)

    @app.get("/api/rules")
    def get_rules(request: Request):
        require(request, "user", "admin")
        return call(app, "GET", validator_url + "/internal/rules", rules_read)

    def administrator(request: Request):
        if request.state.principal != "admin":
            delivered = True
            try:
                emit(app, "RULE_CHANGE_DENIED", "BLOCK", "ADMIN_REQUIRED")
            except Exception:
                delivered = False
            raise HTTPException(403, {"reason": "ADMIN_REQUIRED", "audit_delivered": delivered})

    @app.put("/api/rules", dependencies=[Depends(administrator)])
    def update_rules(rules: Rules):
        return call(app, "PUT", validator_url + "/internal/rules", rules_admin, json=rules.model_dump())

    @app.get("/api/events")
    def events(request: Request, object_id: UUID | None = None, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        require(request, "user", "admin")
        params = {"after": after, "limit": limit}
        if object_id:
            params["object_id"] = str(object_id)
        return call(app, "GET", app.state.audit_url + "/internal/events", audit_read, params=params)

    @app.get("/api/alerts")
    def alerts(request: Request, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        require(request, "user", "admin")
        return call(app, "GET", app.state.audit_url + "/internal/alerts", audit_read, params={"after": after, "limit": limit})

    @app.get("/api/objects")
    def objects(request: Request, destination: str = Query(pattern="^(MAIN|QUARANTINE)$"),
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
        require(request, "user", "admin")
        return call(app, "GET", router_url + "/internal/objects", router_read,
                    params={"destination": destination, "limit": limit, "offset": offset})

    @app.get("/api/objects/{object_id}")
    def status(object_id: UUID, request: Request):
        require(request, "user", "admin")
        return call(app, "GET", router_url + f"/internal/objects/{object_id}", router_read)

    return app
