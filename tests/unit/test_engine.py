from dataclasses import replace

import pytest

from services.format_guard.engine import evaluate
from services.format_guard.metrics import Metrics
from shared.signing import sign_verdict, verify_verdict


def test_tc01_json_recognition_only(settings, make_object):
    verdict = evaluate(make_object(), settings, Metrics())
    assert verdict.format_result == "MATCH"
    assert verdict.actual_format == "JSON"


def test_tc02_xml_declared_json(settings, make_object):
    verdict = evaluate(make_object(b'<record/>', "JSON", "safe.json"), settings, Metrics())
    assert (verdict.actual_format, verdict.format_result, verdict.reason) == ("XML", "BLOCK", "FORMAT_MISMATCH")


def test_tc03_unknown(settings, make_object):
    assert evaluate(make_object(b'unknown', "TXT"), settings, Metrics()).format_result == "BLOCK"


def test_extension_is_not_evidence(settings, make_object):
    assert evaluate(make_object(filename="malicious.xml"), settings, Metrics()).actual_format == "JSON"


def test_format_allowlist(settings, make_object):
    config = replace(settings, allowed_formats=frozenset({"XML"}))
    assert evaluate(make_object(), config, Metrics()).reason == "FORMAT_FORBIDDEN"


def test_declared_forbidden(settings, make_object):
    assert evaluate(make_object(declared="EXE"), settings, Metrics()).reason == "DECLARED_FORMAT_FORBIDDEN"


def test_internal_exception_fails_closed(monkeypatch, settings, make_object):
    def broken(*args):
        raise RuntimeError("Parser failed")
    monkeypatch.setattr("services.format_guard.engine.detect", broken)
    assert evaluate(make_object(), settings, Metrics()).reason == "INTERNAL_ERROR"


def test_signature_binds_content_and_result(settings, make_object):
    verdict = evaluate(make_object(), settings, Metrics())
    signature = sign_verdict(verdict, settings.signing_key)
    assert verify_verdict(verdict, signature, settings.signing_key)
    for changes in ({"sha256": "0" * 64}, {"format_result": "BLOCK"}, {"declared_format": "XML"}):
        assert not verify_verdict(verdict.model_copy(update=changes), signature, settings.signing_key)


def test_no_default_secrets(settings):
    with pytest.raises(ValueError):
        replace(settings, ingestion_token="")
    with pytest.raises(ValueError):
        replace(settings, router_token=settings.validator_token)
