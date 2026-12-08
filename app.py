"""
AI Enquiry Assistant - Streamlit app (v1)

Uses rag.py (already tested):  rag.ingest(path) and rag.answer(question, history).
Change the academy details in the CONFIG block below; nothing else needs editing for a new client.

Run locally:   streamlit run app.py
Admin page:    open the app URL with  ?page=admin   (password = ADMIN_PASSWORD secret)
"""

# --- Streamlit Cloud runs an old sqlite3 that ChromaDB rejects. This swaps in a newer one
# --- when pysqlite3 is installed (Linux only). On Windows it is skipped silently.
try:
    import pysqlite3  # type: ignore
    import sys as _sys
    _sys.modules["sqlite3"] = _sys.modules.pop("pysqlite3")
except ImportError:
    pass

import csv
import hmac
import os
import re
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

# =====================================================================
# CONFIG  (the only block you edit per client)
# =====================================================================
ACADEMY_NAME = "Bright Path Academy"
SHORT_NAME = "Bright Path"
CITY = "Islamabad"
TAGLINE = "Your Path to IELTS & Digital Skills"
PRIMARY_COLOR = "#1E5EFF"
LOGO_EMOJI = "🎓"
LOGO_FILE = "logo.png"              # optional: put logo.png next to app.py to show it in the sidebar
PHONE = "0300-1234567"
EMAIL = "info@brightpath.example"
ADDRESS = "Office 12, 2nd Floor, Zeta Plaza, Blue Area, Islamabad"
FAQ_FILE = "faq_islamabad_academy.txt"
LEADS_FILE = "leads.csv"

COURSES = {
    "IELTS Preparation": "8 weeks. All four modules, a mock test every week.",
    "Spoken English": "3 months. Conversation, pronunciation and presentations.",
    "Computer Basics & MS Office": "2 months. Typing, Word, Excel, PowerPoint, internet.",
    "Advanced Computer Skills": "3 months. Advanced Excel, Python basics, Canva, freelancing.",
}
BATCHES = ["Morning", "Evening", "Weekend", "Online"]
OPENING_HOURS = [
    ("Monday - Saturday", "9:00 AM - 8:00 PM"),
    ("Sunday", "Weekend batch classes only"),
]
WELCOME_MESSAGE = (
    f"Assalam o Alaikum! 👋 Welcome to **{ACADEMY_NAME}**.\n\n"
    "I can answer questions about our courses, fees, timings and admissions. "
    "Aap English ya Roman Urdu mein pooch sakte hain."
)
QUICK_QUESTIONS = [
    ("💰 IELTS fee", "How much is the IELTS fee?"),
    ("🕒 Class timings", "What are the class timings?"),
    ("📝 Admission process", "What is the admission process?"),
    ("💻 Online classes", "Do you have online classes?"),
]

PKT = timezone(timedelta(hours=5))   # Pakistan time, no extra library needed
HISTORY_TURNS = 6                     # last messages sent to the model

# =====================================================================
# Small helpers
# =====================================================================
def get_secret(name: str, default=None):
    """Read from st.secrets (Streamlit Cloud / .streamlit/secrets.toml), else environment variable."""
    try:
        return st.secrets[name]
    except Exception:
        return os.environ.get(name, default)


def normalize_phone(raw: str) -> str | None:
    """Return a Pakistani mobile number as 03XXXXXXXXX, or None if it is not valid."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    m = re.fullmatch(r"(?:\+92|0092|92|0)(3\d{9})", digits)
    return f"0{m.group(1)}" if m else None


def whatsapp_url() -> str:
    n = normalize_phone(PHONE)
    return f"https://wa.me/92{n[1:]}" if n else ""


def contact_line() -> str:
    link = whatsapp_url()
    wa = f"[WhatsApp us]({link}) or " if link else ""
    return f"{wa}call {PHONE}"


# =====================================================================
# Lead storage  (swap this ONE function for Google Sheets later)
# =====================================================================
LEAD_FIELDS = ["timestamp", "name", "phone", "course", "batch", "message"]


def save_lead(data: dict) -> None:
    """Append one lead to leads.csv. Raises OSError if the file cannot be written."""
    path = Path(LEADS_FILE)
    is_new = not path.exists()
    row = {"timestamp": datetime.now(PKT).strftime("%Y-%m-%d %H:%M:%S"), **data}
    # utf-8-sig only on creation so Excel opens Urdu names correctly without repeating the BOM
    with path.open("w" if is_new else "a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LEAD_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in LEAD_FIELDS})


def load_leads():
    """Return all leads as a DataFrame (empty if none yet)."""
    import pandas as pd
    path = Path(LEADS_FILE)
    if not path.exists():
        return pd.DataFrame(columns=LEAD_FIELDS)
    return pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")


# =====================================================================
# Styling
# =====================================================================
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');
:root { --brand: __BRAND__; }
html, body, [class*="css"], .stMarkdown, button, input, textarea {
    font-family: 'Plus Jakarta Sans', 'Segoe UI', sans-serif;
}
#MainMenu, footer, .stDeployButton, [data-testid="stDeployButton"] { visibility: hidden; height: 0; }
.block-container { max-width: 860px; padding-top: 4.5rem; padding-bottom: 6rem; }

.ea-header { display: flex; align-items: center; gap: 14px; padding: 16px 20px;
    border-radius: 14px; background: var(--brand); color: #fff; margin-bottom: 18px; }
.ea-logo { font-size: 30px; line-height: 1; }
.ea-title { font-size: 1.35rem; font-weight: 700; line-height: 1.2; }
.ea-tagline { font-size: .9rem; opacity: .9; }
.ea-badge { margin-left: auto; display: flex; align-items: center; gap: 6px; font-size: .8rem;
    background: rgba(255,255,255,.18); padding: 5px 12px; border-radius: 999px; white-space: nowrap; }
.ea-dot { width: 8px; height: 8px; border-radius: 50%; background: #4ade80; display: inline-block; }

[data-testid="stChatMessage"] { border-radius: 16px; padding: 12px 16px; margin-bottom: 8px;
    background: rgba(128,128,128,.08); }
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    background: color-mix(in srgb, var(--brand) 12%, transparent); }
[data-testid="stChatMessage"] p { line-height: 1.55; }

.stButton > button { border-radius: 10px; border: 1px solid color-mix(in srgb, var(--brand) 45%, transparent); }
.stButton > button:hover { border-color: var(--brand); color: var(--brand); }
[data-testid="stFormSubmitButton"] > button, .stButton > button[kind="primary"] {
    background: var(--brand); border-color: var(--brand); color: #fff; }

.ea-card { border: 1px solid rgba(128,128,128,.25); border-radius: 12px; padding: 12px 14px;
    font-size: .88rem; line-height: 1.5; margin-bottom: 12px; }
.ea-card b { display: block; margin-bottom: 4px; }
.ea-foot { font-size: .75rem; opacity: .6; text-align: center; margin-top: 18px; }

@media (max-width: 640px) {
    .ea-header { flex-wrap: wrap; padding: 14px; }
    .ea-badge { margin-left: 0; }
    .block-container { padding-left: .8rem; padding-right: .8rem; }
}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS.replace("__BRAND__", PRIMARY_COLOR), unsafe_allow_html=True)


def render_header() -> None:
    st.markdown(
        f"""<div class="ea-header">
              <div class="ea-logo">{LOGO_EMOJI}</div>
              <div><div class="ea-title">{ACADEMY_NAME}</div><div class="ea-tagline">{TAGLINE}</div></div>
              <div class="ea-badge"><span class="ea-dot"></span>Online</div>
            </div>""",
        unsafe_allow_html=True,
    )


def render_sidebar() -> None:
    with st.sidebar:
        if Path(LOGO_FILE).exists():
            st.image(LOGO_FILE, width="stretch")
        st.markdown(
            f"""<div class="ea-card"><b>Contact</b>
                {ADDRESS}<br>Phone / WhatsApp: {PHONE}<br>{EMAIL}</div>""",
            unsafe_allow_html=True,
        )
        courses_html = "".join(f"<b>{n}</b>{d}<br><br>" for n, d in COURSES.items())
        st.markdown(f'<div class="ea-card"><b>Our courses</b><br>{courses_html}</div>', unsafe_allow_html=True)
        hours_html = "<br>".join(f"{d}: {t}" for d, t in OPENING_HOURS)
        st.markdown(f'<div class="ea-card"><b>Opening hours</b>{hours_html}</div>', unsafe_allow_html=True)
        if st.button("🗑️ Clear chat", width="stretch"):
            reset_chat()
            st.rerun()
        st.markdown('<div class="ea-foot">Powered by AI Enquiry Assistant</div>', unsafe_allow_html=True)


# =====================================================================
# Chat state
# =====================================================================
def reset_chat() -> None:
    """Start a fresh conversation (also treated as a new student, so the lead form can show again)."""
    st.session_state.messages = [{"role": "assistant", "content": WELCOME_MESSAGE,
                                  "welcome": True, "skip_history": True}]
    st.session_state.lead_done = False
    st.session_state.pending = None


def init_state() -> None:
    if "messages" not in st.session_state:
        reset_chat()


def queue_question(text: str) -> None:
    st.session_state.pending = text


@st.cache_resource(show_spinner="Preparing the knowledge base...")
def setup_index() -> int:
    """Build the FAQ index once per server start (this also covers a missing chroma_db folder)."""
    import rag
    return rag.ingest(FAQ_FILE)


def build_history() -> list[dict]:
    """Previous turns only (the new question is passed separately). Skips welcome/error messages."""
    prev = [m for m in st.session_state.messages[:-1] if not m.get("skip_history")]
    return [{"role": m["role"], "content": m["content"]} for m in prev][-HISTORY_TURNS:]


def ask_bot(question: str) -> dict:
    import rag
    return rag.answer(question, build_history())


def friendly_error() -> str:
    return (f"Sorry, I'm having trouble answering right now. Please try again in a minute, "
            f"or {contact_line()} and our team will help you directly.")


# =====================================================================
# Chat UI
# =====================================================================
def render_sources(sources: list[str]) -> None:
    with st.expander("📄 Source from FAQ"):
        for i, chunk in enumerate(sources):
            if i:
                st.divider()
            st.caption(chunk)


def render_quick_questions() -> None:
    cols = st.columns(len(QUICK_QUESTIONS))
    for col, (label, question) in zip(cols, QUICK_QUESTIONS):
        col.button(label, key=f"quick_{label}", on_click=queue_question, args=(question,),
                   width="stretch")


def render_lead_form() -> None:
    """Inline enquiry form. Shown under the latest bot answer when show_lead_form is True."""
    with st.form("lead_form"):
        st.markdown("**Share your details and our team will contact you**")
        name = st.text_input("Full name")
        phone = st.text_input("Mobile number", placeholder="03XX-XXXXXXX")
        course = st.selectbox("Course", list(COURSES))
        batch = st.selectbox("Preferred batch", BATCHES)
        note = st.text_area("Message (optional)", height=70)
        consent = st.checkbox(f"I agree to be contacted by {ACADEMY_NAME} about my enquiry.")
        submitted = st.form_submit_button("Send my details")

    if not submitted:
        return
    clean_phone = normalize_phone(phone)
    if len(name.strip()) < 2:
        st.error("Please enter your full name.")
    elif not clean_phone:
        st.error("Please enter a valid Pakistani mobile number, e.g. 0300-1234567.")
    elif not consent:
        st.error("Please tick the consent box so we can contact you.")
    else:
        try:
            save_lead({"name": name.strip(), "phone": clean_phone, "course": course,
                       "batch": batch, "message": note.strip()})
        except OSError:
            traceback.print_exc()
            st.error(f"We could not save your details. Please {contact_line()}.")
            return
        st.session_state.lead_done = True
        st.session_state.messages.append({
            "role": "assistant", "skip_history": True,
            "content": (f"✅ Thank you, {name.strip()}! We have received your enquiry for **{course}**. "
                        f"Our team will contact you on {clean_phone} soon."),
        })
        st.rerun()


def render_messages() -> None:
    msgs = st.session_state.messages
    last = len(msgs) - 1
    for i, m in enumerate(msgs):
        with st.chat_message(m["role"], avatar=LOGO_EMOJI if m["role"] == "assistant" else None):
            st.markdown(m["content"])
            if m.get("sources"):
                render_sources(m["sources"])
            if m.get("welcome") and len(msgs) == 1:
                render_quick_questions()
            if i == last and m.get("lead") and not st.session_state.lead_done:
                render_lead_form()


def run_chat() -> None:
    """Main chat flow: show history, accept a question, get the answer, redraw."""
    prompt = st.chat_input("Ask about courses, fees, timings or admission...")
    if st.session_state.pending:
        prompt, st.session_state.pending = st.session_state.pending, None

    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
    render_messages()

    if prompt:
        with st.chat_message("assistant", avatar=LOGO_EMOJI):
            with st.spinner(f"{SHORT_NAME} is typing..."):
                try:
                    result = ask_bot(prompt)
                    reply = {"role": "assistant", "content": result["answer"],
                             "sources": result.get("sources", []),
                             "lead": bool(result.get("show_lead_form"))}
                except Exception:
                    traceback.print_exc()     # full error goes to the server log, not to the student
                    reply = {"role": "assistant", "content": friendly_error(), "skip_history": True}
        st.session_state.messages.append(reply)
        st.rerun()


# =====================================================================
# Admin page  (open the app with ?page=admin)
# =====================================================================
def render_admin() -> None:
    st.markdown(f"### {LOGO_EMOJI} {ACADEMY_NAME} - Admin")
    st.markdown("[← Back to chat](/)")
    expected = get_secret("ADMIN_PASSWORD")
    if not expected:
        st.warning("Admin is disabled. Add ADMIN_PASSWORD to your secrets to turn it on.")
        return
    if not st.session_state.get("admin_ok"):
        with st.form("admin_login"):
            pw = st.text_input("Admin password", type="password")
            if st.form_submit_button("Log in"):
                if hmac.compare_digest(pw.encode(), str(expected).encode()):
                    st.session_state.admin_ok = True
                    st.rerun()
                st.error("Wrong password.")
        return

    df = load_leads()
    if df.empty:
        st.info("No enquiries yet. They will appear here after a student submits the form.")
        return
    today = datetime.now(PKT).strftime("%Y-%m-%d")
    c1, c2 = st.columns(2)
    c1.metric("Total enquiries", len(df))
    c2.metric("Today", int(df["timestamp"].str.startswith(today).sum()))
    st.markdown("**Enquiries per course**")
    st.bar_chart(df["course"].value_counts())
    st.markdown("**All enquiries**")
    st.dataframe(df.sort_values("timestamp", ascending=False), width="stretch", hide_index=True)
    st.download_button("Download CSV", df.to_csv(index=False).encode("utf-8-sig"),
                       file_name="leads.csv", mime="text/csv")
    if st.button("Log out"):
        st.session_state.admin_ok = False
        st.rerun()


# =====================================================================
# Entry point
# =====================================================================
def main() -> None:
    st.set_page_config(page_title=f"{ACADEMY_NAME} - Enquiry Assistant", page_icon=LOGO_EMOJI,
                       layout="wide", initial_sidebar_state="expanded")
    inject_css()

    if st.query_params.get("page") == "admin":
        render_admin()
        return

    render_sidebar()
    render_header()

    key = get_secret("GROQ_API_KEY")
    if not key:
        st.error("GROQ_API_KEY is missing. Add it to Streamlit secrets (or set it as an environment variable).")
        st.stop()
    os.environ["GROQ_API_KEY"] = str(key)

    try:
        setup_index()
    except FileNotFoundError:
        st.error(f"FAQ file '{FAQ_FILE}' was not found next to app.py.")
        st.stop()

    init_state()
    run_chat()


main()