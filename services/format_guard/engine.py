import hashlib
import logging

from shared.contracts import GuardVerdict, ObjectRequest

from .config import Settings
from .detection import detect
from .metrics import Metrics

logger = logging.getLogger(__name__)


def evaluate(obj: ObjectRequest, settings: Settings, metrics: Metrics) -> GuardVerdict:
    metrics.requests.inc()
    data = obj.data()
    actual = None
    result = "BLOCK"
    with metrics.duration.time():
        try:
            detection = detect(data, settings.max_file_bytes)
            actual, reason = detection.actual_format, detection.reason
            if actual is None:
                metrics.unknown.inc()
            elif actual not in settings.allowed_formats:
                reason = "FORMAT_FORBIDDEN"
            elif obj.declared_format not in settings.allowed_formats:
                reason = "DECLARED_FORMAT_FORBIDDEN"
            elif obj.declared_format != actual:
                reason = "FORMAT_MISMATCH"
            else:
                result, reason = "MATCH", "FORMAT_MATCH"
        except Exception:
            logger.exception("Recognition failed for object %s", obj.object_id)
            metrics.errors.labels(stage="recognition").inc()
            reason = "INTERNAL_ERROR"
        if result == "MATCH":
            metrics.accepted.inc()
        else:
            metrics.blocked.labels(reason=reason).inc()
    return GuardVerdict(
        object_id=obj.object_id, sha256=hashlib.sha256(data).hexdigest(),
        declared_format=obj.declared_format, actual_format=actual,
        format_result=result, reason=reason,
    )
