"""
AI Enquiry Assistant - FastAPI backend (v1)

Connects any frontend (e.g. the Bolt/React one) to the tested RAG core in rag.py.
Uses ONLY rag.ingest(path) and rag.answer(question, history).

Endpoints
    GET  /health   -> {"status": "ok", "ready": true, "chunks": 30}
    POST /chat     -> {question, history[]}  =>  {answer, sources[], show_lead_form}
    POST /lead     -> {name, phone, course, batch, message}  =>  {ok: true}
    GET  /leads    -> all leads (needs header X-Admin-Key; disabled unless ADMIN_API_KEY is set)

Environment variables
    GROQ_API_KEY      required (used by rag.py)
    ALLOWED_ORIGINS   optional, comma separated, default "*" (restrict to the frontend URL before real clients)
    ADMIN_API_KEY     optional, enables GET /leads

Run locally:  uvicorn main:app --port 8000     then open http://localhost:8000/docs
"""

# Newer sqlite for ChromaDB on Linux hosts (skipped silently on Windows)
try:
    import pysqlite3  # type: ignore
    import sys as _sys
    _sys.modules["sqlite3"] = _sys.modules.pop("pysqlite3")
except ImportError:
    pass

import csv
import hmac
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import rag

# ---------------- Config ----------------
FAQ_FILE = "faq_islamabad_academy.txt"
LEADS_FILE = "leads.csv"
LEAD_FIELDS = ["timestamp", "name", "phone", "course", "batch", "message"]
PKT = timezone(timedelta(hours=5))   # Pakistan time

logger = logging.getLogger("enquiry-api")
logging.basicConfig(level=logging.INFO)

state = {"ready": False, "chunks": 0}
_lead_lock = threading.Lock()


# ---------------- Startup ----------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Index the FAQ once when the server starts."""
    if not os.environ.get("GROQ_API_KEY"):
        logger.warning("GROQ_API_KEY is not set - /chat will fail until it is.")
    try:
        state["chunks"] = rag.ingest(FAQ_FILE)
        state["ready"] = True
        logger.info("Indexed %s chunks from %s", state["chunks"], FAQ_FILE)
    except Exception:
        logger.exception("Could not index %s", FAQ_FILE)
    yield


app = FastAPI(title="AI Enquiry Assistant API", version="1.0", lifespan=lifespan)

origins = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- Schemas ----------------
class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    history: list[Turn] = Field(default_factory=list, max_length=10)


class ChatResponse(BaseModel):
    answer: str
    sources: list[str]
    show_lead_form: bool


class LeadRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=7, max_length=30)
    course: str = Field(min_length=1, max_length=100)
    batch: str = Field(default="", max_length=50)
    message: str = Field(default="", max_length=1000)


# ---------------- Helpers ----------------
def normalize_phone(raw: str) -> str | None:
    """Pakistani mobile -> 03XXXXXXXXX, or None if invalid."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    m = re.fullmatch(r"(?:\+92|0092|92|0)(3\d{9})", digits)
    return f"0{m.group(1)}" if m else None


def _safe_cell(value: str) -> str:
    """Stop spreadsheet formula injection (cells starting with = + - @)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def save_lead(data: dict) -> None:
    """Append one lead to leads.csv. Swap this ONE function for Google Sheets/Supabase later."""
    path = Path(LEADS_FILE)
    row = {"timestamp": datetime.now(PKT).strftime("%Y-%m-%d %H:%M:%S"),
           **{k: _safe_cell(str(v)) for k, v in data.items()}}
    with _lead_lock:
        is_new = not path.exists()
        with path.open("w" if is_new else "a", newline="",
                       encoding="utf-8-sig" if is_new else "utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=LEAD_FIELDS)
            if is_new:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in LEAD_FIELDS})


# ---------------- Endpoints ----------------
@app.get("/")
def root():
    return {"service": "AI Enquiry Assistant API", "docs": "/docs", "health": "/health"}


@app.get("/health")
def health():
    return {"status": "ok", "ready": state["ready"], "chunks": state["chunks"]}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    # Plain `def` on purpose: FastAPI runs it in a worker thread, so the slow RAG call
    # does not block other requests.
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Question is empty.")
    if not state["ready"]:
        raise HTTPException(status_code=503, detail="The knowledge base is not ready yet. Please try again in a minute.")
    try:
        result = rag.answer(question, [t.model_dump() for t in req.history])
    except Exception:
        logger.exception("rag.answer failed")
        raise HTTPException(status_code=502, detail="The assistant could not answer right now. Please try again.")
    return ChatResponse(
        answer=result["answer"],
        sources=result.get("sources", []),
        show_lead_form=bool(result.get("show_lead_form")),
    )


@app.post("/lead")
def lead(req: LeadRequest):
    phone = normalize_phone(req.phone)
    if not phone:
        raise HTTPException(status_code=422, detail="Please enter a valid Pakistani mobile number, e.g. 0300-1234567.")
    try:
        save_lead({"name": req.name.strip(), "phone": phone, "course": req.course.strip(),
                   "batch": req.batch.strip(), "message": req.message.strip()})
    except OSError:
        logger.exception("Could not save lead")
        raise HTTPException(status_code=500, detail="Could not save your details. Please contact the academy directly.")
    return {"ok": True}


@app.get("/leads")
def leads(x_admin_key: str | None = Header(default=None)):
    expected = os.environ.get("ADMIN_API_KEY")
    if not expected:
        raise HTTPException(status_code=404, detail="Not found.")
    if not x_admin_key or not hmac.compare_digest(x_admin_key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid admin key.")
    path = Path(LEADS_FILE)
    if not path.exists():
        return []
    with _lead_lock, path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))