"""The checks. Plain code, no AI.

The agent writes its own SQL and Python, so nobody should trust the result just because it ran. Before
a person sees anything, every match and every mismatch is tested here against the two files.
"""

import re
from collections import Counter
from datetime import date

import pandas as pd

from app.config import CONFIG, KINDS


class Refused(Exception):
    """A rule was broken. The agent sees why, and may try again."""


def reference_in(narration: str) -> str:
    """The longest number in the text, if it is long enough to be a reference."""
    joined = re.sub(r"(?<=\d)[ -](?=\d)", "", narration)
    return max((n for n in re.findall(r"\d+", joined) if len(n) >= 6), key=len, default="")


def ids(cell) -> list[str]:
    if cell is None or (isinstance(cell, float) and cell != cell):
        return []
    parts = cell if isinstance(cell, (list, tuple)) else str(cell).split(",")
    return [p.strip() for p in map(str, parts) if p.strip()]


class Checker:
    def __init__(self, payments: pd.DataFrame, bank: pd.DataFrame):
        self.payments = {r["payment_id"]: r for r in payments.to_dict("records")}
        self.bank = {r["entry_id"]: r for r in bank.to_dict("records")}
        for row in self.payments.values():
            row["ok"] = row["status"].upper() == "SUCCESS"
        by_ending = {}
        for key, row in self.payments.items():
            by_ending.setdefault(row["reference"][-6:], []).append(key)
        self.named = {}  # bank entry -> the payments its reference points to
        for key, row in self.bank.items():
            row["ref"] = reference_in(row["narration"])
            near = by_ending.get(row["ref"][-6:], []) if row["ref"] else []
            self.named[key] = {
                p for p in near if self.payments[p]["reference"].endswith(row["ref"])
            }

    def days(self, payment: str, entry: str) -> int:
        booked = date.fromisoformat(self.bank[entry]["booked_on"][:10])
        return (booked - date.fromisoformat(self.payments[payment]["paid_at"][:10])).days

    def fits(self, payment: str, entry: str) -> bool:
        """Could this entry, which has no reference, be this payment?"""
        same = self.payments[payment]["paise"] == self.bank[entry]["paise"]
        return same and 0 <= self.days(payment, entry) <= CONFIG["days_allowed"]

    def gap(self, pays: list[str], entries: list[str]) -> int:
        """Bank minus payments. Failed payments should bring no money."""
        ours = sum(self.payments[p]["paise"] for p in pays if self.payments[p]["ok"])
        return sum(self.bank[b]["paise"] for b in entries) - ours

    def kind(self, pays: list[str], entries: list[str], free: set[str]) -> str:
        """What this group of records really is. `free` are the payments that are in no match."""
        if not entries and len(pays) == 1 and self.payments[pays[0]]["ok"]:
            named = any(pays[0] in found for found in self.named.values())
            return (
                "nothing: the bank has an entry with this reference" if named else "missing_in_bank"
            )
        if not pays and len(entries) == 1:
            if self.named[entries[0]]:
                return "nothing: a payment has this reference"
            maybe = not self.bank[entries[0]]["ref"] and any(self.fits(p, entries[0]) for p in free)
            return "nothing: a payment fits this entry" if maybe else "missing_in_payments"
        if not pays or not entries:
            return "nothing: put one missing record in each row"
        blank = [b for b in entries if not self.bank[b]["ref"]]
        if len(pays) > 1:
            both = len(entries) == 1 and blank and all(self.fits(p, entries[0]) for p in pays)
            return "unclear" if both else "nothing: these payments do not belong together"
        pay = self.payments[pays[0]]
        if blank:
            if len(entries) > 1 or not self.fits(pays[0], blank[0]):
                return "nothing: an entry without a reference does not fit"
            if sum(self.fits(p, blank[0]) for p in free | {pays[0]}) > 1:
                return "nothing: another payment fits this entry too, so it is unclear"
        elif any(pays[0] not in self.named[b] for b in entries):
            return "nothing: the references are different"
        if not pay["ok"]:
            return "failed_but_paid"
        if len(entries) > 1 and all(self.bank[b]["paise"] == pay["paise"] for b in entries):
            return "duplicate"
        if self.gap(pays, entries):
            return "wrong_amount"
        lags = [self.days(pays[0], b) for b in entries]
        return "match" if min(lags) >= 0 and max(lags) <= CONFIG["days_allowed"] else "late"

    def check(self, matches: pd.DataFrame, mismatches: pd.DataFrame) -> dict:
        problems = []
        for name, table in (("matches", matches), ("mismatches", mismatches)):
            need = {"payment_ids", "bank_ids"} | ({"kind"} if name == "mismatches" else set())
            if lost := need - set(table.columns):
                raise Refused(f"the {name} table has no column {sorted(lost)}")
        same = [("match", ids(r.payment_ids), ids(r.bank_ids)) for r in matches.itertuples()]
        other = [(r.kind, ids(r.payment_ids), ids(r.bank_ids)) for r in mismatches.itertuples()]

        used = Counter(i for _, one, two in same + other for i in one + two)
        known = self.payments.keys() | self.bank.keys()
        must = self.bank.keys() | {p for p, row in self.payments.items() if row["ok"]}
        for what, found in (
            ("do not exist", used.keys() - known),
            ("are used more than once", {i for i, n in used.items() if n > 1}),
            ("are in neither table", must - used.keys()),
        ):
            if found:
                problems.append(f"{len(found)} records {what}: {sorted(found)[:5]}")
        if problems:  # the rest makes no sense until each record is used once
            raise Refused("; ".join(problems))
        if wrong := [k for k, _, _ in other if k not in KINDS]:
            raise Refused(f"{wrong[:3]} is not a kind. Use one of {list(KINDS)}")

        free = {p for p, row in self.payments.items() if row["ok"]}
        free -= {p for _, one, _ in same for p in one}
        for kind, one, two in same + other:
            if (real := self.kind(one, two, free)) != kind:
                problems.append(f"{one} with {two} is not {kind}, it looks like {real}")
        if problems:
            more = f" and {len(problems) - 6} more like this" if len(problems) > 6 else ""
            raise Refused("; ".join(problems[:6]) + more)

        ours = sum(r["paise"] for r in self.payments.values() if r["ok"])
        theirs = sum(r["paise"] for r in self.bank.values())
        explained = sum(self.gap(one, two) for _, one, two in other)
        if theirs - ours != explained:
            raise Refused("the mismatches do not add up to the difference between the two files")
        return {
            "payments": ours, "bank": theirs, "explained": explained, "matched": len(same),
        }  # fmt: skip
