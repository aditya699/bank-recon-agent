# How it works

## The problem

A payments company keeps its own list of payments. The bank keeps another. Every day somebody checks that
both lists agree. This job is called **reconciliation**, and most banks have a whole team for it.

It sounds like one join. It is not, because the bank writes things its own way:

| Our system | The bank | Same payment? |
|---|---|---|
| `612345678901`, ₹499 | `UPI 6123 4567 8901 ANITA DAS`, ₹499 | Yes, with spaces |
| `612345678901`, ₹499 | `NEFT-XX678901-ANITA`, ₹499 | Yes, only the last digits |
| ₹10,000 | ₹6,000 and ₹4,000, same reference | Yes, in two parts |
| ₹1,234.56, once | `TRANSFER CREDIT`, ₹1,234.56 | Yes, if nothing else fits |
| two payments of ₹1,234.56 | one `TRANSFER CREDIT`, ₹1,234.56 | Nobody can know. Ask a person |

## The steps

1. **The agent looks** at both tables: columns and a few rows. It never reads all 3,000 rows. Code does that.
2. **It writes SQL and Python**, runs them, reads the result or the error, and writes more.
3. **It submits two tables**: what matches, and what does not.
4. **Our own code checks every row** ([`check.py`](../app/check.py)). If something is wrong, the agent is told
   what, and tries again.
5. **It explains each mismatch** in simple words and suggests what to do.
6. **A person approves or rejects each one.** Only then can you download the signed-off file.

## What is checked

- Every successful payment and every bank entry is used **exactly once**. Nothing can be quietly dropped.
- A match needs the same reference, the same total and a date that fits.
- Every mismatch must really be the kind the agent says it is.
- Two payments that fit the same entry are `unclear`. Guessing is refused.
- Bank total minus our total must equal the sum of all mismatches, to the paisa.
- Any rupee amount in an explanation must be in the records.

## Running code that an AI wrote

- **SQL**: one `SELECT`, on a copy in memory. Files, internet and settings are switched off in DuckDB.
- **Python**: read first, and refused if it imports or touches anything outside a short list. Then it runs in a
  new process, in an empty folder, without your API key, for at most 30 seconds.

The Python check is a fence, not a wall. Somebody clever may find a hole. With real bank data, also run it in
a container with no network.

## Your own files

Put two CSV files in `data/`, and tell [`config.yaml`](../app/config.yaml) what your columns are called:

```yaml
files:
  payments:
    path: data/payments.csv
    columns: {payment_id: txn_id, paid_at: created, customer: name, amount: amt,
              reference: utr, status: state}
```

Dates must look like `2026-12-31`. A payment that worked must have the status `SUCCESS`. Refunds and charges
are not handled: remove those rows first. References must have at least 6 digits.

Then run `uv run python -m app.cli run`. Examples from your tables are sent to the Claude API. Do not use real
customer data unless your company allows it.

## Now make it yours

- Add a new kind of mismatch: a bank fee on every payment. You will change `config.yaml`, `check.py` and
  `simulate.py`.
- Ask for two people when the amount is above ₹1 lakh. Banks call this maker and checker.
- Run it every morning, and email the number of open mismatches.
- Put a real login on the page. Today it trusts the name you type.
