"""Scores on fresh data the demo never shows. Needs no key: uv run python -m app.cli eval"""

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from app.config import ROOT

SEEDS = [11, 12, 13, 14, 15]


def one(seed: int) -> dict:
    """Runs in its own process, with its own data folder."""
    import pandas as pd

    from app import simulate
    from app.agent import investigate
    from app.check import Checker, Refused
    from app.config import TRUTH, load
    from app.offline import Offline
    from app.tools import Case

    simulate.build(seed)
    payments, bank = load()
    truth = {(k, *p, *b) for k, p, b in json.loads(TRUTH.read_text(encoding="utf-8"))}

    # The usual first try: same reference, same amount, one to one.
    both = bank.assign(reference=bank["narration"].str.extract(r"(\d{12})", expand=False)).merge(
        payments[payments["status"] == "SUCCESS"], on=["reference", "paise"]
    )
    once = both.drop_duplicates("payment_id").drop_duplicates("entry_id")
    ok = (payments["status"] == "SUCCESS").sum()
    simple = int(ok - len(once)) + int(len(bank) - len(once))

    case = Case(payments, bank)
    finished = investigate(case, Offline(), say=lambda _: None)
    found = {
        (m["kind"], *[p["payment_id"] for p in m["payments"]], *[b["entry_id"] for b in m["bank"]])
        for m in case.found.values()
    }

    # Now break the right answer in ten ways. Every one must be refused.
    good, bad = (case.db.execute(f"select * from {t}").df() for t in ("good", "bad"))
    checker, cols = Checker(payments, bank), ["kind", "payment_ids", "bank_ids"]

    def first(kind: str) -> int:
        return bad.index[bad["kind"] == kind][0]

    def as_match(kind: str):
        row = bad.loc[[first(kind)], cols[1:]]
        return pd.concat([good, row]), bad.drop(row.index)

    def as_kind(old: str, new: str):
        other = bad.copy()
        other.loc[first(old), "kind"] = new
        return good, other

    swapped = good.copy()
    swapped.iloc[[0, 1], 1] = swapped.iloc[[1, 0], 1].to_numpy()
    lonely = pd.DataFrame(
        [
            ["missing_in_bank", good["payment_ids"][0], ""],
            ["missing_in_payments", "", good["bank_ids"][0]],
        ],
        columns=cols,
    )
    broken = {
        "leaves a match out": (good.iloc[1:], bad),
        "uses a record twice": (pd.concat([good, good.iloc[:1]]), bad),
        "invents a record": (good.replace(good["bank_ids"][0], "B99999"), bad),
        "swaps two customers": (swapped, bad),
        "hides a wrong amount": as_match("wrong_amount"),
        "hides a duplicate": as_match("duplicate"),
        "hides a late entry": as_match("late"),
        "hides a failed payment": as_match("failed_but_paid"),
        "gives the wrong kind": as_kind("duplicate", "wrong_amount"),
        "reports a good pair as missing": (good.iloc[1:], pd.concat([bad, lonely])),
    }
    missed = []
    for name, tables in broken.items():
        try:
            checker.check(*tables)
            missed.append(name)
        except Refused:
            pass
    return {
        "seed": seed,
        "real_mismatches": len(truth),
        "flagged_by_simple_join": simple,
        "finished": finished,
        "found_right": len(found & truth),
        "false_alarms": len(found - truth),
        "broken_answers": len(broken),
        "broken_answers_not_caught": missed,
    }


def start(seed: int) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(
            [sys.executable, "-m", "evals.run", str(seed)],
            capture_output=True,
            cwd=ROOT,
            env={**os.environ, "DATA_DIR": folder, "PYTHONIOENCODING": "utf-8"},
        )
    if done.returncode:
        raise SystemExit(done.stderr.decode(errors="replace"))
    return json.loads(done.stdout)


def main() -> None:
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(start, SEEDS))

    def total(key: str) -> int:
        return sum(r[key] for r in rows)

    real, missed = (
        total("real_mismatches"),
        [m for r in rows for m in r["broken_answers_not_caught"]],
    )
    print(f"{len(rows)} new days of fake data, {real} real mismatches:")
    print(f"  a simple join flags        {total('flagged_by_simple_join')} records to look at")
    print(f"  the demo code finds        {total('found_right')} of {real}")
    print(f"  false alarms               {total('false_alarms')}")
    print(
        f"  broken answers refused     {total('broken_answers') - len(missed)} of {total('broken_answers')}"
    )
    (ROOT / "evals" / "results.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )
    if total("found_right") != real or total("false_alarms") or missed:
        raise SystemExit(f"Something is wrong: {missed}")


if __name__ == "__main__":
    print(json.dumps(one(int(sys.argv[1]))))
