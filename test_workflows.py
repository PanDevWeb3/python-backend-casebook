"""Tests for the payment comparison and outbound notification work samples."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import delivery
from reconcile import units, reconcile, scenarios


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.invoice = dict(invoice="A", chain="base", token="demo-usdc", recipient="shop", amount="25")
        self.event = dict(self.invoice, tx="1", log=0, final=True)

    def run_match(self, *rows):
        return reconcile([self.invoice], list(rows))

    def test_exact_six_places(self):
        result = self.run_match(dict(self.event, amount="25.000001"))
        self.assertEqual(result["invoices"][0]["difference"], "0.000001")
        self.assertEqual(result["invoices"][0]["status"], "Excess")

    def test_malformed_amounts(self):
        for value in ("-1", "0.0", "1e6", "0.0000009", "NaN", 25.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                units(value)

    def test_duplicate_copy(self):
        result = self.run_match(self.event, dict(self.event, amount="25.00"))
        self.assertEqual((result["matched"], result["duplicates"]), (1, 1))

    def test_split_one_transaction(self):
        result = self.run_match(dict(self.event, amount="12.30"),
                                dict(self.event, amount="12.70", log=1))
        self.assertEqual(result["matched"], 1)

    def test_reversed_conflicts(self):
        other = dict(self.event, amount="26")
        first = self.run_match(self.event, other)
        self.assertEqual(first, self.run_match(other, self.event))
        self.assertEqual(first["invoices"][0]["received"], "0")
        self.assertEqual(first["holds"][0]["reason"], "Conflicting copies")

    def test_wrong_route(self):
        for key in ("recipient", "token", "chain", "invoice"):
            with self.subTest(key=key):
                self.assertEqual(self.run_match(dict(self.event, **{key: "unknown"}))["matched"], 0)

    def test_pending_and_invalid_confirmation(self):
        self.assertEqual(self.run_match(dict(self.event, final=False))["matched"], 0)
        with self.assertRaises(ValueError):
            self.run_match(dict(self.event, final="false"))

    def test_invoice_uniqueness(self):
        with self.assertRaises(ValueError):
            reconcile([self.invoice] * 2, [])

    def test_demo_snapshots(self):
        a, b = scenarios()
        self.assertEqual((a["matched"], b["matched"]), (2, 4))
        self.assertEqual([row["difference"] for row in b["invoices"]][-2:], ["0.000001", "-60"])


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "queue.db"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        delivery.setup(self.db)
        delivery.enqueue(self.db, "alert", {"seq": 1})

    def send(self, sender, now=0):
        return delivery.deliver(self.db, "alert", now, sender)

    def test_conflicting_id(self):
        with self.assertRaises(ValueError):
            delivery.enqueue(self.db, "alert", {"seq": 2})

    def test_restart_after_delivery(self):
        self.send(lambda *_: (204, 0))
        with closing(sqlite3.connect(self.path)) as fresh:
            self.assertFalse(delivery.enqueue(fresh, "alert", {"seq": 1}))
            self.assertIsNone(delivery.deliver(fresh, "alert", 5, self.fail))

    def test_retry_window(self):
        send = Mock(side_effect=[(429, 9), (200, 0)])
        self.send(send)
        self.assertIsNone(self.send(send, 8))
        self.assertEqual(self.send(send, 9)["state"], "Delivered")
        self.assertEqual(send.call_count, 2)

    def test_timeout_needs_review(self):
        send = Mock(side_effect=TimeoutError)
        self.assertEqual(self.send(send)["state"], "Review")
        self.assertIsNone(self.send(send, 60))
        send.assert_called_once_with("alert", {"seq": 1})

    def test_worker_interruption(self):
        with self.assertRaises(RuntimeError):
            self.send(Mock(side_effect=RuntimeError))
        self.assertIsNone(self.send(self.fail, 60))
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0], "In flight")

    def test_permanent_error(self):
        events = delivery.simulate("invalid")["history"]
        self.assertEqual([e["state"] for e in events], ["Stopped"])

    def test_attempt_cap(self):
        attempts = delivery.simulate("outage")["history"]
        self.assertEqual([e["time"] for e in attempts], [0, 1, 3, 7])
        self.assertEqual(attempts[-1]["state"], "Stopped")

    def test_trace(self):
        result = delivery.simulate("throttle")
        self.assertEqual((result["requests"], result["queued"]), (3, 1))
        self.assertEqual([e["time"] for e in result["history"]], [0, 3, 5])
        self.assertEqual(result["history"][-1]["state"], "Delivered")


if __name__ == "__main__":
    unittest.main()
