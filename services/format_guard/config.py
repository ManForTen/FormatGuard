import os
from dataclasses import dataclass
from urllib.parse import urlparse

from .detection import FORMATS


@dataclass(frozen=True)
class Settings:
    ingestion_token: str
    validator_token: str
    router_token: str
    audit_token: str
    signing_key: str
    validator_url: str = "http://schema-validator:8000"
    router_url: str = "http://storage-router:8000"
    audit_url: str = "http://audit-alert:8000"
    allowed_formats: frozenset[str] = FORMATS
    max_file_bytes: int = 1024 * 1024
    timeout_seconds: float = 5.0

    def __post_init__(self):
        secrets = [self.ingestion_token, self.validator_token, self.router_token, self.audit_token, self.signing_key]
        if any(len(secret) < 32 for secret in secrets) or len(set(secrets)) != len(secrets):
            raise ValueError("Five distinct secrets of at least 32 characters are required")
        if not self.allowed_formats or not self.allowed_formats <= FORMATS:
            raise ValueError("Invalid format allowlist")
        if not 1 <= self.max_file_bytes <= 1024 * 1024 or not 0 < self.timeout_seconds <= 30:
            raise ValueError("Invalid resource limits")
        for url in (self.validator_url, self.router_url, self.audit_url):
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
                raise ValueError("Invalid internal service URL")

    @classmethod
    def from_env(cls):
        return cls(
            ingestion_token=os.environ["INGESTION_GUARD_TOKEN"],
            validator_token=os.environ["GUARD_VALIDATOR_TOKEN"],
            router_token=os.environ["GUARD_ROUTER_TOKEN"],
            audit_token=os.environ["GUARD_AUDIT_TOKEN"],
            signing_key=os.environ["GUARD_SIGNING_KEY"],
            validator_url=os.getenv("VALIDATOR_URL", "http://schema-validator:8000"),
            router_url=os.getenv("ROUTER_URL", "http://storage-router:8000"),
            audit_url=os.getenv("AUDIT_URL", "http://audit-alert:8000"),
            allowed_formats=frozenset(os.getenv("ALLOWED_FORMATS", "JSON,XML,CSV,TXT").split(",")),
            max_file_bytes=int(os.getenv("MAX_FILE_BYTES", "1048576")),
            timeout_seconds=float(os.getenv("DOWNSTREAM_TIMEOUT_SECONDS", "5")),
        )
