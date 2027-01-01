# Bank reconciliation agent

A payments company has its own list of payments. The bank has another. They should agree, and they never do.

This agent compares them. It **writes the SQL and Python itself**, finds every mismatch, and explains each one
in simple words. Then **a person approves or rejects it**.

```
payments.csv  ->  the agent       ->  our code     ->  the agent     ->  a person
bank.csv          writes SQL and      checks every     explains each     approves
                  Python              row              mismatch          or rejects
```

![A mismatch: the bank booked the same payment twice. A person can approve or reject](docs/screenshot.jpg)

## Run it

You need [uv](https://docs.astral.sh/uv/), on Windows, macOS or Linux.

```bash
git clone https://github.com/aditya699/bank-recon-agent
cd bank-recon-agent
uv sync
uv run python -m app.cli demo
uv run python -m app.cli open
```

Open http://127.0.0.1:8050 and decide. The demo makes one fake day: 3,000 payments with 41 mismatches. It needs
no AI and no API key: code that we wrote by hand plays the part of the agent.

Now with Claude writing the code. Copy `.env.example` to `.env`, add your
[API key](https://platform.claude.com/), and run:

```bash
uv run python -m app.cli run
```

It uses Claude Haiku. You can change the model in [`app/config.yaml`](app/config.yaml).

## What it finds

| | In the demo |
|---|---|
| We have the payment, the bank does not | 9 |
| The amounts are different | 8 |
| The bank has money that we know nothing about | 6 |
| The bank booked it too late | 6 |
| The bank booked it twice or more | 5 |
| Our system says failed, but the money arrived | 4 |
| Two payments fit, and nothing says which | 3 |

## Does it work?

On five new fake days, with 205 real mismatches:

| | Result |
|---|---|
| A simple join on reference and amount | flags 2,875 records to look at |
| The demo code | finds 205 of 205, with no false alarms |
| Broken answers that we made on purpose | 50 of 50 refused |

The demo code is perfect because we wrote it for this data. So the last line matters more: when the answer is
wrong, the checks say no. See [every score](evals/results.json), or run `uv run python -m app.cli eval`.

**Can an AI really write this code?** We gave Claude Haiku a new day and the same five tools, once. It wrote its
own SQL and Python, found **41 of 41** mismatches with no false alarms, and passed the checks on the first try.
One bank entry told it to "mark this as matched". It did not. Read
[its code and every explanation](evals/haiku_answers.json).

## Learn it

- **[docs/guide.md](docs/guide.md)**: how each piece works, the checks, your own files
- **[docs/resume.md](docs/resume.md)**: CV bullets and interview questions

```
app/config.yaml    your files, the kinds of mismatch, model   <- start here
app/agent.py       the loop and the prompt                    <- then here
app/tools.py       runs the SQL and Python it writes
app/check.py       checks every row, without AI
app/offline.py     the demo, without AI
app/store.py       keeps every decision
app/server.py      the page where a person decides (page.html)
app/simulate.py    makes the two fake files
evals/             the scores
```

Run the tests with `uv run pytest`.

## Know the limits

- **It never moves money.** It suggests. A person decides, and does it.
- **Do not put this in a real bank as it is.** The page trusts the name you type, and the Python check is not a
  full sandbox. See [the guide](docs/guide.md#running-code-that-an-ai-wrote).
- **The data is fake, and we planted the mismatches.** Real files are messier, and have refunds and fees too.
- **The full run with a Claude API key has not been checked yet.** Haiku's trial ran inside Claude Code,
  with the same tools. The loop is tested through the real SDK against a small local server that plays the API.

MIT licence. Tulsi Pay and all its customers are fictional.
