"""A restartable historical import. SQLite owns the cursor and the release decision."""
from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
COLUMNS = ("height", "timestamp", "tx_count", "weight")
START, STOP, PAGE = 839970, 840030, 10  # half-open height range
EVENT = f"blocks:{START}-{STOP - 1}"
BASE = "https://blockstream.info/api/blocks/"


def project(row):
    """Copy only the four integer fields used in the report."""
    out = {}
    for key in COLUMNS:
        x = row.get(key)
        if type(x) not in (int, str) or not str(x).isascii() or not str(x).isdigit():
            raise ValueError(f"Invalid field {key}")
        if not 0 < int(x) < 2**63:
            raise ValueError(f"Out of range {key}")
        out[key] = int(x)
    return out


def snapshot():
    with (ROOT / "blocks.csv").open(newline="", encoding="utf-8") as src:
        return [project(row) for row in csv.DictReader(src)]


def page_from(rows, start):
    """Reproduce the newest-first ordering of the historical pages."""
    return sorted((r for r in rows if start <= r["height"] < start + PAGE),
                  key=lambda r: r["height"], reverse=True)


def request_page(url):
    with urlopen(url, timeout=12) as response:
        return [project(row) for row in json.load(response)]


def verify(read=request_page):
    """Opt-in comparison with the public data. Never overwrites local inputs."""
    rows = snapshot()
    checked = 0
    for low in range(START, STOP, PAGE):
        expected = page_from(rows, low)
        high = low + PAGE - 1
        if [r["height"] for r in expected] != list(range(high, low - 1, -1)):
            raise ValueError(f"Invalid source snapshot at {low}")
        if read(BASE + str(high)) != expected:
            raise ValueError(f"Public page mismatch ending at {high}")
        checked += len(expected)
    low_point = next(r for r in rows if r["height"] == 839972)
    mirror = read("https://mempool.space/api/blocks/839972")
    if [r for r in mirror if r["height"] == 839972] != [low_point]:
        raise ValueError("Second source disagrees on block 839972")
    if len(rows) != checked:
        raise ValueError("Unexpected rows outside the window")
    return {"rows_verified": checked, "mirror_check": low_point}


def connect(path):
    db = sqlite3.connect(path)
    db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    return db


def cursor(db):
    return db.execute("SELECT next_height FROM checkpoint WHERE id = 1").fetchone()[0]


def ingest(db, start, records):
    """Only complete pages can advance the cursor. An equivalent normalized replay is safe."""
    if start not in range(START, STOP, PAGE):
        raise ValueError("Unexpected page boundary")
    page = sorted(tuple(project(r).values()) for r in records)
    if [row[0] for row in page] != list(range(start, start + PAGE)):
        raise ValueError("Invalid page coverage")
    with db:
        db.execute("BEGIN IMMEDIATE")
        expected = cursor(db)
        if start > expected:
            raise ValueError(f"Missing page starting at {expected}")
        if start < expected:
            stored = db.execute(
                "SELECT height, timestamp, tx_count, weight FROM blocks "
                "WHERE height >= ? AND height < ? ORDER BY height",
                (start, start + PAGE)).fetchall()
            if stored != page:
                raise ValueError(f"Changed replay at {start}")
            return "replay"
        db.executemany("INSERT INTO blocks VALUES (?,?,?,?)", page)
        db.execute("UPDATE checkpoint SET next_height=? WHERE id=1", (start + PAGE,))
    return "committed"


def publish(db):
    """Store the immutable release and one queued event, or roll both back."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        count, total = db.execute("SELECT count(*), sum(tx_count) FROM blocks").fetchone()
        if cursor(db) != STOP or count != STOP - START:
            raise ValueError("Export incomplete")
        prior = db.execute("SELECT total FROM releases WHERE event=?", (EVENT,)).fetchone()
        if prior is not None:
            if prior[0] != total:
                raise ValueError("Release total changed")
            return False
        payload = json.dumps({"from": START, "through": STOP - 1, "transactions": total},
                             sort_keys=True)
        db.execute("INSERT INTO releases VALUES(?,?)", (EVENT, total))
        db.execute("INSERT INTO jobs VALUES(?,?,'Queued',0,0)", (EVENT, payload))
    return True


def process(db, rows):
    """Resume from the first uncommitted height. Fetch pages outside write locks."""
    for start in range(cursor(db), STOP, PAGE):
        ingest(db, start, page_from(rows, start))
    return publish(db)


def time_anomalies(db):
    sql = """
        WITH ordered AS (
            SELECT height, timestamp - lag(timestamp) OVER (ORDER BY height) AS delta
            FROM blocks
        )
        SELECT height, delta FROM ordered WHERE delta < 0 ORDER BY height
    """
    return [{"height": h, "delta_seconds": delta} for h, delta in db.execute(sql)]


def timestamp_experiment(db):
    """Count records a strict time-only high-water mark would have skipped."""
    sql = """
        WITH ordered AS (
            SELECT height, timestamp, tx_count,
                   max(timestamp) OVER (
                       ORDER BY height ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
                   ) AS prior_max
            FROM blocks
        )
        SELECT height, tx_count FROM ordered WHERE timestamp <= prior_max ORDER BY height
    """
    skipped = db.execute(sql).fetchall()
    return {"skipped_heights": [row[0] for row in skipped],
            "skipped_transactions": sum(row[1] for row in skipped)}


def incident(rows):
    """Demonstrate an off-by-one at a page boundary without touching the snapshot."""
    indexed = {r["height"]: r for r in rows}
    copy = [indexed[839999] if r["height"] == 840000 else r for r in rows]
    unique = {r["height"]: r for r in copy}
    raw = sum(r["tx_count"] for r in copy)
    expected = sum(r["tx_count"] for r in rows)
    return {"rows": len(copy), "unique_heights": len(unique),
            "missing": sorted(set(indexed) - set(unique)),
            "raw_transactions": raw, "raw_shortfall": expected - raw,
            "after_dedup": sum(r["tx_count"] for r in unique.values()),
            "restored_total": expected}
