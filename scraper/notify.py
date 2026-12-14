"""Telegram alerts for newly found items, and for login problems that need you to fix something.
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DASHBOARD_URL."""
import os
from datetime import datetime, timedelta, timezone
from html import escape

from common import HTTP

MAX_ALERTS_PER_RUN = 20  # beyond this, one summary message pointing to the dashboard
PROBLEM_REMINDER_HOURS = 24  # a problem that persists is re-sent once a day, not every run

# Problems only you can fix: (short name, what's wrong, steps), sent to Telegram.
_REPO = os.environ.get("GITHUB_REPOSITORY", "JoelTanCH/vintage-radar")
PROBLEM_FIXES = {
    "instagram_login": (
        "Instagram login",
        "Instagram login (kept_objects) stopped working, so Instagram isn't being checked.",
        "1. In Chrome, log into Instagram as <b>kept_objects</b> (finish any security check it asks for).\n"
        "2. In Terminal on your Mac, run:\n"
        "<code>~/.vintage-radar/.venv/bin/python ~/.vintage-radar/scripts/ig_login_from_chrome.py kept_objects</code>\n"
        "Checking resumes by itself on the next run."),
    "claude_login_mac": (
        "Claude on your Mac",
        "Claude on your Mac is signed out, so Instagram posts can't be read.",
        "Open Claude Code on your Mac and run <code>/login</code>. Checking resumes by itself on the next run."),
    "claude_login_github": (
        "Claude on GitHub",
        "The Claude token used by GitHub expired or was revoked, so websites can't be read.",
        "1. In Terminal on your Mac, run <code>claude setup-token</code> and copy the token it prints.\n"
        f"2. Then run <code>pbpaste | gh secret set CLAUDE_CODE_OAUTH_TOKEN -R {_REPO}</code>\n"
        "Never paste the token into a chat. Checking resumes on the next run (or press Refresh now)."),
}


def _format(item: dict) -> str:
    when = " – ".join(d for d in (item["start_date"], item["end_date"]) if d)
    lines = [
        f"{'🗓 EVENT' if item['kind'] == 'event' else '🆕 DROP'} · {escape(item['source']['name'])}"
        + (f" · {escape(item['city'])}" if item["city"] else ""),
        f"<b>{escape(item['title'])}</b>" + (f" — {escape(item['price'])}" if item["price"] else ""),
    ]
    if when or item["venue"]:
        lines.append(" · ".join(escape(x) for x in (when, item["venue"]) if x))
    if item["confidence"] == "low":
        lines.append("⚠️ low confidence, check the source")
    lines.append(f'<a href="{escape(item["link"])}">Open source</a>')
    return "\n".join(lines)


def send_alerts(items: list[dict]) -> None:
    if not items:
        return
    messages = [_format(i) for i in items[:MAX_ALERTS_PER_RUN]]
    if len(items) > MAX_ALERTS_PER_RUN:
        messages.append(f"…and {len(items) - MAX_ALERTS_PER_RUN} more. {os.environ.get('DASHBOARD_URL', '')}")
    for text in messages:
        send_message(text)


def send_message(text: str) -> bool:
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return False
    # The token is part of the URL, and Actions logs are public on a public repo: never let
    # a traceback or exception message (which would include the URL) reach the log.
    try:
        r = HTTP.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                      json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
        if not r.ok:
            print(f"  ! telegram: HTTP {r.status_code} {r.json().get('description', '')[:200]}")
        return r.ok
    except Exception as e:
        print(f"  ! telegram: {type(e).__name__}")
        return False


def report_problems(state: dict, found: set, cleared: set) -> None:
    """found: PROBLEM_FIXES keys seen this run; cleared: keys this run proved fine (e.g. a post was read).
    state["problems"] remembers when each was last sent, e.g. {"instagram_login": "2026-12-14T06:00:00+00:00"}:
    new -> message with steps; still there after PROBLEM_REMINDER_HOURS -> reminder; cleared -> "working again"."""
    sent = state.setdefault("problems", {})
    remind_before = (datetime.now(timezone.utc) - timedelta(hours=PROBLEM_REMINDER_HOURS)).isoformat()
    for key in found:
        if sent.get(key, "") < remind_before:
            _, problem, steps = PROBLEM_FIXES[key]
            print(f"  ! problem: {key}")
            if send_message(f"⚠️ <b>Vintage radar needs you</b>\n{problem}\n\n<b>To fix:</b>\n{steps}"):
                sent[key] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    for key in cleared - found:
        if sent.pop(key, None):
            send_message(f"✅ Vintage radar: {PROBLEM_FIXES[key][0]} is working again.")
