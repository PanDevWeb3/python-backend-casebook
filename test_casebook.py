"""End-to-end restart, rollback, snapshot provenance and loopback API tests."""
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import casebook
import pipeline as p


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.rows = p.snapshot()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.db"
        self.db = p.connect(self.path)
        self.addCleanup(self.db.close)
        self.first = p.page_from(self.rows, p.START)

    def count(self, table):
        return self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_reopen_and_resume(self):
        p.ingest(self.db, p.START, self.first)
        self.db.close()
        with closing(p.connect(self.path)) as reopened:
            self.assertEqual(p.cursor(reopened), p.START + 10)
            self.assertTrue(p.process(reopened, self.rows))
            self.assertEqual(reopened.execute("SELECT total FROM releases").fetchone(), (226616,))

    def test_page_replay_is_order_independent(self):
        p.ingest(self.db, p.START, self.first)
        self.assertEqual(p.ingest(self.db, p.START, reversed(self.first)), "replay")
        self.assertEqual(self.count("blocks"), 10)

    def test_changed_replay(self):
        p.ingest(self.db, p.START, self.first)
        self.first[0]["tx_count"] += 1
        with self.assertRaisesRegex(ValueError, "Changed replay"):
            p.ingest(self.db, p.START, self.first)

    def test_duplicate_masks_gap(self):
        self.first[5] = self.first[6]
        with self.assertRaisesRegex(ValueError, "coverage"):
            p.ingest(self.db, p.START, self.first)
        self.assertEqual(p.cursor(self.db), p.START)
        self.assertEqual(self.count("blocks"), 0)

    def test_skip_page_rejected(self):
        with self.assertRaisesRegex(ValueError, "Missing page"):
            p.ingest(self.db, p.START + 10, p.page_from(self.rows, p.START + 10))

    def test_invalid_data(self):
        for value in (True, 1.1, "NaN", "0", 2**63):
            with self.subTest(value=value), self.assertRaises(ValueError):
                p.project(dict(self.first[0], tx_count=value))

    def test_mid_page_failure_rolls_back(self):
        self.db.execute("""CREATE TRIGGER abort_row BEFORE INSERT ON blocks
                            WHEN NEW.height = 839975 BEGIN SELECT RAISE(ABORT,'fault'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            p.ingest(self.db, p.START, self.first)
        self.assertEqual((self.count("blocks"), p.cursor(self.db)), (0, p.START))

    def test_incomplete_window_has_no_event(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.publish(self.db)
        self.assertEqual(self.count("jobs"), 0)

    def test_outbox_write_failure_and_retry(self):
        self.db.execute("""CREATE TRIGGER abort_job BEFORE INSERT ON jobs
                            BEGIN SELECT RAISE(ABORT,'fault'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            p.process(self.db, self.rows)
        self.assertEqual(self.count("blocks"), 60)
        self.assertEqual((self.count("releases"), self.count("jobs")), (0, 0))
        self.db.execute("DROP TRIGGER abort_job")
        self.assertTrue(p.process(self.db, self.rows))
        self.assertFalse(p.process(self.db, self.rows))
        self.assertEqual((self.count("releases"), self.count("jobs")), (1, 1))

    def test_timestamp_reversal_kept(self):
        p.process(self.db, self.rows)
        self.assertEqual(p.time_anomalies(self.db), [{"height": 839972, "delta_seconds": -99}])
        self.assertEqual(self.count("blocks"), 60)

    def test_time_only_cursor_skips_two_blocks(self):
        p.process(self.db, self.rows)
        self.assertEqual(p.timestamp_experiment(self.db),
                         {"skipped_heights": [839972, 839973], "skipped_transactions": 2795})

    def test_published_payload_matches_release(self):
        p.process(self.db, self.rows)
        row = self.db.execute("""SELECT releases.total, jobs.payload, jobs.state FROM releases
                                 JOIN jobs USING(event) WHERE event=?""", (p.EVENT,)).fetchone()
        self.assertEqual(json.loads(row[1]), {"from": 839970, "through": 840029,
                                              "transactions": row[0]})
        self.assertEqual(row[2], "Queued")

    def test_accounting_after_dedup(self):
        self.assertEqual(p.incident(self.rows), dict(
            rows=60, unique_heights=59, missing=[840000], raw_transactions=225894,
            raw_shortfall=722, after_dedup=223566, restored_total=226616))

    def test_verification_without_network(self):
        def read(url):
            height = int(url.rsplit("/", 1)[-1])
            return p.page_from(self.rows, height - 9)
        self.assertEqual(p.verify(read)["rows_verified"], 60)
        with self.assertRaisesRegex(ValueError, "Second source"):
            p.verify(lambda url: [] if "mempool.space" in url else read(url))

    def test_integration_release_replay(self):
        report = casebook.run()
        self.assertTrue(report["pipeline"]["first_release"])
        self.assertFalse(report["pipeline"]["second_release"])
        self.assertEqual(report["webhooks"]["jobs_created"], 1)
        self.assertEqual([a["http"] for a in report["webhooks"]["attempts"]], [429, 503, 200])


class LocalAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = casebook.run()
        cls.http = casebook.server(0, cls.reports)
        cls.base = f"http://127.0.0.1:{cls.http.server_port}"
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join(timeout=2)

    def test_json_endpoints(self):
        for name, report in self.reports.items():
            with self.subTest(name=name), urlopen(self.base + "/v1/" + name, timeout=3) as res:
                self.assertEqual(res.headers.get_content_type(), "application/json")
                self.assertEqual(json.load(res), report)

    def test_unknown_path(self):
        with self.assertRaises(HTTPError) as ctx:
            urlopen(self.base + "/unknown", timeout=3)
        with ctx.exception as error:
            self.assertEqual(error.code, 404)
            self.assertEqual(json.load(error), {"error": "unknown route"})

    def test_method_is_read_only(self):
        with self.assertRaises(HTTPError) as ctx:
            urlopen(Request(self.base + "/v1/payments", method="POST"), timeout=3)
        with ctx.exception as error:
            self.assertEqual(error.code, 501)


if __name__ == "__main__":
    unittest.main()
