"""Small controlled test against port-forwarded Django and Prometheus. Changes Guard replicas."""
import argparse
import time
from uuid import UUID

import httpx

from check_k8s import GUARD, ROOT, case, ready, scale, sql, verify

PROM = "http://127.0.0.1:19090/api/v1/"
FILTER = '{namespace="format-guard",app="format-guard"}'


def query(expr):
    result = httpx.get(PROM + "query", params={"query": expr}, trust_env=False, timeout=10)
    return result.raise_for_status().json()["data"]["result"]


def wait_for(description, test, timeout=150):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if test():
            print(time.strftime("%H:%M:%S"), description)
            return
        time.sleep(3)
    raise TimeoutError(description)


def targets(n):
    rows = query("up" + FILTER)
    return len(rows) == n and all(r["value"][1] == "1" for r in rows)


def counters():
    result = []
    for name in ("requests", "accepted", "blocked", "unknown", "errors"):
        rows = query(f"sum(format_guard_{name}_total" + FILTER + ")")
        if not rows and name not in ("blocked", "errors"):
            raise ValueError(name)
        result.append(int(float(rows[0]["value"][1])) if rows else 0)
    return result


def outage():
    return bool(query('ALERTS{alertname="FormatGuardUnavailable",alertstate="firing"}'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--series-only", action="store_true", help="Check block share without scaling")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    ready(GUARD, 1)
    wait_for("one Guard target UP", lambda: targets(1))
    env = dict(s.split("=", 1) for s in (ROOT / ".env.k8s").read_text().splitlines())
    with httpx.Client(base_url="http://127.0.0.1:18080", trust_env=False, timeout=40) as c:
        c.get("/login/").raise_for_status()
        assert c.post("/login/", data={"username": "admin", "password": env["WEB_ADMIN_PASSWORD"],
                      "csrfmiddlewaretoken": c.cookies["csrftoken"]}).status_code == 302
        c.headers["X-CSRFToken"] = c.cookies["csrftoken"]
        print("requests MATCH BLOCK unknown errors")
        before = counters()
        print("before", before)
        for _ in range(3):
            for n in range(1, 5):
                case(c, n)
        count = "SELECT count(*) FROM fg_audit.audit_events WHERE alert AND payload->>'event'='RULE_CHANGE_DENIED'"
        audits = int(sql(count))
        rules = c.get("/ui-api/rules/").raise_for_status().json()
        denied = c.post("/ui-api/demo/TC-05/").raise_for_status().json()
        assert denied["upstream_status"] == 403 and denied["audit_delivered"]
        assert int(sql(count)) == audits + 1 and c.get("/ui-api/rules/").json() == rules
        print("TC-05: 403, PostgreSQL alert +1, unchanged rules")
        expected = [v + d for v, d in zip(before, [12, 6, 6, 3, 0])]
        wait_for("counter delta verified", lambda: counters() == expected)
        print("after", counters())
        print("reasons", [(r["metric"]["reason"], r["value"][1])
                          for r in query("format_guard_blocked_total" + FILTER)])
        print("alerts", [r["metric"]["alertname"] for r in query('ALERTS{alertstate="firing"}')])
        if args.series_only:
            wait_for("FormatGuardBlockShare firing", lambda: query(
                'ALERTS{alertname="FormatGuardBlockShare",alertstate="firing"}'))
            return
        try:
            names = scale(GUARD, 3)
            wait_for("three Guard targets UP", lambda: targets(3))
            assert {r["metric"]["pod"] for r in query("up" + FILTER)} == names
            case(c, 1)
            time.sleep(25)
            scale(GUARD, 0)
            response = c.post("/ui-api/demo/TC-01/")
            assert response.status_code == 503
            row = response.json()
            assert row["result"]["decision"] == "BLOCK" and row["result"]["destination"] == "NONE"
            print("Fail Closed 503 BLOCK")
            verify(str(UUID(row["object_id"])), "NONE", "-")
            wait_for("no targets; FormatGuardUnavailable firing", lambda: targets(0) and outage())
            time.sleep(20)
        finally:
            scale(GUARD, 1)
        wait_for("one target restored, alert cleared", lambda: targets(1) and not outage())
        case(c, 1)
        print("monitoring checks passed")


if __name__ == "__main__":
    main()
