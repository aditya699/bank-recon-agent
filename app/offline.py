"""The demo, without AI.

It sends the same kind of SQL and Python that the agent writes, through the same tools and the same
checks. We wrote this code by hand. With a key, Claude writes its own.
"""

import json

PAIRS = r"""
with entries as (
    select *, regexp_extract(
        regexp_replace(narration, '(\d)[ -](\d)', '\1\2', 'g'), '\d{6,}') as ref
    from bank
)
select p.payment_id, e.entry_id, p.paise as ours, e.paise as theirs, p.status,
       date_diff('day', p.paid_at::date, e.booked_on::date) as days
from entries e
join payments p on right(p.reference, 6) = right(e.ref, 6) and p.reference like '%' || e.ref
where e.ref <> ''
"""

GROUPS = """
import pandas as pd

rows = []
for payment, g in pairs.groupby("payment_id"):
    ours, status = g["ours"].iloc[0], g["status"].iloc[0]
    if status != "SUCCESS":
        kind = "failed_but_paid"
    elif len(g) > 1 and (g["theirs"] == ours).all():
        kind = "duplicate"
    elif g["theirs"].sum() != ours:
        kind = "wrong_amount"
    elif g["days"].max() > 1:
        kind = "late"
    else:
        kind = "match"
    rows.append([kind, payment, ",".join(g["entry_id"])])
result = pd.DataFrame(rows, columns=["kind", "payment_ids", "bank_ids"])
"""

LEFTOVERS = """
import pandas as pd

left = payments[(payments["status"] == "SUCCESS")
                & ~payments["payment_id"].isin(pairs["payment_id"])].copy()
extra = bank[~bank["entry_id"].isin(pairs["entry_id"])].copy()
left["day"] = pd.to_datetime(left["paid_at"]).dt.normalize()
extra["day"] = pd.to_datetime(extra["booked_on"])

rows, used = [], set()
for entry in extra.itertuples():
    lag = (entry.day - left["day"]).dt.days
    fits = list(left[(left["paise"] == entry.paise) & lag.between(0, 1)]["payment_id"])
    if any(c.isdigit() for c in entry.narration):
        fits = []  # it has a reference, and no payment has it
    kind = {0: "missing_in_payments", 1: "match"}.get(len(fits), "unclear")
    rows.append([kind, ",".join(fits), entry.entry_id])
    used.update(fits)
for payment in left["payment_id"]:
    if payment not in used:
        rows.append(["missing_in_bank", payment, ""])
result = pd.DataFrame(rows, columns=["kind", "payment_ids", "bank_ids"])
"""

EVERY = "select * from by_reference union all select * from leftovers"
GOOD = f"select payment_ids, bank_ids from ({EVERY}) where kind = 'match'"
BAD = f"select kind, payment_ids, bank_ids from ({EVERY}) where kind <> 'match'"


def explain(item: dict) -> dict:
    pays, bank, gap = item["payments"], item["bank"], item["bank_minus_payments"].lstrip("-")
    who = pays[0]["customer"] if pays else ""
    ours, theirs = (rows[0]["amount"] if rows else "" for rows in (pays, bank))
    why = {
        "missing_in_bank": f"{who} paid {ours} and our system says it worked. The bank has no entry "
        "with this reference.",
        "missing_in_payments": f"The bank received {theirs}, but no payment of ours has this "
        "reference or fits it.",
        "wrong_amount": f"{who} paid {ours}, but the bank booked {theirs}. The difference is {gap}.",
        "duplicate": f"{who} paid {ours} once, and the bank booked it {len(bank)} times. "
        f"The extra money is {gap}.",
        "late": f"The amount, {ours}, is right. {who} paid on {pays and pays[0]['paid_at'][:10]}, and "
        f"the bank booked it on {bank and bank[0]['booked_on'][:10]}.",
        "failed_but_paid": f"Our system says the payment of {who} failed, but the bank received "
        f"{theirs}. The customer probably paid and got nothing.",
        "unclear": f"The bank entry of {theirs} has no reference. {len(pays)} payments have the same "
        "amount, so nothing says which one arrived.",
    }[item["kind"]]
    return {"id": item["id"], "why": why, "action": item["you_may_suggest"][0]}


class Offline:
    name, cost = "the built-in demo code, no AI", 0.0

    def __init__(self):
        self.step = 0

    def reply(self, messages: list[dict]) -> list[dict]:
        self.step += 1
        if self.step <= 7:
            name, given = [
                ("look", {}),
                ("sql", {"query": PAIRS, "save_as": "pairs"}),
                ("python", {"code": GROUPS, "save_as": "by_reference"}),
                ("python", {"code": LEFTOVERS, "save_as": "leftovers"}),
                ("sql", {"query": GOOD, "save_as": "good"}),
                ("sql", {"query": BAD, "save_as": "bad"}),
                ("submit", {"matches": "good", "mismatches": "bad"}),
            ][self.step - 1]
        else:
            last = messages[-1]["content"][0]
            if last.get("is_error"):
                return []  # fixed code cannot repair itself. Claude can
            items = json.loads(last["content"])["explain_these"]
            name, given = "explain", {"notes": [explain(i) for i in items]}
        return [{"type": "tool_use", "id": f"step-{self.step}", "name": name, "input": given}]
