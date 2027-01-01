"""Keeps the last run, and every decision a person makes.

Decisions are only ever added, never changed. If someone changes their mind, both lines stay.
"""

import csv
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.check import Refused
from app.config import CONFIG, DATA, KINDS, rupees

RUN, LOG = DATA / "run.json", DATA / "decisions.jsonl"


def save(case, brain) -> dict:
    now = datetime.now()
    run = {
        "id": uuid4().hex,
        "made_at": now.isoformat(timespec="minutes"),
        "company": CONFIG["company"],
        "made_by": brain.name,
        "totals": case.totals,
        "code": case.code,
        "mismatches": case.found,
    }
    DATA.mkdir(parents=True, exist_ok=True)
    RUN.write_text(json.dumps(run, ensure_ascii=False, default=str), encoding="utf-8")
    return run


def load() -> dict:
    """The last run, with the newest decision on each mismatch."""
    if not RUN.exists():
        raise Refused("there is no run yet")
    run = json.loads(RUN.read_text(encoding="utf-8"))
    for line in LOG.read_text(encoding="utf-8").splitlines() if LOG.exists() else []:
        entry = json.loads(line)
        if entry["run"] == run["id"]:
            run["mismatches"][entry["id"]]["decision"] = entry
    run["kinds"] = {name: k["means"] for name, k in KINDS.items()}
    run["open"] = sum("decision" not in m for m in run["mismatches"].values())
    return run


def decide(run_id: str, id: str, decision: str, who: str, note: str = "") -> dict:
    run, who, note = load(), who.strip(), note.strip()
    if run_id != run["id"]:
        raise Refused("there is a newer run. Reload the page")
    if id not in run["mismatches"]:
        raise Refused(f"there is no mismatch {id}")
    if decision not in ("approved", "rejected"):
        raise Refused("the decision must be approved or rejected")
    if not who:
        raise Refused("write your name first")
    if decision == "rejected" and len(note) < 5:
        raise Refused("say why you reject it")
    entry = {
        "run": run_id, "id": id, "decision": decision, "who": who, "note": note,
        "at": datetime.now().isoformat(timespec="seconds"),
    }  # fmt: skip
    with LOG.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def safe(text: str) -> str:
    """Narrations come from outside. Excel must not run one that starts like a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def sign_off() -> Path:
    """The final file. It is not written until a person has looked at everything."""
    run = load()
    if run["open"]:
        raise Refused(f"{run['open']} mismatches still wait for a person")
    out = DATA / "signed_off.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as file:
        table = csv.writer(file)
        table.writerow(
            "id kind payment_ids bank_ids bank_minus_payments why suggestion decision who at note".split()
        )
        for key, m in run["mismatches"].items():
            d = m["decision"]
            pays = " ".join(p["payment_id"] for p in m["payments"])
            bank = " ".join(b["entry_id"] for b in m["bank"])
            row = [key, m["kind"], pays, bank, rupees(m["gap"]), m["why"], m["action"]]
            row += [d["decision"], d["who"], d["at"], d["note"]]
            table.writerow([row[0], *map(safe, row[1:4]), row[4], *map(safe, row[5:])])
    return out
