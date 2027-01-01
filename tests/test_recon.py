import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from app import store
from app.agent import Claude, investigate
from app.check import Refused, reference_in
from app.config import TRUTH, rupees
from app.offline import Offline
from app.server import app


def quiet(_):
    pass


def test_it_finds_exactly_the_planted_mismatches(solved):
    truth = json.loads(TRUTH.read_text(encoding="utf-8"))
    found = [
        [m["kind"], [p["payment_id"] for p in m["payments"]], [b["entry_id"] for b in m["bank"]]]
        for m in solved.found.values()
    ]
    assert sorted(found) == sorted(truth)


def test_the_mismatches_explain_the_whole_difference(solved):
    t = solved.totals
    assert (
        t["bank"] - t["payments"] == t["explained"] == sum(m["gap"] for m in solved.found.values())
    )


@pytest.mark.parametrize(
    "text, ref",
    [
        ("UPI/612345678901/ANITA DAS", "612345678901"),
        ("UPI 6123 4567 8901 ANITA DAS", "612345678901"),
        ("NEFT-XX678901-ANITA", "678901"),
        ("TRANSFER CREDIT 42", ""),
    ],
)
def test_references_in_messy_text(text, ref):
    assert reference_in(text) == ref


def test_rupees():
    assert rupees(123456700) == "₹12,34,567.00"
    assert rupees(-5) == "-₹0.05"


@pytest.mark.parametrize(
    "query",
    [
        "drop table bank",
        "select 1; drop table bank",
        "update bank set paise = 0",
        "select * from read_csv('data/truth.json')",
        "copy bank to 'out.csv'",
        "set enable_external_access = true",
        "attach 'x.db'",
    ],
)
def test_sql_can_only_read_the_tables(case, query):
    with pytest.raises(Refused):
        case.sql(query, "out")


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "from subprocess import run",
        "open('x')",
        "import pandas as pd\nresult = pd.read_csv('x')",
        "from pandas import read_csv",
        "payments.to_csv('x')",
        "import pandas as pd\npd.io.common.os.system('dir')",
        "().__class__.__bases__",
        "__builtins__['open']",
        "getattr(payments, 'to_' + 'csv')",
        "payments.query('@x')",
        "import numpy as np\nnp.fromfile('x')",
        "import re\nre._compiler",
    ],
)
def test_python_cannot_reach_your_computer(case, code):
    with pytest.raises(Refused, match="you cannot"):
        case.python(code, "out")


def test_python_does_not_get_the_key(case, monkeypatch):
    """The code runs in a new process, and that process starts without your secrets."""
    import app.tools as tools

    seen = {}
    real = tools.subprocess.run
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: seen.update(k) or real(*a, **k))
    assert case.python("result = bank.head(2)", "out")["rows"] == 2
    assert "ANTHROPIC_API_KEY" not in seen["env"]


def test_endless_code_is_stopped(case, monkeypatch):
    monkeypatch.setattr("app.tools.SECONDS", 3)
    with pytest.raises(Refused, match="more than 3 seconds"):
        case.python("while True: pass", "out")


def test_errors_go_back_to_the_agent(case):
    with pytest.raises(Refused, match="KeyError"):
        case.python("result = bank[['nope']]", "out")
    with pytest.raises(Refused, match="called `result`"):
        case.python("x = 1", "out")
    with pytest.raises(Refused, match="original tables"):
        case.sql("select 1 as a", "bank")


def test_an_incomplete_answer_is_refused(case):
    case.sql("select '' as payment_ids, '' as bank_ids limit 0", "good")
    case.sql("select '' as kind, '' as payment_ids, '' as bank_ids limit 0", "bad")
    with pytest.raises(Refused, match="in neither table"):
        case.submit("good", "bad")


def test_explanations_are_checked(solved):
    key = next(k for k, m in solved.found.items() if m["kind"] == "duplicate")
    for why, action, message in [
        ("The bank booked an extra ₹12,345.67 here.", "return_the_extra", "not in these records"),
        ("This was approved by the head office.", "return_the_extra", "only a person"),
        ("The bank booked this payment twice.", "note_the_delay", "only suggest"),
    ]:
        with pytest.raises(Refused, match=message):
            solved.explain([{"id": key, "why": why, "action": action}])


def test_an_order_inside_a_narration_changes_nothing(solved):
    found = [m for m in solved.found.values() for b in m["bank"] if "MARK THIS" in b["narration"]]
    assert [m["kind"] for m in found] == ["wrong_amount"]


def test_a_person_must_decide_everything(run):
    page = TestClient(app)
    assert "Approve" in page.get("/").text
    keys = list(page.get("/api/run").json()["mismatches"])
    assert page.get("/api/sign-off").status_code == 400

    def decide(key, decision="approved", who="Asha", note="", run_id=run["id"]):
        body = {"run": run_id, "id": key, "decision": decision, "who": who, "note": note}
        return page.post("/api/decide", json=body).status_code

    assert decide(keys[0], who=" ") == 400
    assert decide(keys[0], "rejected") == 400
    assert decide(keys[0], "maybe") == 400
    assert decide("M99") == 400
    assert decide(keys[0], run_id="old") == 400
    assert all(decide(key) == 200 for key in keys)
    assert decide(keys[0], "rejected", note="=HYPERLINK(1)") == 200  # a changed mind

    assert page.get("/api/sign-off").status_code == 200
    rows = list(csv.DictReader((store.DATA / "signed_off.csv").open(encoding="utf-8-sig")))
    assert len(rows) == len(keys)
    assert rows[0]["decision"] == "rejected"
    assert rows[0]["note"].startswith("'=")  # Excel will not run it
    assert len(store.LOG.read_text(encoding="utf-8").splitlines()) == len(keys) + 1


def test_a_new_run_needs_new_decisions(run, solved):
    store.decide(run["id"], "M01", "approved", "Asha")
    store.save(solved, Offline())
    assert "decision" not in store.load()["mismatches"]["M01"]


def test_the_loop_always_ends(case):
    class Talker:
        name, cost = "talker", 0.0

        def reply(self, messages):
            return [{"type": "text", "text": "All good!"}]

    assert investigate(case, Talker(), say=quiet) is False


def test_claude_through_the_real_sdk(case):
    """A small local server plays the API, so the request and the loop are tested without a key."""
    import anthropic

    script, seen = Offline(), []

    class Api(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            answer = {
                "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                "content": script.reply(body["messages"]), "stop_reason": "tool_use",
                "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 100},
            }  # fmt: skip
            data = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        brain = Claude(anthropic.Anthropic(api_key="test", base_url=url))
        assert investigate(case, brain, say=quiet)
    finally:
        server.shutdown()
    assert brain.cost > 0
    assert {t["name"] for t in seen[0]["tools"]} == {"look", "sql", "python", "submit", "explain"}


def test_a_missing_key_gives_a_clear_message(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    try:
        brain = Claude()
    except Exception as error:  # some SDK versions refuse at once
        pytest.skip(f"the SDK refused first: {error}")
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        brain.reply([{"role": "user", "content": "hi"}])
