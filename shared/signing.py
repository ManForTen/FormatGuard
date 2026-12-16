import hashlib
import hmac
import json

from shared.contracts import GuardVerdict


def sign_verdict(verdict: GuardVerdict, key: str) -> str:
    canonical = json.dumps(verdict.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hmac.new(key.encode(), canonical.encode(), hashlib.sha256).hexdigest()


def verify_verdict(verdict: GuardVerdict, signature: str, key: str) -> bool:
    return hmac.compare_digest(sign_verdict(verdict, key), signature)
