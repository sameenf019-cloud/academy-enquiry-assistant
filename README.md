# AI Enquiry Assistant

A chat assistant for coaching academies. It answers questions about courses, fees, timings and
admissions from the academy's own FAQ document (RAG: ChromaDB + Groq) and collects student leads.

## Files
- `app.py` - Streamlit app (branding is in the CONFIG block at the top)
- `rag.py` - retrieval + answer logic
- `faq_islamabad_academy.txt` - sample FAQ (fictional Bright Path Academy)
- `requirements.txt`, `.gitignore`, `secrets.toml.example`

## Run locally (Windows)
1. Install Python 3.11 or 3.12 (tick "Add Python to PATH").
2. In the project folder: `pip install -r requirements.txt`
3. Create `.streamlit/secrets.toml` (copy from `secrets.toml.example`) and fill in your keys.
4. `streamlit run app.py` - opens at http://localhost:8501
5. Admin page: http://localhost:8501/?page=admin

## Deploy on Streamlit Community Cloud (free)
1. Push the files to a GitHub repo (never upload secrets, leads.csv or chroma_db).
2. share.streamlit.io > sign in with GitHub > Create app > pick the repo, main file `app.py`.
3. Advanced settings > Secrets: paste `GROQ_API_KEY` and `ADMIN_PASSWORD`.
4. Deploy. Open the link once before every demo so the app is awake.

## Notes
- Leads are saved to `leads.csv`. On Streamlit Cloud this file is erased when the app restarts,
  so move `save_lead()` to Google Sheets before using it with real clients.
- To change the academy: edit the CONFIG block in `app.py` and replace the FAQ file.