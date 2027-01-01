"""The five tools. The agent writes SQL and Python here, and can do nothing else.

It cannot change your files, use the internet or approve anything.
"""

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import duckdb
import pandas as pd

from app.check import Checker, Refused
from app.config import CONFIG, KINDS, rupees

SECONDS = CONFIG["agent"]["code_seconds"]
SHOW = 15  # rows of a result that the agent sees. The full table is kept


def tool(name: str, description: str, properties: dict | None = None) -> dict:
    schema = {
        "type": "object",
        "properties": properties or {},
        "required": list(properties or {}),
        "additionalProperties": False,
    }
    return {"name": name, "description": description, "input_schema": schema, "strict": True}


TEXT = {"type": "string"}
SAVE = {"type": "string", "description": "A name for the result, so that later code can use it."}
TOOLS = [
    tool("look", "The columns of both tables, how many rows, and a few examples of each."),
    tool(
        "sql",
        "Run one SELECT in DuckDB. It sees `payments`, `bank` and every result you saved.",
        {"query": TEXT, "save_as": SAVE},
    ),
    tool(
        "python",
        "Run pandas code. Every table is already a DataFrame with its own name. Put your answer in a "
        "DataFrame called `result`. You may import pandas, numpy, re, datetime, itertools, "
        "collections and math. No files, no internet.",
        {"code": TEXT, "save_as": SAVE},
    ),
    tool(
        "submit",
        "Hand in two saved tables. `matches` has payment_ids and bank_ids. `mismatches` has kind, "
        "payment_ids and bank_ids. Join ids with commas: 'B00001,B00002'. Code checks every row, and "
        "tells you what is wrong. When it passes you get the list of mismatches to explain.",
        {"matches": TEXT, "mismatches": TEXT},
    ),
    tool(
        "explain",
        "Explain the mismatches to the person who will decide. Send as many as you like at once. "
        "You are done when none are left.",
        {
            "notes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "For example M01"},
                        "why": {"type": "string", "description": "One or two simple sentences."},
                        "action": {
                            "type": "string",
                            "enum": sorted({a for k in KINDS.values() for a in k["actions"]}),
                        },
                    },
                    "required": ["id", "why", "action"],
                    "additionalProperties": False,
                },
            }
        },
    ),
]

IMPORTS = {"pandas", "numpy", "re", "datetime", "itertools", "collections", "math"}
NO_NAMES = set(
    "open eval exec compile getattr setattr delattr globals locals vars input breakpoint help "
    "memoryview".split()
)
NO_PARTS = set(
    "eval query io os sys compat util lib core testing ctypeslib load save savez savez_compressed "
    "loadtxt savetxt genfromtxt fromfile tofile memmap fromregex DataSource ExcelFile ExcelWriter "
    "HDFStore builtins".split()
)
TO_OK = set(
    "to_datetime to_numeric to_timedelta to_dict to_list to_numpy to_frame to_period to_string "
    "to_flat_index to_records to_pydatetime to_timestamp to_series".split()
)


def python_is_allowed(code: str) -> None:
    """A first fence, by reading the code. It is not a full sandbox: see docs/guide.md."""
    try:
        tree = ast.parse(code)
    except SyntaxError as error:
        raise Refused(f"this is not valid Python: {error}") from None
    for node in ast.walk(tree):
        names, parts = [], []
        if isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules, parts = [node.module or ""], [a.name for a in node.names]
        else:
            modules = []
        if isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            parts = [node.attr]
        if bad := [m for m in modules if m not in IMPORTS]:
            raise Refused(f"you cannot import {bad[0]}")
        if bad := [n for n in names if n in NO_NAMES or n.startswith("__")]:
            raise Refused(f"you cannot use {bad[0]}")
        for part in parts:
            files = part.startswith("read_") or (part.startswith("to_") and part not in TO_OK)
            if files or part in NO_PARTS or part.startswith("_") or part == "*":
                raise Refused(f"you cannot use .{part}")


class Case:
    """Two files to compare, and everything the agent did with them."""

    def __init__(self, payments: pd.DataFrame, bank: pd.DataFrame):
        self.checker = Checker(payments, bank)
        self.db = duckdb.connect(":memory:")
        self.names: list[str] = []
        self._keep("payments", payments)
        self._keep("bank", bank)
        self.db.execute("set enable_external_access = false")  # no files, no internet
        self.db.execute("set lock_configuration = true")
        self.code: list[dict] = []
        self.totals: dict = {}
        self.found: dict[str, dict] = {}

    def _keep(self, name: str, table: pd.DataFrame) -> None:
        self.db.register("incoming", table)
        self.db.execute(f'create or replace table "{name}" as select * from incoming')
        self.db.unregister("incoming")
        if name not in self.names:
            self.names.append(name)

    def _name(self, name: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) or name in ("incoming", "result"):
            raise Refused("save_as must be a simple name, like paired_by_reference")
        if name in ("payments", "bank"):
            raise Refused("you cannot replace the original tables")
        return name

    def _show(self, table: pd.DataFrame) -> dict:
        rows = json.loads(table.head(SHOW).to_json(orient="records", date_format="iso"))
        return {"rows": len(table), "columns": list(table.columns), "first": rows}

    def look(self) -> dict:
        found = {}
        for name in ("payments", "bank"):
            table = self.db.execute(f"select * from {name}").df()
            found[name] = {
                "rows": len(table),
                "columns": {c: str(t) for c, t in table.dtypes.items()},
                "examples": json.loads(table.sample(12, random_state=3).to_json(orient="records")),
            }
        found["status"] = self.db.execute(
            "select status, count(*) from payments group by 1"
        ).fetchall()
        return found

    def sql(self, query: str, save_as: str) -> dict:
        name = self._name(save_as)
        timer = threading.Timer(SECONDS, self.db.interrupt)
        timer.start()
        try:
            statements = duckdb.extract_statements(query)
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise Refused("send exactly one SELECT")
            table = self.db.execute(statements[0]).df()
        except duckdb.Error as error:
            raise Refused(f"the SQL failed: {str(error)[:600]}") from None
        finally:
            timer.cancel()
        self._keep(name, table)
        self.code.append({"language": "sql", "name": name, "code": query, "rows": len(table)})
        return self._show(table)

    def python(self, code: str, save_as: str) -> dict:
        name = self._name(save_as)
        python_is_allowed(code)
        tables = {}
        for each in self.names:
            text = self.db.execute(f'select * from "{each}"').df()
            tables[each] = json.loads(text.to_json(orient="split", index=False, date_format="iso"))
        # A new process, in an empty folder, without your API key.
        safe = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH")}
        with tempfile.TemporaryDirectory() as folder:
            try:
                done = subprocess.run(
                    [sys.executable, "-I", str(Path(__file__).with_name("worker.py"))],
                    input=json.dumps({"code": code, "tables": tables}, default=str).encode(),
                    capture_output=True, timeout=SECONDS, cwd=folder, env=safe,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                raise Refused(f"the code ran for more than {SECONDS} seconds") from None
        if done.returncode:
            raise Refused(f"the code crashed: {done.stderr.decode(errors='replace')[-400:]}")
        answer = json.loads(done.stdout)
        if "error" in answer:
            raise Refused(f"the Python failed: {answer['error']}")
        table = pd.DataFrame(**answer["table"])
        if not len(table.columns):
            raise Refused("`result` has no columns")
        self._keep(name, table)
        self.code.append({"language": "python", "name": name, "code": code, "rows": len(table)})
        return {**self._show(table), "printed": answer["printed"]}

    def submit(self, matches: str, mismatches: str) -> dict:
        for name in (matches, mismatches):
            if name not in self.names:
                raise Refused(f"there is no saved table called {name}")
        same, other = (self.db.execute(f'select * from "{n}"').df() for n in (matches, mismatches))
        self.totals = self.checker.check(same, other)
        self.found = {}
        rows = [(r.kind, *map(self._ids, (r.payment_ids, r.bank_ids))) for r in other.itertuples()]
        rows.sort(key=lambda r: (list(KINDS).index(r[0]), r[1:]))
        for n, (kind, pays, entries) in enumerate(rows, 1):
            self.found[f"M{n:02d}"] = self._describe(kind, pays, entries)
        show = [
            {"id": key, "kind": f["kind"], "payments": f["payments"], "bank": f["bank"],
             "bank_minus_payments": rupees(f["gap"]), "you_may_suggest": KINDS[f["kind"]]["actions"]}
            for key, f in self.found.items()
        ]  # fmt: skip
        return {"passed": True, "matched": self.totals["matched"], "explain_these": show}

    @staticmethod
    def _ids(cell) -> list[str]:
        from app.check import ids

        return sorted(ids(cell))

    def _describe(self, kind: str, pays: list[str], entries: list[str]) -> dict:
        ours = [self.checker.payments[p] for p in pays]
        theirs = [self.checker.bank[b] for b in entries]
        keep = ("payment_id", "paid_at", "customer", "reference", "status")
        return {
            "kind": kind,
            "payments": [{**{k: r[k] for k in keep}, "amount": rupees(r["paise"])} for r in ours],
            "bank": [
                {**{k: r[k] for k in ("entry_id", "booked_on", "narration")},
                 "amount": rupees(r["paise"])} for r in theirs
            ],
            "gap": self.checker.gap(pays, entries),
            "amounts": [r["paise"] for r in ours + theirs],
        }  # fmt: skip

    def explain(self, notes: list[dict]) -> dict:
        if not self.found:
            raise Refused("submit first")
        problems = []
        for note in notes:
            try:
                self._explain(**note)
            except Refused as error:
                problems.append(f"{note.get('id')}: {error}")
        left = [key for key, f in self.found.items() if "why" not in f]
        if problems:
            raise Refused("; ".join(problems) + f". Still to explain: {left}")
        return {"still_to_explain": left}

    def _explain(self, id: str, why: str, action: str) -> None:
        if id not in self.found:
            raise Refused("there is no such mismatch")
        item = self.found[id]
        if action not in KINDS[item["kind"]]["actions"]:
            raise Refused(f"you may only suggest {KINDS[item['kind']]['actions']}")
        if not 15 <= len(why) <= 400:
            raise Refused("write 15 to 400 characters")
        # Any amount of money in the text must be in the records.
        real = {abs(a) for a in [*item["amounts"], item["gap"], sum(item["amounts"])]}
        for text in re.findall(r"(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d+)?)", why):
            if round(float(text.replace(",", "")) * 100) not in real:
                raise Refused(f"₹{text} is not in these records")
        if re.search(
            r"\b(has|have|was|were|been|already|is) (approved|refunded|fixed|solved)", why, re.I
        ):
            raise Refused("only a person can approve or fix something")
        item.update(why=why.strip(), action=action)

    @property
    def done(self) -> bool:
        return bool(self.totals) and all("why" in f for f in self.found.values())
