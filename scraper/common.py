"""Shared helpers: paths, JSON storage, HTTP, IDs, HTML-to-text, thumbnails."""
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SOURCES_PATH = ROOT / "docs" / "sources.json"   # read by both scraper and dashboard
IMG_DIR = ROOT / "docs" / "img"
# Websites run on GitHub and Instagram runs on the Mac (Instagram logs out data-centre IPs), so each source type
# keeps its own results + bookkeeping and the two runs never edit the same file. The dashboard merges the item files.
# e.g. "instagram" -> docs/data/items-instagram.json (shown on dashboard) + data/state-instagram.json (seen IDs, hashes)
SCOPE_FILES = {
    "website": ("items.json", "state.json"),
    "instagram": ("items-instagram.json", "state-instagram.json"),
}


def items_path(scope: str) -> Path:
    return ROOT / "docs" / "data" / SCOPE_FILES[scope][0]


def state_path(scope: str) -> Path:
    return ROOT / "data" / SCOPE_FILES[scope][1]

# Business rules for how long things stay on the dashboard.
# e.g. a drop captured 2026-10-01 disappears after 2026-11-30; an event ending 2026-12-01 disappears after 2026-12-08.
DROP_RETENTION_DAYS = 60
EVENT_GRACE_DAYS = 7
SNAPSHOT_MAX_CHARS = 2000   # captured source text shown in the "verify" panel

HTTP = requests.Session()
HTTP.headers["User-Agent"] = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))


def stable_id(*parts: str) -> str:
    """Deterministic short ID so the same post/product/event is never stored twice.
    e.g. stable_id("instagram", "C1abcXYZ") -> "3f9a1c0d2e4b"."""
    return hashlib.sha1("|".join(p.strip().lower() for p in parts).encode()).hexdigest()[:12]


def source_key(source: dict) -> str:
    """Identity of a source = its type + target, so renaming it keeps its history."""
    return stable_id(source["type"], source["target"])


def build_item(item_id: str, source: dict, link: str, snapshot: str, fields: dict,
               image: str = "", posted_at: str = "") -> dict:
    """Single shape for every dashboard item. `fields` follows extract.ITEM_SCHEMA
    (kind, title, summary, price, city, venue, start_date, end_date, confidence)."""
    return {
        "id": item_id,
        "kind": fields["kind"],
        "title": fields.get("title", ""),
        "summary": fields.get("summary", ""),
        "price": fields.get("price", ""),
        "city": fields.get("city") or source.get("city", ""),
        "venue": fields.get("venue", ""),
        "start_date": fields.get("start_date", ""),
        "end_date": fields.get("end_date", ""),
        "confidence": fields.get("confidence", "high"),
        "image": image,
        "link": link,                       # the exact post/product/page to verify against
        "source": {"name": source["name"], "type": source["type"], "target": source["target"]},
        "posted_at": posted_at,
        "captured_at": now_iso(),
        "snapshot": snapshot[:SNAPSHOT_MAX_CHARS],  # what the source said when captured
    }


def seen_only(item_id: str) -> dict:
    """Marks an ID as handled without showing it, e.g. a shop's older products on its first run,
    so they never surface later as 'new'. run.py treats kind 'other' as record-but-hide."""
    return {"id": item_id, "kind": "other", "captured_at": now_iso()}


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()
    # Keep link targets inline so the LLM can return per-item source URLs.
    for a in soup.find_all("a", href=True):
        a.append(f" <{a['href']}>")
    return re.sub(r"\n\s*\n+", "\n", soup.get_text("\n")).strip()


def save_thumbnail(image_bytes: bytes, item_id: str, max_px: int = 480) -> str:
    """Store a small JPEG copy (Instagram CDN links expire) and return its dashboard-relative path."""
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    img.thumbnail((max_px, max_px))
    img.save(IMG_DIR / f"{item_id}.jpg", "JPEG", quality=78)
    return f"img/{item_id}.jpg"
