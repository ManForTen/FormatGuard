import io
import hashlib
import os
from uuid import UUID

import urllib3
from fastapi import HTTPException, Query, Request
from minio import Minio
from minio.error import S3Error
from psycopg.types.json import Jsonb

from shared.contracts import GuardEnvelope, RoutingReceipt
from shared.database import connect
from shared.runtime import build_app, emit, require, secret, tokens
from shared.validation import ValidatedEnvelope, verify_guard, verify_validation


def create_app():
    guard_key, validator_key = secret("GUARD_SIGNING_KEY"), secret("VALIDATOR_SIGNING_KEY")
    if guard_key == validator_key:
        raise ValueError("Signing keys must be independent")
    client = Minio(os.environ["MINIO_ENDPOINT"], access_key=os.environ["MINIO_ACCESS_KEY"],
                   secret_key=secret("MINIO_SECRET_KEY"), secure=os.getenv("MINIO_SECURE", "false") == "true",
                   http_client=urllib3.PoolManager(timeout=urllib3.Timeout(connect=3, read=5), retries=False))
    buckets = {"MAIN": os.getenv("MINIO_MAIN_BUCKET", "formatguard-main"),
               "QUARANTINE": os.getenv("MINIO_QUARANTINE_BUCKET", "formatguard-quarantine")}
    if buckets["MAIN"] == buckets["QUARANTINE"]:
        raise ValueError("Storage buckets must be separate")

    def initialize():
        with connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS stored_objects (
                object_id UUID PRIMARY KEY, sha256 TEXT NOT NULL, declared_format TEXT NOT NULL,
                receipt JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        for bucket in buckets.values():
            if not client.bucket_exists(bucket):
                client.make_bucket(bucket)

    app = build_app("storage-router", tokens(guard="GUARD_ROUTER_TOKEN", validator="VALIDATOR_ROUTER_TOKEN", reader="ROUTER_READ_TOKEN"),
                    secret("ROUTER_AUDIT_TOKEN"), initialize=initialize)

    def store(envelope, validation_result, destination, reason, rules_version=None):
        obj, verdict = envelope.object, envelope.verdict
        declared_digest = hashlib.sha256(obj.declared_format.encode()).hexdigest()
        receipt = RoutingReceipt(object_id=obj.object_id, sha256=verdict.sha256,
                                 validation_result=validation_result, destination=destination, reason=reason)
        fields = {"object_id": str(obj.object_id), "declared_format": verdict.declared_format,
                  "actual_format": verdict.actual_format, "sha256": verdict.sha256}
        # Serialize retries for the same UUID across processes/replicas, not just threads.
        with connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (int.from_bytes(obj.object_id.bytes[:8], "big", signed=True),))
            if rules_version is not None:
                row = db.execute("SELECT version FROM validation_rules WHERE singleton FOR SHARE").fetchone()
                if row is None or row["version"] != rules_version:
                    raise HTTPException(409, "RULES_CHANGED_REVALIDATE")
            prior = db.execute("SELECT * FROM stored_objects WHERE object_id=%s", (obj.object_id,)).fetchone()
            if prior:
                if (prior["sha256"] != verdict.sha256 or prior["declared_format"] != obj.declared_format
                        or prior["receipt"]["destination"] != destination
                        or prior["receipt"]["validation_result"] != validation_result):
                    emit(app, "REPLAY_REJECTED", "BLOCK", "OBJECT_ID_CONFLICT", **fields)
                    raise HTTPException(409, "OBJECT_ID_CONFLICT")
            key = str(obj.object_id)
            found = False
            for dest, bucket in buckets.items():
                try:
                    stored = client.stat_object(bucket, key)
                except S3Error as exc:
                    if exc.code in {"NoSuchKey", "NoSuchObject"}:
                        continue
                    raise
                if (dest != destination or stored.metadata.get("x-amz-meta-sha256") != verdict.sha256
                        or stored.metadata.get("x-amz-meta-declared-format-sha256") != declared_digest):
                    emit(app, "REPLAY_REJECTED", "BLOCK", "OBJECT_ID_CONFLICT", **fields)
                    raise HTTPException(409, "OBJECT_ID_CONFLICT")
                found = True
            emit(app, "ROUTING_AUTHORIZED", "INFO", reason, **fields, details={"destination": destination})
            if not found:
                data = obj.data()
                client.put_object(buckets[destination], key, io.BytesIO(data), len(data),
                                  content_type="application/octet-stream",
                                  metadata={"sha256": verdict.sha256, "declared-format-sha256": declared_digest})
            db.execute("""INSERT INTO stored_objects(object_id, sha256, declared_format, receipt)
                          VALUES (%s,%s,%s,%s) ON CONFLICT(object_id) DO NOTHING""",
                       (obj.object_id, verdict.sha256, obj.declared_format, Jsonb(receipt.model_dump(mode="json"))))
        emit(app, "OBJECT_ROUTED", "STORED" if destination == "MAIN" else "BLOCK", reason,
             **fields, details={"destination": destination, "replayed": bool(prior)})
        return receipt

    @app.post("/internal/quarantine", response_model=RoutingReceipt)
    def quarantine(envelope: GuardEnvelope, request: Request):
        require(request, "guard")
        try:
            verify_guard(envelope, guard_key, "BLOCK")
        except HTTPException:
            emit(app, "PROOF_REJECTED", "BLOCK", "INVALID_GUARD_PROOF", object_id=str(envelope.object.object_id))
            raise
        return store(envelope, "NOT_RUN", "QUARANTINE", envelope.verdict.reason)

    @app.post("/internal/route", response_model=RoutingReceipt)
    def route(envelope: ValidatedEnvelope, request: Request):
        require(request, "validator")
        try:
            verify_guard(envelope.guard, guard_key, "MATCH")
            verify_validation(envelope, validator_key)
        except HTTPException:
            emit(app, "PROOF_REJECTED", "BLOCK", "INVALID_PROOF", object_id=str(envelope.guard.object.object_id))
            raise
        value = envelope.validation
        destination = "MAIN" if value.validation_result == "VALID" else "QUARANTINE"
        return store(envelope.guard, value.validation_result, destination, value.reason, value.rules_version)

    @app.get("/internal/objects")
    def objects(request: Request, destination: str = Query(pattern="^(MAIN|QUARANTINE)$"),
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
        require(request, "reader")
        with connect() as db:
            items = db.execute("""SELECT object_id, sha256, receipt, created_at FROM stored_objects
                WHERE receipt->>'destination'=%s ORDER BY created_at, object_id LIMIT %s OFFSET %s""",
                (destination, limit, offset)).fetchall()
        return {"items": items}

    @app.get("/internal/objects/{object_id}")
    def status(object_id: UUID, request: Request):
        require(request, "reader")
        with connect() as db:
            row = db.execute("SELECT receipt FROM stored_objects WHERE object_id=%s", (object_id,)).fetchone()
        if not row:
            raise HTTPException(404, "NO_CONFIRMED_RECEIPT")
        receipt = row["receipt"]
        stored = client.stat_object(buckets[receipt["destination"]], str(object_id))
        if stored.metadata.get("x-amz-meta-sha256") != receipt["sha256"]:
            raise RuntimeError("Stored object metadata mismatch")
        return receipt

    return app
