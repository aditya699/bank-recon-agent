"""Paths, settings, and loading the two files."""

import os
from pathlib import Path

import pandas as pd
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
DATA = Path(os.environ.get("DATA_DIR") or ROOT / "data")
TRUTH = DATA / "truth.json"  # the answer key. Only evals/ and tests/ may read it
CONFIG = yaml.safe_load((ROOT / "app" / "config.yaml").read_text(encoding="utf-8"))
KINDS = CONFIG["mismatches"]


def rupees(paise: int) -> str:
    """123456700 -> ₹12,34,567.00"""
    whole, rest = divmod(abs(int(paise)), 100)
    text = str(whole)
    head, tail = text[:-3], text[-3:]
    while head:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"{'-' if paise < 0 else ''}₹{tail}.{rest:02d}"


def tidy(name: str, raw: pd.DataFrame) -> pd.DataFrame:
    """Your column names become ours, and rupees become whole paise, so that nothing is rounded."""
    columns = CONFIG["files"][name]["columns"]
    if missing := [c for c in columns.values() if c not in raw.columns]:
        raise SystemExit(f"The {name} file has no column {missing}. Fix app/config.yaml.")
    table = raw[list(columns.values())].set_axis(list(columns), axis=1)
    for column in table:
        table[column] = table[column].str.strip()
    paise = pd.to_numeric(table.pop("amount").str.replace(",", "")) * 100
    if paise.isna().any():
        raise SystemExit(f"The {name} file has rows without an amount.")
    table["paise"] = paise.round().astype("int64")
    key = table.columns[0]
    if table[key].duplicated().any() or (table[key] == "").any():
        raise SystemExit(f"Every row in the {name} file needs its own {key}.")
    return table


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    tables = []
    for name in ("payments", "bank"):
        path = Path(CONFIG["files"][name]["path"])
        path = DATA / path.name if path.parts[0] == "data" else ROOT / path
        if not path.exists():
            raise SystemExit(f"{path} is not there. Run `demo` first, or see docs/guide.md.")
        tables.append(tidy(name, pd.read_csv(path, dtype=str, keep_default_na=False)))
    return tables[0], tables[1]
