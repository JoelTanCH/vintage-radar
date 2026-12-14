"""Claude-powered extraction: turns a social post or a web page into structured drop/event items.
Runs the Claude Code CLI (`claude -p`) so it can authenticate with a Claude subscription
(CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`) as well as an API key (ANTHROPIC_API_KEY)."""
import json
import os
import re
import subprocess
import tempfile
from datetime import date
from pathlib import Path

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
# Simple extraction doesn't need deep reasoning; low effort keeps each run light on usage.
EFFORT = os.environ.get("CLAUDE_EFFORT", "low")
PAGE_TEXT_MAX_CHARS = 60_000  # ~15k tokens; listing pages beyond this are truncated (logged)
# Turns: optional Read of the flyer image, then the StructuredOutput answer (+1 retry if it fails validation).
MAX_TURNS = 4
CLI_TIMEOUT_S = 300


ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["drop", "event", "other"]},
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "price": {"type": "string"},
        "price_value": {"type": "number", "description": "numeric amount of price, 0 if none"},
        "price_currency": {"type": "string", "description": "ISO 4217 code, e.g. SGD, THB, JPY; empty if none"},
        "city": {"type": "string"},
        "country": {"type": "string", "description": "ISO 3166-1 alpha-2, e.g. SG, TH, JP; empty if unknown"},
        "venue": {"type": "string"},
        "start_date": {"type": "string", "description": "YYYY-MM-DD or empty"},
        "end_date": {"type": "string", "description": "YYYY-MM-DD or empty"},
        "url": {"type": "string"},
        "image_url": {"type": "string", "description": "the item's own photo from the page text, else empty"},
        "sold_out": {"type": "boolean", "description": "true if marked sold, sold out or reserved"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["kind", "title", "summary", "price", "price_value", "price_currency", "city", "country", "venue",
                 "start_date", "end_date", "url", "image_url", "sold_out", "confidence"],
    "additionalProperties": False,
}

RULES = """You extract vintage-shopping info for a buyer tracking Bangkok, Singapore and Japan.
- kind "drop": new vintage items/stock released or listed for sale (clothing, accessories, furniture, collectibles).
  Classes, workshops, camps, gift cards and other services are kind "other".
- kind "event": a vintage fair, flea market, pop-up, swap or market with a date.
- kind "other": anything else (memes, reposts, general promos without a date or item).
- Use "" for unknown fields. Never invent dates, prices or venues; only use what the source states.
- Resolve relative dates ("this Sat") against the post date. Dates are YYYY-MM-DD.
- city: the city where the event happens or the shop is based (e.g. "Bangkok", "Singapore", "Tokyo", "Osaka").
- country: ISO alpha-2 code of that place (e.g. Bangkok -> TH, Osaka -> JP, Saint-Ouen -> FR).
- price_value/price_currency: the price as a number and ISO code, e.g. "990,00 €" -> 990, "EUR". For a bare "$",
  infer the currency from the shop's country/domain (e.g. a .sg shop -> SGD, .com.au -> AUD).
- confidence "low" when key facts come from guessing or blurry flyer text."""


class ClaudeLoginError(RuntimeError):
    """The claude CLI isn't signed in or its token expired, e.g. "Invalid API key · Please run /login"."""


CLAUDE_LOGIN_PROBLEM = re.compile(r"/login|invalid api key|invalid bearer|oauth token|authenticat|not logged in", re.I)
calls_ok = 0  # successful extractions this run; one proves the Claude login works


def _ask(prompt: str, schema: dict, image_bytes: bytes | None = None) -> dict | None:
    """One `claude -p` call returning schema-validated JSON. Runs in an empty temp dir so the only
    file Claude can see is the flyer image (if any), e.g. <tmp>/flyer.jpg read via the Read tool."""
    with tempfile.TemporaryDirectory() as workdir:
        if image_bytes:
            Path(workdir, "flyer.jpg").write_bytes(image_bytes)
            prompt = "First Read the image file flyer.jpg (the post's photo/flyer).\n\n" + prompt
        proc = subprocess.run(
            ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
             "--system-prompt", RULES, "--model", MODEL, "--effort", EFFORT,
             "--tools", "Read" if image_bytes else "", "--allowedTools", "Read",
             "--max-turns", str(MAX_TURNS), "--no-session-persistence"],
            input=prompt, capture_output=True, text=True, cwd=workdir, timeout=CLI_TIMEOUT_S)
    global calls_ok
    if CLAUDE_LOGIN_PROBLEM.search(f"{proc.stdout[-500:]} {proc.stderr[-500:]}") and proc.returncode != 0:
        raise ClaudeLoginError(f"claude CLI not signed in (exit {proc.returncode})")
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError(f"claude CLI failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-300:]}")
    if result.get("is_error") or not result.get("structured_output"):
        # Auth/usage-limit problems fail the whole source (retried next run); anything else just skips this item.
        msg = f"{result.get('subtype')}: {str(result.get('result', ''))[:300]}"
        if proc.returncode != 0:
            raise RuntimeError(f"claude CLI error - {msg}")
        print(f"  ! extraction gave no result ({msg})")
        return None
    calls_ok += 1
    return result["structured_output"]


def extract_post(caption: str, posted_on: str, city_hint: str, image_bytes: bytes | None) -> dict | None:
    """Classify one social post (caption + flyer image) into a single item."""
    return _ask(
        f"Post date: {posted_on}\nAccount's usual city: {city_hint or 'unknown'}\n"
        f"Caption:\n{caption or '(no caption)'}\n\n"
        "Read the caption and any flyer text in the image. Return one item; leave url empty.",
        ITEM_SCHEMA, image_bytes)


def extract_page(page_text: str, page_url: str, city_hint: str) -> list[dict]:
    """Pull every vintage drop/event listed on a web page."""
    if len(page_text) > PAGE_TEXT_MAX_CHARS:
        print(f"  ! page text {len(page_text)} chars, truncated to {PAGE_TEXT_MAX_CHARS}")
        page_text = page_text[:PAGE_TEXT_MAX_CHARS]
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": ITEM_SCHEMA}},
              "required": ["items"], "additionalProperties": False}
    result = _ask((
        f"Today: {date.today().isoformat()}\nPage: {page_url}\nDefault city: {city_hint or 'unknown'}\n\n"
        "List every vintage drop or upcoming/ongoing event on this page. If the page is a shop the buyer follows, "
        "its listed products count as drops even if not labelled vintage. Skip past events and kind 'other'. "
        "Set url to the item's own link (absolute) when the page gives one, else the page URL. "
        "Set image_url to the [image ...] that shows this item (not logos or banners), else empty.\n\n"
        f"PAGE TEXT:\n{page_text}"), schema)
    return [i for i in (result or {}).get("items", []) if i["kind"] != "other"]
