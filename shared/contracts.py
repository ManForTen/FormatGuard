"""Version 1 internal wire contracts. External clients cannot supply verdicts."""

import base64
import binascii
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ObjectRequest(StrictModel):
    object_id: UUID
    declared_format: str = Field(min_length=1, max_length=32)
    filename: str = Field(default="object", max_length=255)
    content_base64: str = Field(max_length=1_398_104)

    @field_validator("content_base64")
    @classmethod
    def valid_base64(cls, value):
        try:
            base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Expected strict base64") from exc
        return value

    @field_validator("declared_format")
    @classmethod
    def normalize(cls, value):
        return value.strip().upper()

    def data(self) -> bytes:
        return base64.b64decode(self.content_base64, validate=True)


class GuardVerdict(StrictModel):
    object_id: UUID
    sha256: str
    declared_format: str
    actual_format: str | None
    format_result: Literal["MATCH", "BLOCK"]
    reason: str
    policy_version: Literal["1"] = "1"


class GuardEnvelope(StrictModel):
    object: ObjectRequest
    verdict: GuardVerdict
    signature: str


class RoutingReceipt(StrictModel):
    object_id: UUID
    sha256: str
    validation_result: Literal["VALID", "INVALID", "NOT_RUN"]
    destination: Literal["MAIN", "QUARANTINE"]
    reason: str = Field(min_length=1, max_length=128)


class GuardResponse(StrictModel):
    verdict: GuardVerdict
    decision: Literal["STORED", "BLOCK"]
    validation_result: Literal["VALID", "INVALID", "NOT_RUN"] = "NOT_RUN"
    destination: Literal["MAIN", "QUARANTINE", "NONE"] = "NONE"
    processing_reason: str
    audit_delivered: bool
