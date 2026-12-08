"""
AI Academy Enquiry Assistant - RAG core (v1)

Flow:  FAQ file (.txt/.pdf) -> chunks -> ChromaDB -> retrieve top-k -> Groq LLM -> answer

Usage (terminal test):
    export GROQ_API_KEY=your_key        (Windows PowerShell: $env:GROQ_API_KEY="your_key")
    python rag.py ingest faq_sample.txt
    python rag.py chat
"""

import os
import re
import sys
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions
from groq import Groq

# Multilingual embeddings (free, runs locally): English + Urdu + Roman Urdu queries
EMBED_FN = embedding_functions.SentenceTransformerEmbeddingFunction(
    model_name="paraphrase-multilingual-MiniLM-L12-v2"
)

# ---------- Settings ----------
MODEL = "openai/gpt-oss-20b"   # confirmed available on your Groq key; "openai/gpt-oss-120b" is the bigger option
DB_PATH = "chroma_db"
COLLECTION = "academy_faq"
TOP_K = 5
MAX_CHUNK_CHARS = 800

SYSTEM_PROMPT = """You are the enquiry assistant of a coaching academy.
Answer the student's question ONLY using the FAQ context provided below.

Rules:
1. If the answer is not in the context, say clearly that you don't have that information
   and suggest contacting the academy directly. NEVER guess fees, dates, timings or policies.
2. Reply in the same language the student used: English, Urdu, or Roman Urdu (Hinglish).
3. Keep answers short and friendly (2-5 sentences). Use bullet points only for lists like fees or timings.
4. Do NOT ask for the student's name or phone number unless the LEAD INSTRUCTION below says so.
   For normal questions (fees, timings, etc.) just answer and stop.
"""

LEAD_INSTRUCTION = (
    "LEAD INSTRUCTION: The student wants to join. First answer using the FAQ context "
    "(e.g. the admission process steps and documents needed), then invite them to share "
    "their name, phone number and the course they want so the academy can follow up."
)

URDU_SCRIPT = re.compile(r"[\u0600-\u06FF]")

def language_hint(question: str) -> str:
    """Tell the model which script to reply in (Roman Urdu stays in Latin letters)."""
    if URDU_SCRIPT.search(question):
        return "LANGUAGE INSTRUCTION: The student wrote in Urdu script. Reply in Urdu script."
    return ("LANGUAGE INSTRUCTION: The student wrote in Latin letters. Reply in Latin letters only: "
            "English only if they wrote English. If their words are Urdu written in Latin letters "
            "(e.g. 'hai', 'kya', 'kitni', 'mujhe', 'lena'), even a short question like 'hostel hai?', "
            "reply in Roman Urdu, not English. "
            "NEVER use Urdu/Arabic script.")


NO_CONTEXT_REPLY = (
    "Is baare mein mere paas abhi maloomat nahi hai. "
    "Aap academy se seedha rabta kar sakte hain, ya apna naam aur phone number "
    "chhor dein, hum aapko call karenge."
)

LEAD_KEYWORDS = [
    "admission", "enroll", "enrol", "join", "register", "registration",
    "apply", "seat", "book", "demo class", "trial", "داخلہ", "dakhla", "dakhla lena",
]


# ---------- Document loading + chunking ----------
def load_text(path: str) -> str:
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(p))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return p.read_text(encoding="utf-8")


def split_long(block: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split an oversized block at sentence boundaries."""
    if len(block) <= limit:
        return [block]
    sentences = re.split(r"(?<=[.!?۔])\s+", block)
    parts, current = [], ""
    for s in sentences:
        if current and len(current) + len(s) + 1 > limit:
            parts.append(current.strip())
            current = s
        else:
            current = f"{current} {s}".strip()
    if current:
        parts.append(current.strip())
    return parts


def make_chunks(text: str) -> list[str]:
    """FAQ-friendly chunking: one blank-line-separated block (e.g. one Q+A) = one chunk."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    chunks = []
    for b in blocks:
        chunks.extend(split_long(b))
    return chunks


# ---------- Vector store ----------
def get_client():
    return chromadb.PersistentClient(path=DB_PATH)


def ingest(path: str) -> int:
    """(Re)build the index from a FAQ file. Uses the multilingual embedding model above."""
    chunks = make_chunks(load_text(path))
    client = get_client()
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    col = client.create_collection(COLLECTION, embedding_function=EMBED_FN)
    col.add(
        documents=chunks,
        ids=[f"chunk_{i}" for i in range(len(chunks))],
        metadatas=[{"source": Path(path).name, "chunk": i} for i in range(len(chunks))],
    )
    return len(chunks)


def retrieve(question: str, k: int = TOP_K) -> list[str]:
    col = get_client().get_collection(COLLECTION, embedding_function=EMBED_FN)
    res = col.query(query_texts=[question], n_results=k)
    return res["documents"][0] if res["documents"] else []


# ---------- Answer generation ----------
def wants_to_enroll(text: str) -> bool:
    """Simple keyword check; the UI uses this to show the lead-capture form."""
    t = text.lower()
    return any(kw in t for kw in LEAD_KEYWORDS)


def answer(question: str, history: list[dict] | None = None) -> dict:
    """
    history: optional list of {"role": "user"/"assistant", "content": "..."} (last few turns)
    returns: {"answer": str, "sources": [chunks], "show_lead_form": bool}
    """
    enroll = wants_to_enroll(question)
    # Short intent-only messages ("mujhe admission lena hai") match poorly, so add topic words
    search_query = question + " admission process steps documents CNIC" if enroll else question
    chunks = retrieve(search_query)
    if not chunks:
        return {"answer": NO_CONTEXT_REPLY, "sources": [], "show_lead_form": True}

    context = "\n\n---\n\n".join(chunks)
    extra = f"{language_hint(question)}\n{LEAD_INSTRUCTION if enroll else ''}"
    messages = [{"role": "system", "content": f"{SYSTEM_PROMPT}\n{extra}\n\nFAQ CONTEXT:\n{context}"}]
    if history:
        messages.extend(history[-6:])
    messages.append({"role": "user", "content": question})

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    resp = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=0.2,   # low = fewer made-up details
        max_tokens=1000,   # gpt-oss models spend some tokens on reasoning, so keep this generous
    )
    return {
        "answer": (resp.choices[0].message.content or "").strip() or NO_CONTEXT_REPLY,
        "sources": chunks,
        "show_lead_form": enroll,
    }


# ---------- Terminal test ----------
if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "ingest":
        n = ingest(sys.argv[2])
        print(f"Indexed {n} chunks from {sys.argv[2]}")
    elif len(sys.argv) >= 2 and sys.argv[1] == "chat":
        hist = []
        print("Chat shuru (exit likhne par band):")
        while True:
            q = input("\nAap: ").strip()
            if q.lower() in {"exit", "quit"}:
                break
            r = answer(q, hist)
            print(f"\nBot: {r['answer']}")
            if r["show_lead_form"]:
                print("[UI: lead form dikhao]")
            hist += [{"role": "user", "content": q}, {"role": "assistant", "content": r["answer"]}]
    else:
        print(__doc__)