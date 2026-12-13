"""Website sources. Shopify stores are read from their public /products.json feed;
any other page is diffed and, when it changes, read by Claude for drops/events."""
import hashlib
import re
from urllib.parse import urlparse

from common import HTTP, build_item, html_to_text, seen_only, stable_id
from extract import extract_page

SHOPIFY_PAGE_SIZE = 50
FIRST_RUN_PRODUCT_LIMIT = 20  # don't flood the dashboard with a shop's whole back catalogue
# Only big general pages get keyword-filtered; a small shop homepage is read whole because its
# product names rarely say "vintage" (e.g. kooloomodern.com: 6k chars, zero keyword hits).
FILTER_ABOVE_CHARS = 15_000
CONTEXT_LINES = 4
# English, Japanese (古着 = used clothing, 蚤の市/フリマ = flea market, 骨董 = antiques) and Thai (ตลาดนัด = market, วินเทจ = vintage).
RELEVANT = re.compile(
    r"vintage|flea|thrift|second[- ]?hand|pre[- ]?loved|retro|antique|pop[- ]?up|bazaar|swap|"
    r"market|archive|drop|restock|new arrival|古着|ヴィンテージ|ビンテージ|蚤の市|フリマ|骨董|"
    r"ตลาดนัด|วินเทจ|มือสอง", re.I)


def _shop_base(url: str) -> str:
    u = urlparse(url if "://" in url else f"https://{url}")
    return f"{u.scheme}://{u.netloc}"


def _shopify_products(base: str, path: str) -> list | None:
    """Returns products if the site is a Shopify store, None if it definitely isn't (404 or non-JSON page).
    Any other failure (e.g. 429/403 to GitHub's servers) raises, so one blocked run can't mislabel a shop.
    A collection URL narrows the feed, e.g. shop.com/collections/new-in -> shop.com/collections/new-in/products.json."""
    feed = f"{base}{path.rstrip('/')}/products.json" if "/collections/" in path else f"{base}/products.json"
    r = HTTP.get(feed, params={"limit": SHOPIFY_PAGE_SIZE}, timeout=20)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    try:
        return r.json().get("products")
    except ValueError:  # HTML page -> not Shopify
        return None


def _from_shopify(source: dict, base: str, products: list, seen: set, first_run: bool) -> list[dict]:
    products = sorted(products, key=lambda p: p.get("published_at") or "", reverse=True)
    items = []
    for n, p in enumerate(products):
        item_id = stable_id("shopify", base, str(p["id"]))
        if item_id in seen:
            continue
        if first_run and n >= FIRST_RUN_PRODUCT_LIMIT:
            items.append(seen_only(item_id))
            continue
        variant = (p.get("variants") or [{}])[0]
        image = (p.get("images") or [{}])[0].get("src", "")
        sold_out = not any(v.get("available", True) for v in p.get("variants") or [{}])
        items.append(build_item(
            item_id, source, f"{base}/products/{p['handle']}",
            snapshot=f"{p['title']}\n{html_to_text(p.get('body_html') or '')}",
            fields={"kind": "drop", "title": p["title"] + (" (sold out)" if sold_out else ""),
                    "summary": p.get("product_type") or "", "price": variant.get("price", "")},
            image=image, posted_at=p.get("published_at") or ""))
    return items


def _snapshot_around(text: str, needle: str, radius: int = 700) -> str:
    """Excerpt of the page around the item, so it can be checked against the source.
    e.g. needle "Made By Legacy" -> the ~1.4k chars of page text surrounding that phrase."""
    pos = text.lower().find(needle.lower()[:40]) if needle else -1
    return text[max(0, pos - radius): pos + radius] if pos >= 0 else text[: radius * 2]


def _relevant_text(text: str) -> str:
    """Keep only lines near vintage-related keywords, so big general listing pages stay cheap
    to extract and ads/timestamps elsewhere on the page don't count as a change.
    e.g. a 90k-char 'things to do' page -> the few k chars around 'flea market', '古着', 'ตลาดนัด'."""
    lines = text.split("\n")
    hits = {i for i, line in enumerate(lines) if RELEVANT.search(line)}
    keep = sorted({j for i in hits for j in range(i - CONTEXT_LINES, i + CONTEXT_LINES + 1)
                   if 0 <= j < len(lines)})
    return "\n".join(lines[j] for j in keep)


def _from_page(source: dict, url: str, st: dict, seen: set) -> list[dict]:
    r = HTTP.get(url, timeout=30)
    r.raise_for_status()
    text = html_to_text(r.text)
    if len(text) > FILTER_ABOVE_CHARS:
        text = _relevant_text(text)
    if not text:
        print("  no vintage-related text")
        return []
    digest = hashlib.sha1(text.encode()).hexdigest()
    if st.get("page_hash") == digest:
        print("  unchanged")
        return []
    items = []
    for f in extract_page(text, url, source.get("city", "")):
        item_id = stable_id(source["target"], f["title"], f["start_date"])
        if item_id not in seen:
            items.append(build_item(item_id, source, f["url"] or url,
                                    _snapshot_around(text, f["title"]), f))
    st["page_hash"] = digest  # only after a successful read, so a failed extraction is retried next run
    return items


def fetch_website(source: dict, st: dict, seen: set, first_run: bool) -> list[dict]:
    url = source["target"] if "://" in source["target"] else f"https://{source['target']}"
    base = _shop_base(url)
    if st.get("mode") != "page":
        products = _shopify_products(base, urlparse(url).path)
        if products is not None:
            st["mode"] = "shopify"
            return _from_shopify(source, base, products, seen, first_run)
        st["mode"] = "page"  # remember, so we don't probe /products.json every run
    return _from_page(source, url, st, seen)
