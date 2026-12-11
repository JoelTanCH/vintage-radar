"""Telegram alerts for newly found items. Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DASHBOARD_URL."""
import os
from html import escape

from common import HTTP

MAX_ALERTS_PER_RUN = 20  # beyond this, one summary message pointing to the dashboard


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
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat_id) or not items:
        return
    messages = [_format(i) for i in items[:MAX_ALERTS_PER_RUN]]
    if len(items) > MAX_ALERTS_PER_RUN:
        messages.append(f"…and {len(items) - MAX_ALERTS_PER_RUN} more. {os.environ.get('DASHBOARD_URL', '')}")
    for text in messages:
        # The token is part of the URL, and Actions logs are public on a public repo: never let
        # a traceback or exception message (which would include the URL) reach the log.
        try:
            r = HTTP.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                          json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            if not r.ok:
                print(f"  ! telegram: HTTP {r.status_code} {r.json().get('description', '')[:200]}")
        except Exception as e:
            print(f"  ! telegram: {type(e).__name__}")
