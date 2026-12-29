# Python Backend Developer | Data Pipelines & API Integration

**PyFeed Lab** · Independent project · December 2026 · Japan

[中文工作笔记](NOTES.zh-CN.md) · [Engineering notes](FIELDNOTES.md) · [Example output](report.json) · [Interactive portfolio](https://pandevweb3.github.io/market-data-lab/#experience)

I built a small Python backend to answer a practical question. After an import stops halfway through a page, how do I know which records to fetch again and whether a notification already went out?

![One time reversal. A timestamp-only cursor would skip two Bitcoin blocks containing 2,795 transactions.](cursor.svg)

[![Backend checks](https://github.com/PanDevWeb3/python-backend-casebook/actions/workflows/ci.yml/badge.svg)](https://github.com/PanDevWeb3/python-backend-casebook/actions/workflows/ci.yml) · [Run with Docker](HANDOFF.md) · [Check all API responses](verify_api.py)

**For a reviewer with five minutes** — start the read-only API and run the [acceptance checks](HANDOFF.md). Compare the fault replay with the recovered import. The checks also show how a missing route and an unsupported write behave.

## Review the work

| Case | What I implemented | Evidence |
| --- | --- | --- |
| [Resuming an API import](FIELDNOTES.md#1-the-clock-went-back) | Paginated reads, SQL checks, page checkpoints and restart handling | [Python](pipeline.py) · [SQL](schema.sql) · [60 public records](blocks.csv) |
| [Publishing a complete batch](FIELDNOTES.md#2-the-export-still-had-60-rows) | Fault replay, duplicate detection and an atomic release with a pending notification | [Rollback tests](test_casebook.py) · [Interactive audit](https://pandevweb3.github.io/market-data-lab/bitcoin.html) |
| [Retrying an API call](FIELDNOTES.md#3-the-receiver-might-have-it) | A SQLite worker with a retry limit and manual review for ambiguous timeouts | [Worker](delivery.py) · [Replay](https://pandevweb3.github.io/market-data-lab/webhooks.html) |
| [Reconciling six invoices](FIELDNOTES.md#4-the-smallest-unit-mattered) | Exact token arithmetic, duplicate event checks and explanations for held transfers | [Matcher](reconcile.py) · [Tests](test_workflows.py) · [Demo](https://pandevweb3.github.io/market-data-lab/payments.html) |

The Bitcoin snapshot is historical public data. I injected the ingestion fault locally. The invoices, HTTP responses and delivery attempts are simulations. No live wallet, customer data or external notifications are involved.

## Run it in a minute

From the repository root, use Python 3.10+ with SQLite 3.25+ and the standard library. The CI matrix runs on Python 3.10, 3.12 and 3.13. No credentials or third-party packages are required.

```sh
python casebook.py
python -m unittest -v
```

```text
Resume at 840000 | 60 blocks | 226,616 transactions
Fault replay | 60 rows | 59 heights | 722 transactions short
Timestamp | block 839972 | -99s
Time-only cursor | [839972, 839973] skipped | 2,795 transactions missed
Delivery | 1 job | 429 at 0s -> 503 at 3s -> 200 at 5s
Ambiguous timeout | Review
Invoices matched | 2 -> 4 of 6
```

Each run creates a temporary SQLite file, closes it after three pages, reopens it and replays the last page. The worker consumes the event created by the import. The invoice comparison runs separately. The file is removed on exit. Run `python casebook.py --json` for the [full report](report.json).

## Inspect the API

```sh
python casebook.py --serve
```

Open [the local index](http://127.0.0.1:8765/) after starting the server. Use `--port 8766` if needed. Stop it with Ctrl+C. The server computes one fixed snapshot at startup and binds to loopback by default. The Docker image uses a separate container bind with a loopback-only host port.

| GET path | Response |
| --- | --- |
| `/health` | Process status |
| `/v1/pipeline` | Restart height, timestamp experiment and the separate duplicate-row replay |
| `/v1/webhooks` | Release event, attempt times, statuses and a separate timeout scenario |
| `/v1/payments` | Before and after invoice snapshots with reasons for held events |

An unknown path returns HTTP 404. The built-in server returns 501 for unimplemented methods such as POST. This is a local inspection tool. It has no authentication or write endpoints.

## Verify the data

```sh
python casebook.py --verify
```

Only this optional command contacts public services. It compares six [Blockstream Esplora](https://github.com/Blockstream/esplora/blob/master/API.md) pages to the 60 bundled records, then checks block 839972 against [mempool.space](https://mempool.space/api/blocks/839972). A network error or mismatch fails the command and leaves the CSV unchanged.

## Scope and provenance

I extended [Market Data Lab](https://github.com/PanDevWeb3/market-data-lab) with a restartable import, a transaction that couples release and notification, a local JSON API and a SQL experiment. The four-column snapshot, reconciliation and delivery modules, synthetic transfers and their 17 tests come from that project. This repository has **35 tests**, including those 17. The suites overlap.

[Design decisions and limits](FIELDNOTES.md) · [中文复盘](NOTES.zh-CN.md) · [Contact PyFeed Lab](https://cryptojobslist.com/@pyfeedlab)
