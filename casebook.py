"""Run all three backend cases or expose their reproducible results on localhost."""
from __future__ import annotations

import argparse
import json
import tempfile
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import delivery
import pipeline as pipe
import reconcile


def run():
    rows = pipe.snapshot()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "run.db"
        with closing(pipe.connect(path)) as db:
            for offset in range(0, 30, pipe.PAGE):
                first = pipe.START + offset
                pipe.ingest(db, first, pipe.page_from(rows, first))
            resume_at = pipe.cursor(db)
        # Reopen a file-backed database after a simulated interruption.
        with closing(pipe.connect(path)) as db:
            replay = pipe.ingest(db, resume_at - pipe.PAGE,
                                 pipe.page_from(rows, resume_at - pipe.PAGE))
            published = pipe.process(db, rows)
            second_release = pipe.process(db, rows)
            count, total = db.execute("SELECT count(*), sum(tx_count) FROM blocks").fetchone()
            intake = {"restart_height": resume_at, "repeated_page": replay,
                      "stored_blocks": count, "transactions": total,
                      "reverse_timestamps": pipe.time_anomalies(db),
                      "timestamp_only": pipe.timestamp_experiment(db),
                      "first_release": published, "second_release": second_release,
                      "injected_fault": pipe.incident(rows)}
            responses = iter(delivery.SCENARIOS["throttle"])
            attempts, now = [], 0
            while True:
                step = delivery.deliver(db, pipe.EVENT, now, lambda *_: next(responses))
                attempts.append(step)
                if step["state"] != "Retry":
                    break
                now += step["wait"]
            queued = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            outbound = {"event": pipe.EVENT, "jobs_created": queued, "attempts": attempts,
                        "timeout_case": delivery.simulate("timeout")["history"]}
    before, after = reconcile.scenarios()
    return {"pipeline": intake, "webhooks": outbound,
            "payments": {"before": before, "after": after}}


def server(port, reports, bind="127.0.0.1"):
    """Serve only the bundled demo data. No file paths or user input are evaluated."""
    routes = {"/v1/" + key: data for key, data in reports.items()}
    routes["/health"] = {"status": "ok"}
    routes["/"] = {"scope": "offline casebook", "routes": sorted(routes)}

    class ReadOnly(BaseHTTPRequestHandler):
        def do_GET(self):
            key = urlsplit(self.path).path
            item = routes.get(key)
            body = json.dumps(item if item is not None else {"error": "unknown route"},
                              indent=2).encode("utf-8")
            self.send_response(200 if item is not None else 404)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((bind, port), ReadOnly)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="local read-only JSON demo")
    mode.add_argument("--verify", action="store_true", help="compare public API pages")
    mode.add_argument("--json", action="store_true", help="print full report")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--container", action="store_true",
                        help="listen inside the container network, publish on host loopback only")
    args = parser.parse_args()
    if args.container and not args.serve:
        parser.error("--container requires --serve")
    if args.verify:
        print(json.dumps(pipe.verify(), indent=2))
        return
    reports = run()
    if args.serve:
        bind = "0.0.0.0" if args.container else "127.0.0.1"
        with server(args.port, reports, bind) as http:
            print(f"Demo listening at http://{bind}:{http.server_port}/", flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
    elif args.json:
        print(json.dumps(reports, indent=2))
    else:
        data = reports["pipeline"]
        fault = data["injected_fault"]
        hooks = reports["webhooks"]
        bills = reports["payments"]
        print(f"Resume at {data['restart_height']} | {data['stored_blocks']} blocks | "
              f"{data['transactions']:,} transactions")
        print(f"Fault replay | {fault['rows']} rows | {fault['unique_heights']} heights | "
              f"{fault['raw_shortfall']} transactions short")
        for event in data['reverse_timestamps']:
            print(f"Timestamp | block {event['height']} | {event['delta_seconds']}s")
        missed = data["timestamp_only"]
        print(f"Time-only cursor | {missed['skipped_heights']} skipped | "
              f"{missed['skipped_transactions']:,} transactions missed")
        print(f"Delivery | {hooks['jobs_created']} job | " + " -> ".join(
            f"{r['http']} at {r['time']}s" for r in hooks["attempts"]))
        print(f"Ambiguous timeout | {hooks['timeout_case'][0]['state']}")
        print(f"Invoices matched | {bills['before']['matched']} -> "
              f"{bills['after']['matched']} of {len(bills['after']['invoices'])}")


if __name__ == "__main__":
    main()
