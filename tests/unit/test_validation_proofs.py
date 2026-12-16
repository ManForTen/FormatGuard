import time

import pytest
from fastapi import HTTPException

from services.format_guard.engine import evaluate
from services.format_guard.metrics import Metrics
from shared.contracts import GuardEnvelope
from shared.signing import sign_verdict
from shared.validation import ValidatedEnvelope, ValidationVerdict, sign_validation, verify_guard, verify_validation


def bundle(settings, make_object):
    obj = make_object()
    verdict = evaluate(obj, settings, Metrics())
    guard = GuardEnvelope(object=obj, verdict=verdict, signature=sign_verdict(verdict, settings.signing_key))
    value = ValidationVerdict(object_id=obj.object_id, sha256=verdict.sha256, guard_signature=guard.signature,
        actual_format="JSON", validation_result="VALID", reason="SCHEMA_VALID", rules_version=1, expires_at=int(time.time()) + 120)
    return ValidatedEnvelope(guard=guard, validation=value, signature=sign_validation(value, settings.validator_token))


def test_valid_independent_proofs(settings, make_object):
    envelope = bundle(settings, make_object)
    verify_guard(envelope.guard, settings.signing_key, "MATCH")
    verify_validation(envelope, settings.validator_token)


@pytest.mark.parametrize("change", [{"validation_result": "INVALID"}, {"rules_version": 2}, {"sha256": "0" * 64}, {"actual_format": "XML"}])
def test_mutation_without_key_rejected(settings, make_object, change):
    envelope = bundle(settings, make_object)
    envelope.validation = envelope.validation.model_copy(update=change)
    with pytest.raises(HTTPException):
        verify_validation(envelope, settings.validator_token)


def test_expired_proof_rejected_even_with_signature(settings, make_object):
    envelope = bundle(settings, make_object)
    envelope.validation.expires_at = int(time.time()) - 1
    envelope.signature = sign_validation(envelope.validation, settings.validator_token)
    with pytest.raises(HTTPException):
        verify_validation(envelope, settings.validator_token)


def test_guard_cannot_be_reused_for_other_bytes(settings, make_object):
    envelope = bundle(settings, make_object)
    envelope.guard.object.content_base64 = "e30="
    with pytest.raises(HTTPException):
        verify_guard(envelope.guard, settings.signing_key, "MATCH")
