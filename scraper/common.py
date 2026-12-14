"""Shared helpers: paths, JSON storage, HTTP, IDs, HTML-to-text, thumbnails."""
import hashlib
import io
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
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

# Business rules for how long things stay on the dashboard (see expired()).
# e.g. a product the shop published 2026-10-01 disappears after 2026-10-31, even if first seen later;
# an event ending 2026-12-01 disappears after 2026-12-08, however long ago it was announced.
MAX_AGE_DAYS = 30
EVENT_GRACE_DAYS = 7
SNAPSHOT_MAX_CHARS = 2000   # captured source text shown in the "verify" panel
# Budget: drops priced above this (after currency conversion) are dropped; events and unpriced drops are kept.
# e.g. "¥80,000" ≈ S$640 -> dropped; "THB 9,500" ≈ S$360 -> kept; a price in an unknown currency -> kept.
MAX_DROP_PRICE = 500
BUDGET_CURRENCY = "SGD"
FX_URL = "https://api.frankfurter.dev/v1/latest"   # free daily ECB rates, no key
# Events elsewhere are dropped (can't attend a market in France); drops from overseas shops stay, as they ship.
# Countries are ISO 3166-1 alpha-2, e.g. an event in Saint-Ouen -> "FR" -> dropped; unknown country "" -> kept.
EVENT_COUNTRIES = {"TH", "SG", "JP"}
# Kinds of items the buyer doesn't want, matched as whole words in title + product type (case-insensitive).
# Add to this list to hide more, e.g. "LC4 Tee" (type "Merch") or "Salad Girl T-Shirt" -> hidden.
UNWANTED_WORDS = ["t-shirt", "t-shirts", "tshirt", "tee", "tees", "merch"]
UNWANTED = re.compile(r"\b(" + "|".join(map(re.escape, UNWANTED_WORDS)) + r")\b", re.I)
# Shops also sell things that aren't items, e.g. AEAE's "Terrarium Workshop", Albus Art's "Jewelry Design Camp".
NON_ITEM = re.compile(r"\b(workshops?|class(es)?|camps?|courses?|program(me)?s?|gift ?(cards?|notes?|wrap(ping)?)|vouchers?|lessons?|"
                      r"trials?|memberships?)\b", re.I)

HTTP = requests.Session()
# Ride out brief blips (dropped connections, 429/5xx) with a few spaced retries; 4xx like 403 are not retried.
# e.g. "[Errno 101] Network is unreachable" on one GitHub run, fine on the next.
HTTP.mount("https://", HTTPAdapter(max_retries=Retry(
    total=3, backoff_factor=3, status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods={"GET", "HEAD"}, raise_on_status=False)))
HTTP.mount("http://", HTTP.get_adapter("https://"))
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
    (kind, title, summary, price, price_value, price_currency, city, country, venue, start_date, end_date, confidence)."""
    return {
        "id": item_id,
        "kind": fields["kind"],
        "title": fields.get("title", ""),
        "summary": fields.get("summary", ""),
        "price": fields.get("price", ""),
        "price_value": fields.get("price_value") or 0,       # numeric amount, 0 = unknown
        "price_currency": fields.get("price_currency", ""),  # ISO 4217, e.g. "THB"
        "city": fields.get("city") or source.get("city", ""),
        "country": (fields.get("country") or "").upper(),  # ISO alpha-2, e.g. "SG"; dashboard filters by it
        "venue": fields.get("venue", ""),
        "start_date": fields.get("start_date", ""),
        "end_date": fields.get("end_date", ""),
        "confidence": fields.get("confidence", "high"),
        "sold_out": bool(fields.get("sold_out")),
        "image": image,
        "link": link,                       # the exact post/product/page to verify against
        "source": {"name": source["name"], "type": source["type"], "target": source["target"]},
        "posted_at": posted_at,
        "captured_at": now_iso(),
        "snapshot": snapshot[:SNAPSHOT_MAX_CHARS],  # what the source said when captured
    }


_fx_rates: dict | None = None


def _budget_rates() -> dict:
    """Units of each currency per 1 BUDGET_CURRENCY, fetched once per run; {} if the rate service is down."""
    global _fx_rates
    if _fx_rates is None:
        try:
            r = HTTP.get(FX_URL, params={"base": BUDGET_CURRENCY}, timeout=15)
            r.raise_for_status()
            _fx_rates = {**r.json()["rates"], BUDGET_CURRENCY: 1.0}
        except Exception as e:
            print(f"  ! exchange rates unavailable ({type(e).__name__}); price filter skipped this run")
            _fx_rates = {}
    return _fx_rates


def out_of_area(item: dict) -> bool:
    """True for an event in a country outside EVENT_COUNTRIES, e.g. a flea market in France."""
    return item["kind"] == "event" and bool(item.get("country")) and item["country"] not in EVENT_COUNTRIES


def not_an_item(item: dict) -> bool:
    """True for a 'drop' that's really a class/workshop/gift card, e.g. "1-Day Fashion Camp"."""
    return item["kind"] == "drop" and bool(NON_ITEM.search(item.get("title", "")))


def expired(item: dict) -> bool:
    """Dated events expire EVENT_GRACE_DAYS after their last day; everything else MAX_AGE_DAYS after the source
    posted it (or after we first saw it, when the source gives no date), e.g. a product published 75 days ago."""
    last_day = item.get("end_date") or item.get("start_date")
    if item["kind"] == "event" and last_day:
        try:
            return date.fromisoformat(last_day) < date.today() - timedelta(days=EVENT_GRACE_DAYS)
        except ValueError:
            pass
    since = datetime.fromisoformat(item.get("posted_at") or item["captured_at"])
    since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    return since < datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)


def unwanted(item: dict) -> bool:
    """True for a drop matching UNWANTED_WORDS, e.g. "Atomic Daydream T-Shirt"."""
    return item["kind"] == "drop" and bool(UNWANTED.search(f"{item.get('title', '')} {item.get('summary', '')}"))


# Kinds of items to show and alert on. Add "event" to see fairs, markets and pop-ups again
# (and switch their sources back on in the dashboard's Sources tab).
WANTED_KINDS = {"drop"}


def filtered_out(item: dict) -> bool:
    """The one list of rules that keeps an item off the dashboard and out of alerts."""
    return (item["kind"] not in WANTED_KINDS
            or expired(item) or over_budget(item) or out_of_area(item) or not_an_item(item) or unwanted(item)
            or (item["kind"] == "drop" and item.get("sold_out", False)))


def budget_price(item: dict) -> float | None:
    """The price in BUDGET_CURRENCY, e.g. 990 EUR -> 1388.4; None if unpriced or the currency is unknown."""
    rate = _budget_rates().get((item.get("price_currency") or "").upper())
    return round(item["price_value"] / rate, 2) if item.get("price_value") and rate else None


def over_budget(item: dict) -> bool:
    """True for a drop whose price converts to more than MAX_DROP_PRICE, e.g. 990 EUR ≈ 1,390 SGD -> True."""
    price = budget_price(item)
    return item["kind"] == "drop" and price is not None and price > MAX_DROP_PRICE


def seen_only(item_id: str) -> dict:
    """Marks an ID as handled without showing it, e.g. a shop's older products on its first run,
    so they never surface later as 'new'. run.py treats kind 'other' as record-but-hide."""
    return {"id": item_id, "kind": "other", "captured_at": now_iso()}


def html_to_text(html: str, with_images: bool = False) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()
    # Keep link targets inline so the LLM can return per-item source URLs.
    for a in soup.find_all("a", href=True):
        a.append(f" <{a['href']}>")
    if with_images:  # and photo URLs, so it can pick each item's picture, e.g. "[image /cdn/teak-chair.jpg]".
        # Lazy-loading shops keep the real URL in data-src, often on a wrapper div around a placeholder <img>.
        for el in soup.find_all(lambda t: t.name == "img" or t.has_attr("data-src")):
            src = _full_size(_largest_in_srcset(el.get("data-srcset") or el.get("srcset") or "")
                             or el.get("data-src") or (el.get("src") if el.name == "img" else "") or "")
            is_photo = src and not src.startswith("data:") and not re.search(r"\.(gif|svg)(\?|$)", src)  # skip spacers/icons
            marker = f"\n[image {src}]\n" if is_photo else ""
            if el.name == "img":
                el.replace_with(marker)
            else:
                el.insert(0, marker)
    return re.sub(r"\n\s*\n+", "\n", soup.get_text("\n")).strip()


def _largest_in_srcset(srcset: str) -> str:
    """e.g. "a.jpg 300w, b.jpg 1200w" -> "b.jpg"; "" if there's no srcset."""
    candidates = [c.split() for c in srcset.split(",") if c.strip()]
    sized = [(int(re.sub(r"\D", "", c[1]) or 0) if len(c) > 1 else 0, c[0]) for c in candidates]
    return max(sized)[1] if sized else ""


def _full_size(url: str) -> str:
    """Undo a site's thumbnail resizing so the saved picture is sharp. Pages often ship a small (even deliberately
    blurred) preview and swap in the real photo with JavaScript, which we don't run. e.g.
    Wix:       .../e1dce2_126a~mv2.jpg/v1/fill/w_147,h_147,blur_2/x.jpg -> .../e1dce2_126a~mv2.jpg
    WordPress: .../teak-chair-150x150.jpg                               -> .../teak-chair.jpg"""
    url = re.sub(r"(static\.wixstatic\.com/media/[^/]+)/v1/.*", r"\1", url)
    return re.sub(r"-\d{2,4}x\d{2,4}(\.(?:jpe?g|png|webp))", r"\1", url)


def save_thumbnail(image_bytes: bytes, item_id: str, max_px: int = 640) -> str:
    """Store a small JPEG copy (Instagram CDN links expire; other sites may block hotlinking)
    and return its dashboard-relative path."""
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    img.thumbnail((max_px, max_px))
    img.save(IMG_DIR / f"{item_id}.jpg", "JPEG", quality=80)
    return f"img/{item_id}.jpg"
