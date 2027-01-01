"""python -m app.cli demo | run | open | eval"""

import argparse
import sys

from app import simulate, store
from app.agent import Claude, investigate
from app.check import Refused
from app.config import CONFIG, KINDS, load, rupees
from app.offline import Offline
from app.tools import Case


def reconcile(brain) -> None:
    payments, bank = load()
    print(f"{len(payments):,} payments and {len(bank):,} bank entries. Comparing them...")
    case = Case(payments, bank)
    finished = investigate(case, brain)
    if brain.cost:
        print(f"Cost: ${brain.cost:.4f}")
    if not finished:
        raise SystemExit(
            "The agent did not reach an answer that passed the checks. Nothing is saved."
        )
    store.save(case, brain)
    totals = case.totals
    print(f"\n{totals['matched']:,} matched. {len(case.found)} do not:")
    for kind, about in KINDS.items():
        if count := sum(f["kind"] == kind for f in case.found.values()):
            print(f"  {count:>3}  {about['means']}")
    print(f"\n  The bank has          {rupees(totals['bank']):>18}")
    print(f"  Our system has        {rupees(totals['payments']):>18}")
    print(f"  Mismatches explain    {rupees(totals['explained']):>18}  (the whole difference)")
    print("\nNow a person decides: uv run python -m app.cli open")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="make two fake files and compare them. No key needed")
    commands.add_parser("run", help=f"let {CONFIG['agent']['model']} write the code. Needs a key")
    page = commands.add_parser("open", help="the page where a person approves or rejects")
    page.add_argument("--port", type=int, default=8050)
    commands.add_parser("eval", help="score everything against the answer key")
    args = parser.parse_args()

    if args.command == "demo":
        simulate.build()
        reconcile(Offline())
    elif args.command == "run":
        reconcile(Claude())
    elif args.command == "open":
        import uvicorn

        try:
            store.load()
        except Refused:
            parser.error("nothing to show yet: run `demo` first")
        print(f"Open http://127.0.0.1:{args.port} in your browser. Ctrl+C stops it.")
        uvicorn.run("app.server:app", host="127.0.0.1", port=args.port, log_level="warning")
    elif args.command == "eval":
        from evals.run import main as evaluate

        evaluate()


if __name__ == "__main__":
    main()
