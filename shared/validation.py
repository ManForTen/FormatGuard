import hashlib
import hmac
import json
import time
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field

from shared.contracts import GuardEnvelope, StrictModel
from shared.signing import verify_verdict


class ValidationVerdict(StrictModel):
    object_id: UUID
    sha256: str
    guard_signature: str
    actual_format: str
    validation_result: Literal["VALID", "INVALID"]
    reason: str
    rules_version: int = Field(ge=1)
    expires_at: int


class ValidatedEnvelope(StrictModel):
    guard: GuardEnvelope
    validation: ValidationVerdict
    signature: str


def sign_validation(verdict, key):
    payload = json.dumps(verdict.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hmac.new(key.encode(), ("schema-validator/v1:" + payload).encode(), hashlib.sha256).hexdigest()


def verify_guard(envelope, key, expected):
    obj, verdict = envelope.object, envelope.verdict
    if (not verify_verdict(verdict, envelope.signature, key)
            or verdict.object_id != obj.object_id
            or verdict.declared_format != obj.declared_format
            or verdict.sha256 != hashlib.sha256(obj.data()).hexdigest()
            or verdict.format_result != expected):
        raise HTTPException(403, "INVALID_GUARD_PROOF")
    if expected == "MATCH" and (verdict.actual_format not in {"JSON", "XML", "CSV", "TXT"}
                               or verdict.actual_format != verdict.declared_format):
        raise HTTPException(403, "INCONSISTENT_GUARD_PROOF")


def verify_validation(envelope, key):
    v, g = envelope.validation, envelope.guard
    if (not hmac.compare_digest(sign_validation(v, key), envelope.signature)
            or v.object_id != g.object.object_id or v.sha256 != g.verdict.sha256
            or v.actual_format != g.verdict.actual_format or v.guard_signature != g.signature
            or not time.time() < v.expires_at <= time.time() + 180):
        raise HTTPException(403, "INVALID_VALIDATION_PROOF")
