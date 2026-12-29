"""A bounded webhook worker with a local SQLite delivery log and simulated HTTP responses."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from typing import Callable

# One worker per demo database. All time values are integer seconds on a virtual clock.
SCENARIOS = {
    "throttle": [(429, 3), (503, 0), (200, 0)],
    "timeout": [(None, 0)],
    "invalid": [(400, 0)],
    "outage": [(503, 0)] * 4,
}


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS jobs (
        event TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL,
        attempts INTEGER NOT NULL, due INTEGER NOT NULL)""")


def enqueue(db, event, data):
    """Treat repeated events as no-ops. A reused ID with a different body is an error."""
    if not isinstance(event, str) or not event.strip():
        raise ValueError("Missing event ID")
    body = json.dumps(data, sort_keys=True, allow_nan=False)
    with db:
        result = db.execute("INSERT OR IGNORE INTO jobs VALUES(?,?, 'Queued', 0, 0)",
                            (event, body))
        if db.execute("SELECT payload FROM jobs WHERE event=?", (event,)).fetchone()[0] != body:
            raise ValueError("Event ID reused with another payload")
        return bool(result.rowcount)


def deliver(db, event: str, now: int, send: Callable) -> dict | None:
    """Claim one due event. The injected sender returns (status, retry_after_seconds).

    A timeout or a crash after claiming needs human review. A local transaction
    cannot establish whether the remote endpoint received an ambiguous request.
    """
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT payload, attempts FROM jobs WHERE event=? AND state IN ('Queued','Retry') AND due<=?",
            (event, now)).fetchone()
        if row is None:
            return None
        body, attempts = row
        attempts += 1
        db.execute("UPDATE jobs SET state='In flight', attempts=? WHERE event=?", (attempts, event))

    # No database lock during I/O. Never automatically reclaim an ambiguous send.
    try:
        status, hint = send(event, json.loads(body))
    except OSError:
        status, hint = None, 0
    wait = 0
    if status is None:
        state = "Review"
    elif 200 <= status < 300:
        state = "Delivered"
    elif status in (429, 502, 503, 504) and attempts < 4:
        wait = max(2 ** (attempts - 1), hint)
        state = "Retry"
    else:
        state = "Stopped"
    with db:
        db.execute("UPDATE jobs SET state=?, due=? WHERE event=?", (state, now + wait, event))
    return {"time": now, "attempt": attempts, "http": status, "state": state, "wait": wait}


def simulate(scenario: str):
    responses = iter(SCENARIOS[scenario])
    payload = {"symbol": "BTC-USD", "status": "OPEN", "findings": 7}
    with closing(sqlite3.connect(":memory:")) as db:
        setup(db)
        accepted = sum(enqueue(db, "feed-047", payload) for _ in range(3))
        history, now = [], 0
        while True:
            result = deliver(db, "feed-047", now, lambda *args: next(responses))
            history.append(result)
            if result["state"] != "Retry":
                break
            now += result["wait"]
        return {"requests": 3, "queued": accepted, "history": history}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS, nargs="?", default="throttle")
    print(json.dumps(simulate(parser.parse_args().scenario), indent=2))
