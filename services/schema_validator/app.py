import time

from fastapi import Depends, HTTPException, Request

from shared.contracts import GuardEnvelope, RoutingReceipt
from shared.database import connect
from shared.runtime import build_app, call, emit, require, secret, tokens, url
from shared.validation import ValidatedEnvelope, ValidationVerdict, sign_validation, verify_guard
from .rules import Rules, current, initialize
from .validation import validate


def create_app():
    guard_key = secret("GUARD_SIGNING_KEY")
    signing_key = secret("VALIDATOR_SIGNING_KEY")
    if guard_key == signing_key:
        raise ValueError("Signing keys must be independent")
    router_token = secret("VALIDATOR_ROUTER_TOKEN")
    router_url = url("ROUTER_URL", "http://storage-router:8000")
    app = build_app("schema-validator", tokens(guard="GUARD_VALIDATOR_TOKEN", admin="RULES_ADMIN_TOKEN", reader="RULES_READ_TOKEN"),
                    secret("VALIDATOR_AUDIT_TOKEN"), initialize=initialize)

    @app.get("/internal/rules")
    def get_rules(request: Request):
        require(request, "admin", "reader")
        return current()

    def administrator(request: Request):
        require(request, "admin")

    @app.put("/internal/rules", dependencies=[Depends(administrator)])
    def update_rules(rules: Rules):
        emit(app, "RULE_CHANGE_REQUESTED", "INFO", "ADMIN_AUTHORIZED", details=rules.model_dump())
        with connect() as db:
            result = db.execute("""UPDATE validation_rules SET version=version+1,
                max_value=%s, txt_max_lines=%s WHERE singleton
                RETURNING version, max_value, txt_max_lines""", (rules.max_value, rules.txt_max_lines)).fetchone()
        emit(app, "RULE_CHANGED", "INFO", "ADMIN_AUTHORIZED", details=result)
        return result

    @app.post("/internal/validate", response_model=RoutingReceipt)
    def check(envelope: GuardEnvelope, request: Request):
        require(request, "guard")
        try:
            verify_guard(envelope, guard_key, "MATCH")
        except HTTPException:
            emit(app, "PROOF_REJECTED", "BLOCK", "INVALID_GUARD_PROOF", object_id=str(envelope.object.object_id))
            raise
        snapshot = current()
        rules = Rules(max_value=snapshot["max_value"], txt_max_lines=snapshot["txt_max_lines"])
        valid, reason = validate(envelope.object.data(), envelope.verdict.actual_format, rules)
        verdict = ValidationVerdict(object_id=envelope.object.object_id, sha256=envelope.verdict.sha256,
            guard_signature=envelope.signature, actual_format=envelope.verdict.actual_format,
            validation_result="VALID" if valid else "INVALID", reason=reason,
            rules_version=snapshot["version"], expires_at=int(time.time()) + 120)
        emit(app, "SCHEMA_CHECKED", verdict.validation_result, reason, object_id=str(verdict.object_id),
             declared_format=envelope.verdict.declared_format, actual_format=verdict.actual_format,
             details={"rules_version": verdict.rules_version})
        outgoing = ValidatedEnvelope(guard=envelope, validation=verdict, signature=sign_validation(verdict, signing_key))
        receipt = RoutingReceipt.model_validate(call(app, "POST", router_url + "/internal/route", router_token,
                                                     json=outgoing.model_dump(mode="json")))
        expected = "MAIN" if valid else "QUARANTINE"
        if (receipt.object_id != verdict.object_id or receipt.sha256 != verdict.sha256
                or receipt.validation_result != verdict.validation_result or receipt.destination != expected):
            raise RuntimeError("Invalid storage receipt")
        return receipt

    return app
