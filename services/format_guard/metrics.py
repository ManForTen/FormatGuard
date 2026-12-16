from prometheus_client import CollectorRegistry, Counter, Histogram


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.requests = Counter("format_guard_requests_total", "Objects checked", registry=self.registry)
        self.accepted = Counter("format_guard_accepted_total", "Format MATCH, before schema validation", registry=self.registry)
        self.blocked = Counter("format_guard_blocked_total", "Format BLOCK", ["reason"], registry=self.registry)
        self.unknown = Counter("format_guard_unknown_total", "Objects without a recognized format", registry=self.registry)
        self.errors = Counter("format_guard_errors_total", "Internal/dependency failures", ["stage"], registry=self.registry)
        self.duration = Histogram("format_guard_duration_seconds", "Content recognition and policy duration", registry=self.registry)
