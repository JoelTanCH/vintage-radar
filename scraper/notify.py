"""Telegram alerts for newly found items, and for login problems that need you to fix something.
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DASHBOARD_URL."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from html import escape

from common import HTTP, IMG_DIR

ALERT_KINDS = {"drop"}  # Telegram gets drops only; events show on the dashboard. Add "event" to be alerted too.
MAX_ALERTS_PER_RUN = 20  # beyond this, one summary message pointing to the dashboard
PROBLEM_REMINDER_HOURS = 24  # a problem that persists is re-sent once a day, not every run

# Problems only you can fix: (short name, what's wrong, prompt to paste into Claude Code on the Mac), sent to Telegram.
# The prompt gives Claude where to look and the rules (secrets stay out of chat, Instagram stays gentle).
_REPO = os.environ.get("GITHUB_REPOSITORY", "JoelTanCH/vintage-radar")
_MAC_JOB = ("The Mac job runs from ~/.vintage-radar (log: ~/Library/Logs/vintage-radar-instagram.log, "
            "settings: ~/.config/vintage-radar/env).")
PROBLEM_FIXES = {
    "instagram_login": (
        "Instagram login",
        "Instagram login (kept_objects) stopped working, so Instagram isn't being checked.",
        f"My vintage-radar Instagram check says the kept_objects login stopped working (project: GitHub {_REPO}). "
        f"{_MAC_JOB} Check the log to confirm it really is a logged-out session, not a network or rate-limit "
        "problem, then help me restore the login (scripts/ig_login_from_chrome.py copies it from Chrome). Keep my "
        "Instagram account safe: no Instagram requests beyond the one needed to verify the fix."),
    "claude_login_mac": (
        "Claude on your Mac",
        "Claude on your Mac is signed out, so Instagram posts can't be read.",
        f"My vintage-radar Mac job says Claude is signed out (project: GitHub {_REPO}). {_MAC_JOB} It runs claude "
        "with the CLAUDE_CONFIG_DIR in that settings file. Confirm from the log, tell me exactly what to run to sign "
        "that config back in, then check it works with a short claude -p test. Never print secrets."),
    "claude_login_github": (
        "Claude on GitHub",
        "The Claude token used by GitHub expired or was revoked, so websites can't be read.",
        f"My vintage-radar GitHub refresh says its Claude token (secret CLAUDE_CODE_OAUTH_TOKEN on {_REPO}) expired "
        "or was revoked. Confirm from the latest refresh run's log, then walk me through replacing it: I run claude "
        "setup-token myself and the token goes from my clipboard straight into gh secret set, never into this chat. "
        "Then start a refresh and check it succeeds."),
}


ALBUM_MAX = 10       # Telegram's limit of photos in one album
CAPTION_MAX = 1024   # Telegram's limit for a photo caption (visible characters)


def _line(n: int, item: dict) -> str:
    """e.g. '2. <a href=...>Teak Sideboard</a> — S$480'"""
    when = " – ".join(d for d in (item["start_date"], item["end_date"]) if d)
    extra = " · ".join(x for x in (when, item["venue"]) if x)
    return (f'{n}. <a href="{escape(item["link"])}">{escape(item["title"][:70])}</a>'
            + (f" — {escape(item['price'])}" if item["price"] else "")
            + (" ⚠️ check source" if item["confidence"] == "low" else "")
            + (f"\n     {escape(extra)}" if extra else ""))


def _shop_messages(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """One message per shop, its photos as an album, numbered in photo order; >10 items -> several messages.
    e.g. [("🆕 <b>Mostly Objects</b> · 3 new\n1. ...\n2. ...", [item1, item2, item3])]"""
    shops: dict[str, list[dict]] = {}
    for item in items:
        shops.setdefault(item["source"]["name"], []).append(item)
    messages = []
    for name, shop_items in shops.items():
        shop_items.sort(key=lambda i: not i["image"])  # pictured first, so list numbers match album order
        parts = [shop_items[n:n + ALBUM_MAX] for n in range(0, len(shop_items), ALBUM_MAX)]
        city = shop_items[0]["city"]
        for p, part in enumerate(parts):
            first = p * ALBUM_MAX
            head = (f"🆕 <b>{escape(name)}</b>" + (f" · {escape(city)}" if city else "") + f" · {len(shop_items)} new"
                    + (f" ({p + 1}/{len(parts)})" if len(parts) > 1 else ""))
            messages.append(("\n".join([head] + [_line(first + n + 1, i) for n, i in enumerate(part)]), part))
    return messages


def send_alerts(items: list[dict]) -> None:
    if not items:
        return
    for text, part in _shop_messages(items[:MAX_ALERTS_PER_RUN]):
        _send_with_photos(text, [i["image"] for i in part if i["image"]])
    if len(items) > MAX_ALERTS_PER_RUN:
        send_message(f"…and {len(items) - MAX_ALERTS_PER_RUN} more. {os.environ.get('DASHBOARD_URL', '')}")


def _send_with_photos(text: str, images: list[str]) -> None:
    """Album (or single photo) with the list as caption. Saved thumbnails ("img/x.jpg") are uploaded, since
    GitHub Pages hasn't published them yet; shop URLs are fetched by Telegram. A failure falls back to text."""
    if not images:
        send_message(text)
        return
    files, media = {}, []
    for n, image in enumerate(images):
        if image.startswith("img/"):
            files[f"photo{n}"] = (f"photo{n}.jpg", (IMG_DIR / image.split("/")[-1]).read_bytes(), "image/jpeg")
            media.append({"type": "photo", "media": f"attach://photo{n}"})
        else:
            media.append({"type": "photo", "media": image})
    fits = len(re.sub(r"<[^>]+>", "", text)) <= CAPTION_MAX
    if fits:
        media[0].update(caption=text, parse_mode="HTML")
    if len(media) == 1:
        photo = media[0]["media"]
        sent = _telegram("sendPhoto", data={"photo": photo, **{k: v for k, v in media[0].items() if k in ("caption", "parse_mode")}},
                         files=files)
    else:
        sent = _telegram("sendMediaGroup", data={"media": json.dumps(media)}, files=files)
    if not (sent and fits):  # photos failed, or the list was too long for a caption: send it as text
        send_message(text)


def send_message(text: str) -> bool:
    return _telegram("sendMessage", data={"text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"})


def _telegram(method: str, data: dict, files: dict | None = None) -> bool:
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return False
    # The token is part of the URL, and Actions logs are public on a public repo: never let
    # a traceback or exception message (which would include the URL) reach the log.
    try:
        r = HTTP.post(f"https://api.telegram.org/bot{token}/{method}", timeout=60,
                      data={"chat_id": chat_id, **data}, files=files or None)
        if not r.ok:
            print(f"  ! telegram {method}: HTTP {r.status_code} {r.json().get('description', '')[:200]}")
        return r.ok
    except Exception as e:
        print(f"  ! telegram {method}: {type(e).__name__}")
        return False


def report_problems(state: dict, found: set, cleared: set) -> None:
    """found: PROBLEM_FIXES keys seen this run; cleared: keys this run proved fine (e.g. a post was read).
    state["problems"] remembers when each was last sent, e.g. {"instagram_login": "2026-12-14T06:00:00+00:00"}:
    new -> message with steps; still there after PROBLEM_REMINDER_HOURS -> reminder; cleared -> "working again"."""
    sent = state.setdefault("problems", {})
    remind_before = (datetime.now(timezone.utc) - timedelta(hours=PROBLEM_REMINDER_HOURS)).isoformat()
    for key in found:
        if sent.get(key, "") < remind_before:
            _, problem, prompt = PROBLEM_FIXES[key]
            print(f"  ! problem: {key}")
            if send_message(f"⚠️ <b>Vintage radar needs you</b>\n{problem}\n\n<b>To fix</b>, paste this into Claude "
                            f"Code on your Mac (new or existing session):\n<pre>{escape(prompt)}</pre>"):
                sent[key] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    for key in cleared - found:
        if sent.pop(key, None):
            send_message(f"✅ Vintage radar: {PROBLEM_FIXES[key][0]} is working again.")
