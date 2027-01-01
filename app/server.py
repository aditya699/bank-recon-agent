"""The page where a person approves or rejects. It runs on your own computer only."""

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import store
from app.check import Refused
from app.config import ROOT

app = FastAPI(title="Bank reconciliation agent")


class Decision(BaseModel):
    run: str
    id: str
    decision: str
    who: str
    note: str = ""


def guarded(action, *given):
    try:
        return action(*given)
    except Refused as error:
        raise HTTPException(400, str(error)) from None


@app.get("/")
def page():
    return FileResponse(ROOT / "app" / "page.html")


@app.get("/api/run")
def run():
    return guarded(store.load)


@app.post("/api/decide")
def decide(d: Decision):
    return guarded(store.decide, d.run, d.id, d.decision, d.who, d.note)


@app.get("/api/sign-off")
def sign_off():
    return FileResponse(guarded(store.sign_off), filename="signed_off.csv")
