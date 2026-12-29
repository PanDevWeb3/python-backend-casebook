"""Compare every read-only demo route to the committed receipt on loopback."""
import argparse
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request

CLIENT = build_opener(ProxyHandler({}))


def check(url, expected_status, expected_body=None, method="GET"):
    try:
        response = CLIENT.open(Request(url, method=method), timeout=3)
    except HTTPError as exc:
        response = exc
    with response as res:
        if res.status != expected_status:
            raise ValueError(f"{method} {url}: expected {expected_status}, received {res.status}")
        if expected_body is not None:
            if res.headers.get_content_type() != "application/json":
                raise ValueError(f"{url}: expected JSON")
            if json.load(res) != expected_body:
                raise ValueError(f"{url}: response differs from reference")
    print(f"PASS  {expected_status}  {method}  {url}")


def verify(port, wait=0):
    base = f"http://127.0.0.1:{port}"
    reports = json.loads(Path(__file__).with_name("report.json").read_text(encoding="utf-8"))
    deadline = time.monotonic() + wait
    while True:
        try:
            check(base + "/health", 200, {"status": "ok"})
            break
        except (URLError, OSError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    routes = ["/v1/payments", "/v1/pipeline", "/v1/webhooks"]
    check(base + "/", 200, {"scope": "offline casebook", "routes": ["/health"] + routes})
    for route in routes:
        check(base + route, 200, reports[route.split("/")[-1]])
    check(base + "/missing", 404, {"error": "unknown route"})
    check(base + "/v1/payments", 501, method="POST")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for startup")
    args = parser.parse_args()
    verify(args.port, args.wait)
