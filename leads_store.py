"""
Lead storage shared by app.py (Streamlit) and main.py (FastAPI).

- If Google Sheets is configured, leads are appended to the sheet.
- If Sheets is not configured, or a write fails, the lead is saved to leads.csv instead,
  so a lead is never lost.

Setup: call configure(service_account_info, sheet_id) once at startup.
"""
import csv
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

LEAD_FIELDS = ["timestamp", "name", "phone", "course", "batch", "message"]
LEADS_FILE = "leads.csv"
PKT = timezone(timedelta(hours=5))   # Pakistan time

logger = logging.getLogger("leads-store")
_lock = threading.Lock()
_cfg = {"info": None, "sheet_id": None}
_cache = {"ws": None}


def configure(service_account_info, sheet_id) -> None:
    """service_account_info: dict or JSON string (or None). sheet_id: the id from the sheet URL."""
    info = service_account_info
    if isinstance(info, str):
        info = json.loads(info) if info.strip() else None
    info = dict(info) if info else None
    sheet_id = str(sheet_id).strip() if sheet_id else None
    if (info, sheet_id) == (_cfg["info"], _cfg["sheet_id"]):
        return                       # unchanged: keep the cached connection
    _cfg["info"], _cfg["sheet_id"] = info, sheet_id
    _cache["ws"] = None


def sheets_enabled() -> bool:
    return bool(_cfg["info"] and _cfg["sheet_id"])


def _worksheet():
    """First tab of the configured Google Sheet (connection is cached)."""
    if _cache["ws"] is None:
        import gspread
        client = gspread.service_account_from_dict(_cfg["info"])
        _cache["ws"] = client.open_by_key(_cfg["sheet_id"]).sheet1
    return _cache["ws"]


def _safe_cell(value: str) -> str:
    """CSV only: stop spreadsheet formula injection (cells starting with = + - @)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def _save_csv(row: dict) -> None:
    path = Path(LEADS_FILE)
    is_new = not path.exists()
    # utf-8-sig only on creation so Excel opens Urdu text correctly without repeating the BOM
    with path.open("w" if is_new else "a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LEAD_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow({k: _safe_cell(str(row.get(k, ""))) for k in LEAD_FIELDS})


def save_lead(data: dict) -> str:
    """Save one lead. Returns "sheet" or "csv" (where it ended up). Raises OSError only if even the CSV fails."""
    row = {"timestamp": datetime.now(PKT).strftime("%Y-%m-%d %H:%M:%S"), **data}
    if sheets_enabled():
        values = [str(row.get(k, "")) for k in LEAD_FIELDS]
        for _ in range(2):           # one retry, in case the cached connection went stale
            try:
                with _lock:
                    _worksheet().append_row(values)     # RAW: keeps "0300..." as text, no formulas
                return "sheet"
            except Exception:
                logger.exception("Google Sheets write failed")
                _cache["ws"] = None
        logger.error("Saving this lead to %s instead.", LEADS_FILE)
    with _lock:
        _save_csv(row)
    return "csv"


def load_leads() -> tuple[list[dict], str]:
    """Return (rows, source) where source is "sheet" or "csv"."""
    if sheets_enabled():
        try:
            with _lock:
                values = _worksheet().get_all_values()
            if not values:
                return [], "sheet"
            header, body = values[0], values[1:]
            return [dict(zip(header, r)) for r in body if any(c.strip() for c in r)], "sheet"
        except Exception:
            logger.exception("Google Sheets read failed")
            _cache["ws"] = None
    path = Path(LEADS_FILE)
    if not path.exists():
        return [], "csv"
    with _lock, path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f)), "csv"