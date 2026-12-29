"""Read-only invoice matching for normalized, synthetic token transfer snapshots."""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path


def units(amount: str) -> int:
    """Parse a positive decimal string in six-decimal token units, without rounding."""
    if not isinstance(amount, str) or not re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,6})?", amount):
        raise ValueError("Use a decimal string with at most six fractional digits")
    whole, _, fraction = amount.partition(".")
    value = int(whole) * 1_000_000 + int(fraction.ljust(6, "0"))
    if not value:
        raise ValueError("Expected a positive amount")
    return value


def display(value: int) -> str:
    whole, fraction = divmod(abs(value), 1_000_000)
    return ("-" if value < 0 else "") + f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")


def label(row, column):
    value = row.get(column)
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"Missing or malformed {column}")
    return value


def reconcile(invoices: list[dict], transfers: list[dict]) -> dict:
    """Compare one snapshot against expected payments. Never write to a ledger.

    The upstream indexer supplies canonical chain, token and recipient IDs, an
    invoice reference and a current finality flag. Hold conflicting copies even
    if only one copy looks valid. A later snapshot can resolve a pending event.
    """
    orders = {}
    matches = defaultdict(list)
    groups = defaultdict(list)
    holds = []
    for row in invoices:
        ref = label(row, "invoice")
        if ref in orders:
            raise ValueError(f"Duplicate invoice {ref}")
        route = tuple(label(row, k) for k in ("chain", "token", "recipient"))
        orders[ref] = (route, units(row["amount"]))
    for row in transfers:
        index = row.get("log")
        if type(index) is not int or index < 0 or type(row.get("final")) is not bool:
            raise ValueError("A transfer needs a nonnegative log index and boolean finality")
        key = (label(row, "chain"), label(row, "tx"), index)
        payload = (label(row, "invoice"), label(row, "token"),
                   label(row, "recipient"), units(row["amount"]), row["final"])
        groups[key].append(payload)

    duplicates = 0
    for (chain, tx, index), copies in sorted(groups.items()):
        event = f"{chain}/{tx}/{index}"
        unique = set(copies)
        duplicates += len(copies) - len(unique)
        if len(unique) > 1:
            holds.append({"event": event, "reason": "Conflicting copies"})
            continue
        ref, token, recipient, amount, final = copies[0]
        if ref not in orders:
            reason = "Unknown invoice"
        elif orders[ref][0] != (chain, token, recipient):
            reason = "Wrong destination or asset"
        elif not final:
            reason = "Awaiting finality"
        else:
            matches[ref].append((event, amount))
            continue
        holds.append({"event": event, "reason": reason, "invoice": ref})

    rows = []
    for ref, (_, due) in sorted(orders.items()):
        received = sum(amount for _, amount in matches[ref])
        gap = received - due
        state = ("Absent" if not received else "Short" if gap < 0
                 else "Excess" if gap > 0 else "Matched")
        rows.append({"invoice": ref, "due": display(due), "received": display(received),
                     "difference": display(gap), "status": state,
                     "events": [event for event, _ in matches[ref]]})
    return {"input_rows": len(transfers), "duplicates": duplicates, "holds": holds,
            "matched": sum(row["status"] == "Matched" for row in rows), "invoices": rows}


def scenarios():
    """The second snapshot models an upstream confirmation and a new partial payment."""
    data = json.loads(Path(__file__).with_name("wallets.json").read_text(encoding="utf-8"))
    initial = reconcile(**data)
    revised = [dict(row, final=True) if row["tx"] == "T04" else row
               for row in data["transfers"]]
    partial = next(row for row in data["transfers"] if row["tx"] == "T03")
    revised.append(dict(partial, tx="T10", amount="15"))
    return [initial, reconcile(data["invoices"], revised)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, nargs="?", default=Path(__file__).with_name("wallets.json"))
    args = parser.parse_args()
    try:
        data = json.loads(args.snapshot.read_text(encoding="utf-8"))
        print(json.dumps(reconcile(**data), indent=2))
    except (TypeError, AttributeError, ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
