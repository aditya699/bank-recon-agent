"""Runs one piece of Python that the agent wrote, in its own process. See `python` in tools.py."""

import contextlib
import io
import json
import sys

import pandas as pd

given = json.loads(sys.stdin.buffer.read())
space = {name: pd.DataFrame(**table) for name, table in given["tables"].items()}
printed, answer = io.StringIO(), {}
try:
    with contextlib.redirect_stdout(printed):
        exec(compile(given["code"], "code", "exec"), space)
    result = space.get("result")
    if not isinstance(result, pd.DataFrame):
        raise ValueError("put your final table in a DataFrame called `result`")
    answer["table"] = json.loads(result.to_json(orient="split", index=False, date_format="iso"))
except Exception as error:
    answer["error"] = f"{type(error).__name__}: {error}"[:600]
answer["printed"] = printed.getvalue()[:2000]
sys.__stdout__.buffer.write(json.dumps(answer, default=str).encode())
