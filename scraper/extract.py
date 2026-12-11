"""Claude-powered extraction: turns a social post or a web page into structured drop/event items."""
import base64
import json
import os
from datetime import date

import anthropic

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
# Simple extraction doesn't need deep reasoning; low effort keeps each run to a few cents.
EFFORT = os.environ.get("CLAUDE_EFFORT", "low")
PAGE_TEXT_MAX_CHARS = 60_000  # ~15k tokens; listing pages beyond this are truncated (logged)

_client = None


def _claude():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["drop", "event", "other"]},
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "price": {"type": "string"},
        "city": {"type": "string"},
        "venue": {"type": "string"},
        "start_date": {"type": "string", "description": "YYYY-MM-DD or empty"},
        "end_date": {"type": "string", "description": "YYYY-MM-DD or empty"},
        "url": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["kind", "title", "summary", "price", "city", "venue",
                 "start_date", "end_date", "url", "confidence"],
    "additionalProperties": False,
}

RULES = """You extract vintage-shopping info for a buyer tracking Bangkok, Singapore and Japan.
- kind "drop": new vintage items/stock released or listed for sale (clothing, accessories, furniture, collectibles).
- kind "event": a vintage fair, flea market, pop-up, swap or market with a date.
- kind "other": anything else (memes, reposts, general promos without a date or item).
- Use "" for unknown fields. Never invent dates, prices or venues; only use what the source states.
- Resolve relative dates ("this Sat") against the post date. Dates are YYYY-MM-DD.
- city: the city where the event happens or the shop is based (e.g. "Bangkok", "Singapore", "Tokyo", "Osaka").
- confidence "low" when key facts come from guessing or blurry flyer text."""


def _ask(content: list, schema: dict) -> dict | None:
    response = _claude().beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",   # if a safety classifier declines, the API retries on a fallback model
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
        system=RULES,
        messages=[{"role": "user", "content": content}],
    )
    if response.stop_reason in ("refusal", "max_tokens"):
        print(f"  ! extraction stopped: {response.stop_reason}")
        return None
    return json.loads(next(b.text for b in response.content if b.type == "text"))


def extract_post(caption: str, posted_on: str, city_hint: str, image_bytes: bytes | None) -> dict | None:
    """Classify one social post (caption + flyer image) into a single item."""
    content = []
    if image_bytes:
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg",
            "data": base64.b64encode(image_bytes).decode()}})
    content.append({"type": "text", "text": (
        f"Post date: {posted_on}\nAccount's usual city: {city_hint or 'unknown'}\n"
        f"Caption:\n{caption or '(no caption)'}\n\n"
        "Read the caption and any flyer text in the image. Return one item; leave url empty.")})
    return _ask(content, ITEM_SCHEMA)


def extract_page(page_text: str, page_url: str, city_hint: str) -> list[dict]:
    """Pull every vintage drop/event listed on a web page."""
    if len(page_text) > PAGE_TEXT_MAX_CHARS:
        print(f"  ! page text {len(page_text)} chars, truncated to {PAGE_TEXT_MAX_CHARS}")
        page_text = page_text[:PAGE_TEXT_MAX_CHARS]
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": ITEM_SCHEMA}},
              "required": ["items"], "additionalProperties": False}
    result = _ask([{"type": "text", "text": (
        f"Today: {date.today().isoformat()}\nPage: {page_url}\nDefault city: {city_hint or 'unknown'}\n\n"
        "List every vintage drop or upcoming/ongoing event on this page. If the page is a shop the buyer follows, "
        "its listed products count as drops even if not labelled vintage. Skip past events and kind 'other'. "
        "Set url to the item's own link (absolute) when the page gives one, else the page URL.\n\n"
        f"PAGE TEXT:\n{page_text}")}], schema)
    return [i for i in (result or {}).get("items", []) if i["kind"] != "other"]
