from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, Query, Request
from pydantic import Field
from psycopg.types.json import Jsonb

from shared.contracts import StrictModel
from shared.database import connect
from shared.runtime import build_app, require, tokens


class AuditEvent(StrictModel):
    event_id: UUID
    timestamp: datetime
    service: str = Field(max_length=32)
    event: str = Field(max_length=64)
    result: str = Field(max_length=32)
    reason: str = Field(max_length=128)
    object_id: UUID | None = None
    declared_format: str | None = Field(default=None, max_length=32)
    actual_format: str | None = Field(default=None, max_length=32)
    sha256: str | None = Field(default=None, max_length=64)
    format_result: str | None = None
    policy_version: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


def initialize():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS audit_events (
            sequence BIGSERIAL PRIMARY KEY, event_id UUID UNIQUE NOT NULL,
            received_at TIMESTAMPTZ NOT NULL DEFAULT now(), object_id UUID,
            payload JSONB NOT NULL, alert BOOLEAN NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS audit_object_idx ON audit_events(object_id)")


def save_event(payload):
    value = AuditEvent.model_validate(payload)
    if value.timestamp.tzinfo is None:
        raise HTTPException(422, "TIMEZONE_REQUIRED")
    with connect() as db:
        db.execute("""INSERT INTO audit_events(event_id, object_id, payload, alert)
                      VALUES (%s, %s, %s, %s) ON CONFLICT(event_id) DO NOTHING""",
                   (value.event_id, value.object_id, Jsonb(value.model_dump(mode="json")),
                    value.result in {"BLOCK", "INVALID"}))


def create_app():
    roles = tokens(**{"format-guard": "GUARD_AUDIT_TOKEN", "ingestion": "INGESTION_AUDIT_TOKEN",
                      "schema-validator": "VALIDATOR_AUDIT_TOKEN", "storage-router": "ROUTER_AUDIT_TOKEN",
                      "reader": "AUDIT_READ_TOKEN"})
    app = build_app("audit-alert", roles, initialize=initialize, local_audit=save_event)

    @app.post("/internal/events", status_code=201)
    def receive(value: AuditEvent, request: Request):
        require(request, "format-guard", "ingestion", "schema-validator", "storage-router")
        if value.service != request.state.principal:
            raise HTTPException(403, "EVENT_SOURCE_MISMATCH")
        save_event(value.model_dump(mode="json"))
        return {"saved": True, "event_id": value.event_id}

    def read(request, object_id, after, limit, alerts):
        require(request, "reader")
        with connect() as db:
            rows = db.execute("""SELECT sequence, received_at, payload, alert FROM audit_events
                WHERE sequence > %s AND (%s::uuid IS NULL OR object_id=%s)
                AND (NOT %s OR alert) ORDER BY sequence LIMIT %s""",
                (after, object_id, object_id, alerts, limit)).fetchall()
        return {"items": rows, "next_after": rows[-1]["sequence"] if rows else after}

    @app.get("/internal/events")
    def events(request: Request, object_id: UUID | None = None, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        return read(request, object_id, after, limit, False)

    @app.get("/internal/alerts")
    def alerts(request: Request, object_id: UUID | None = None, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        return read(request, object_id, after, limit, True)

    return app
