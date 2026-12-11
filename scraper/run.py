"""One refresh: fetch every enabled source, store new items, prune old ones, send alerts.
Usage: python scraper/run.py [--only instagram|website]"""
import argparse
from datetime import date, datetime, timedelta, timezone

from common import (DROP_RETENTION_DAYS, EVENT_GRACE_DAYS, IMG_DIR, ITEMS_PATH, SOURCES_PATH,
                    STATE_PATH, load_json, now_iso, save_json, source_key)
from fetch_instagram import PROFILES_PER_RUN, InstagramBlocked, fetch_instagram, make_loader
from fetch_website import fetch_website
from notify import send_alerts

SEEN_RETENTION_DAYS = 180  # remember handled post/product IDs this long so they never re-alert


def _is_expired(item: dict, today: date) -> bool:
    last_day = item["end_date"] or item["start_date"]
    if item["kind"] == "event" and last_day:
        try:
            return date.fromisoformat(last_day) < today - timedelta(days=EVENT_GRACE_DAYS)
        except ValueError:
            pass
    captured = datetime.fromisoformat(item["captured_at"]).date()
    return captured < today - timedelta(days=DROP_RETENTION_DAYS)


def _prune(items: list[dict], state: dict) -> list[dict]:
    today = date.today()
    kept = [i for i in items if not _is_expired(i, today)]
    live_images = {i["image"].split("/")[-1] for i in kept if i["image"].startswith("img/")}
    for f in IMG_DIR.glob("*.jpg"):
        if f.name not in live_images:
            f.unlink()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SEEN_RETENTION_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    return kept


def main(only: str | None) -> None:
    sources = [s for s in load_json(SOURCES_PATH, {"sources": []})["sources"] if s.get("enabled", True)]
    if only:
        sources = [s for s in sources if s["type"] == only]
    store = load_json(ITEMS_PATH, {"items": [], "source_status": {}})
    state = load_json(STATE_PATH, {"seen": {}, "sources": {}})
    last_ok = lambda s: state["sources"].get(source_key(s), {}).get("last_ok") or ""
    instagram = sorted((s for s in sources if s["type"] == "instagram"), key=last_ok)[:PROFILES_PER_RUN]
    sources = [s for s in sources if s["type"] != "instagram"] + instagram
    seen = set(state["seen"])
    loader, ig_blocked = None, False
    to_alert = []

    for source in sources:
        key = source_key(source)
        st = state["sources"].setdefault(key, {})
        first_run = "last_ok" not in st  # first fetch = baseline: show on dashboard, don't alert
        print(f"[{source['type']}] {source['name']}")
        try:
            if source["type"] == "instagram":
                if ig_blocked:
                    continue
                loader = loader or make_loader()
                if loader is None:
                    ig_blocked = True
                    continue
                found = fetch_instagram(loader, source, seen, first_run)
            else:
                found = fetch_website(source, st, seen, first_run)
            st.update(last_ok=now_iso(), last_error=None)
        except InstagramBlocked as e:
            ig_blocked = True
            st["last_error"] = f"Instagram blocked/rate-limited: {e}"
            print(f"  ! {st['last_error']} - skipping remaining Instagram sources this run")
            continue
        except Exception as e:  # one broken source must not stop the others
            st["last_error"] = f"{type(e).__name__}: {e}"[:300]
            print(f"  ! {st['last_error']}")
            continue

        for item in found:
            state["seen"][item["id"]] = item["captured_at"]
            seen.add(item["id"])
            if item["kind"] == "other":
                continue
            store["items"].append(item)
            if not first_run and source.get("alert", True):
                to_alert.append(item)
        print(f"  {len([i for i in found if i['kind'] != 'other'])} new")

    store["items"] = sorted(_prune(store["items"], state), key=lambda i: i["captured_at"], reverse=True)
    store["source_status"] = {k: {f: v.get(f) for f in ("last_ok", "last_error", "mode")}
                              for k, v in state["sources"].items()}
    store["updated_at"] = now_iso()
    save_json(ITEMS_PATH, store)
    save_json(STATE_PATH, state)
    send_alerts(to_alert)
    print(f"Done: {len(to_alert)} alerts, {len(store['items'])} items on dashboard")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["instagram", "website"])
    main(parser.parse_args().only)
