# Backend field notes

[Overview](README.md) · [中文工作笔记](NOTES.zh-CN.md) · [Machine-readable results](report.json)

I used the same question for each exercise. What would make the output look plausible while still being wrong?

## 1. The clock went back

I expected a strict timestamp filter to be a reasonable way to resume an import. Three adjacent rows in the [Bitcoin snapshot](blocks.csv) were enough to disprove that assumption for this dataset.

| Height | Timestamp on 19 April 2024, UTC | Transactions | Keep if later than every previous timestamp? |
| ---: | --- | ---: | --- |
| 839971 | 20:22:33 | 2,875 | Yes |
| 839972 | 20:20:54 | 1 | No |
| 839973 | 20:21:31 | 2,794 | No |
| 839974 | 20:36:16 | 2,904 | Yes |

The second row moves back 99 seconds. The third moves forward 37 seconds relative to its neighbor, but it still trails the previous maximum by 62 seconds. A check against the immediately preceding timestamp flags just one reversal. A filter that keeps only records newer than the running maximum skips **two rows and 2,795 transactions**.

I checked height 839972, its timestamp, transaction count and weight against [Blockstream](https://blockstream.info/api/blocks/839979) and [mempool.space](https://mempool.space/api/blocks/839972). Both reported the same four fields. I kept the record and changed how the importer decides where to resume.

### The query that exposed the second skip

```sql
WITH ordered AS (
    SELECT height, timestamp, tx_count,
           max(timestamp) OVER (
               ORDER BY height ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
           ) AS prior_max
    FROM blocks
)
SELECT height, tx_count
FROM ordered
WHERE timestamp <= prior_max
ORDER BY height;
```

I exclude the current row from the window. Including it would make every timestamp less than or equal to its own running maximum.

### Change and regression check

The [importer](pipeline.py) expects the next block height. It accepts ten consecutive heights per page in either order. On restart, an identical normalized page is a no-op. A changed replay or missing height blocks progress. The database saves the records and cursor in one transaction.

```sh
python -m unittest -v test_casebook.PipelineTests.test_time_only_cursor_skips_two_blocks
python -m unittest -v test_casebook.PipelineTests.test_reopen_and_resume
```

This is a fixed historical window. For a live chain I would also store block identity, compare parent links and define a rollback policy for reorganizations. Height alone cannot tell me if a block was replaced.

## 2. The export still had 60 rows

I introduced a different failure in a copy of the snapshot. I repeated block 839999 at the start of the next page and dropped 840000. The row count stayed at 60. The time-only filter from the first exercise is disabled here.

| Stage | Calculation | Transaction count |
| --- | --- | ---: |
| Complete export | Sum of the 60 heights | 226,616 |
| Faulty copy | Remove 3,050 and repeat 2,328 | 225,894 |
| Collapse the duplicate | Subtract the extra 2,328 | 223,566 |
| Restore height 840000 | Add the original 3,050 | 226,616 |

The first discrepancy is **722**. After deduplication the discrepancy grows to **3,050**. A manual adjustment of 722 would balance the total while leaving the wrong records in place. My recovery check therefore compares the exact set of heights before releasing a batch.

### Where I would interrupt the worker

| Interruption | Expected durable state | What the next run does |
| --- | --- | --- |
| Sixth insert in the first page fails | Zero rows, next height 839970 | Read the entire page again |
| Process exits after three pages | 30 rows, next height 840000 | Verify the replay, then import the remaining pages |
| Queue insert fails during release | 60 rows, zero releases, zero jobs | Retry publication without fetching committed pages |
| Import runs after a successful release | One release and one job | Leave both untouched |

I used SQLite triggers in [the tests](test_casebook.py) to force two of these failures. That let me inspect the database after an actual failed write. I also checked that the event payload matches the release total.

**Support handoff.** Hold the affected export. Request the page covering 840000–840009. Compare the earlier copy with the source, then check for 60 consecutive heights and a total of 226,616 in this fixture. Keep the original file for the investigation.

## 3. The receiver might have it

The import creates an event named `blocks:839970-840029`. The [worker](delivery.py) claims a job inside SQLite, releases the database lock, and calls an injected sender. The exercise uses a simulated clock.

| Time | Simulated response | Decision |
| ---: | --- | --- |
| 0 s | 429 with a three-second delay | Respect that delay |
| 3 s | 503 | Wait two more seconds |
| 5 s | 200 | Mark the job delivered |

A different test simulates a timeout after dispatch. I cannot infer from the missing response whether the receiver acted. The worker records `Review` and schedules no automatic resend. An abrupt crash after claiming a job can leave it `In flight`. That state also needs investigation.

**What I would ask the receiver.** Can you check whether the event ID appears in your processing log and whether processing finished? Please omit credentials and customer details.

The release and queue write are atomic locally. Remote delivery still depends on the receiving system. For production I would require a receiver-side deduplication key, a review queue for ambiguous sends, and a documented limit for repeated failures. A local record alone cannot prove a remote effect occurred exactly once.

```sh
python delivery.py timeout
python delivery.py outage
python -m unittest -v test_casebook.PipelineTests.test_outbox_write_failure_and_retry
```

## 4. The smallest unit mattered

In the [simulated invoice file](wallets.json), INV-305 asks for 45 tokens and receives 45.000001. Rounding both numbers to two decimal places makes the invoice appear settled. The [matcher](reconcile.py) converts the strings to integers in millionths of a token before comparison. The discrepancy is one unit.

INV-302 exposed a different trap. Two transfer logs share a transaction ID, but have distinct log indices. They contribute 30 and 50, and both belong on the 80-token invoice. I use the network, transaction ID and log index together to identify an event. Conflicting copies of the same event go to review.

In the second snapshot, INV-303 receives the remaining 15 and INV-304 gains final confirmation for 90. Exact matches rise from two to four. INV-305 remains overpaid and INV-306 still lacks a qualifying transfer. Those outcomes can be inspected together in the [JSON report](report.json).

```sh
python reconcile.py wallets.json
python -m unittest -v test_workflows.MatchingTests
```

The fixture assumes one token precision and normalized identifiers supplied upstream. Before adapting the matcher to other assets I would make the precision an explicit part of the asset contract. This exercise never moves funds or posts a ledger entry.

## What I would keep in code review

1. Ask which field proves that a batch is complete. Test the answer with a duplicate that masks a gap.
2. Interrupt a write halfway through. Reopen the database and inspect what survived.
3. Distinguish a rejected request from an unknown outcome before deciding to resend.
4. Keep the original values in the report so support can explain a discrepancy to the person who reported it.
