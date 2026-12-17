"""Re-read Prometheus during retention. Optionally capture real Grafana pages."""
import argparse
import csv
from pathlib import Path

import httpx

from check_compose import APIS
from load_test import PROM, ROOT, save


def measurements(folder, windows):
    output = []
    with httpx.Client(timeout=20, trust_env=False) as client:
        for window in windows:
            end = float(window["end_unix"])
            n = int(window["replicas"])
            def read(expr, at=end):
                res = client.get(PROM+"query", params={"query":expr,"time":at}).raise_for_status()
                return res.json()["data"]["result"]

            def delta(metric):
                def total(at):
                    rows = read("sum(format_guard_"+metric+'{namespace="format-guard"})', at)
                    return float(rows[0]["value"][1]) if rows else 0
                return total(end) - total(end-44)

            checks = delta("requests_total")
            matched = delta("accepted_total")
            blocked = delta("blocked_total")
            unknown = delta("unknown_total")
            duration = 1000*delta("duration_seconds_sum")/delta("duration_seconds_count")
            up = read('min_over_time(up{namespace="format-guard",app!=""}[60s])')
            healthy = [row["metric"]["app"] for row in up if row["value"][1] == "1"]
            assert set(healthy) == set(APIS) and healthy.count("format-guard") == n
            peak = read('max_over_time(sum(rate(format_guard_requests_total{namespace="format-guard"}[2m]))[60s:5s])')
            assert (checks, matched, blocked, unknown) == (72, 36, 36, 18)
            output.append(dict(replicas=n, parallel=window["parallel"], checks=checks, matched=matched,
                               blocked=blocked, unknown=unknown, guard_mean_ms=duration,
                               peak_2m_rps=float(peak[0]["value"][1]), healthy_targets=len(healthy)))
            print(output[-1])
    save(folder/"guard.csv", output)


def screenshots(folder, windows):
    from playwright.sync_api import sync_playwright
    env = dict(s.split("=", 1) for s in (ROOT/".env.grafana").read_text().splitlines())
    base = "http://127.0.0.1:13000"
    with sync_playwright() as tool:
        browser = tool.chromium.launch()
        context = browser.new_context(viewport={"width": 1580, "height": 1180}, locale="ru-RU")
        assert context.request.post(base+"/login", data={"user": env["admin-user"],
                                                        "password": env["admin-password"]}).ok
        page = context.new_page()
        page.set_default_timeout(90000)
        for n in ("1", "3"):
            ends = [float(w["end_unix"]) for w in windows if w["replicas"] == n]
            if not ends:
                continue
            start, end = int((min(ends)-60)*1000), int(max(ends)*1000)
            for name in ("guard", "services", "resources"):
                url = f"{base}/d/fg-{name}/view?from={start}&to={end}&kiosk=1&refresh=off"
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_function(r"""() => document.querySelectorAll('canvas').length >= 4
                                          && /\n\d+/.test(document.body.innerText)""")
                page.wait_for_timeout(3200)
                print(n, name, page.locator("body").inner_text()[:145], flush=True)
                page.screenshot(path=str(folder/f"{name}-{n}.png"), full_page=True)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    with (args.folder/"resources.csv").open() as source:
        windows = list(csv.DictReader(source))
    measurements(args.folder, windows)
    if args.screenshots:
        screenshots(args.folder, windows)
