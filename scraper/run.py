"""One refresh: fetch every enabled source, store new items, prune old ones, send alerts.
Usage: python scraper/run.py [--only instagram|website]   (no flag = both, one after the other)
GitHub Actions runs `--only website`; the Mac runs `--only instagram` (see scripts/instagram_mac.sh)."""
import argparse
from datetime import datetime, timedelta, timezone

from common import (BUDGET_CURRENCY, IMG_DIR, budget_price, SCOPE_FILES, SOURCES_PATH, items_path,
                    filtered_out, load_json, now_iso, save_json, source_key, state_path)
import extract
from extract import ClaudeLoginError
from fetch_instagram import (MIN_RECHECK_HOURS, PROFILES_PER_RUN, InstagramBlocked, fetch_instagram,
                             is_rate_limit, login_is_dead, make_loader, pause_reason, start_cooldown)
from fetch_website import fetch_website
from notify import ALERT_KINDS, report_problems, send_alerts

SEEN_RETENTION_DAYS = 180  # remember handled post/product IDs this long so they never re-alert


def _prune(items: list[dict], state: dict, scope: str, live_targets: set) -> list[dict]:
    """live_targets: targets of enabled sources; items from switched-off or deleted sources leave the dashboard."""
    kept = [i for i in items if i["source"]["target"] in live_targets and not filtered_out(i)]
    # Thumbnails are shared by all scopes, so only delete images no scope's items still use.
    others = [i for other in SCOPE_FILES if other != scope for i in load_json(items_path(other), {"items": []})["items"]]
    live_images = {i["image"].split("/")[-1] for i in kept + others if i["image"].startswith("img/")}
    for f in IMG_DIR.glob("*.jpg"):
        if f.name not in live_images:
            f.unlink()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SEEN_RETENTION_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    return kept


def run_scope(scope: str) -> None:
    all_sources = [s for s in load_json(SOURCES_PATH, {"sources": []})["sources"] if s["type"] == scope]
    sources = [s for s in all_sources if s.get("enabled", True)]
    enabled_targets = {s["target"] for s in sources}  # before `sources` narrows to this run's due profiles
    store = load_json(items_path(scope), {"items": [], "source_status": {}})
    state = load_json(state_path(scope), {"seen": {}, "sources": {}})
    # Drop bookkeeping for deleted sources (and other scopes' leftovers) so the dashboard shows no stale status.
    keys = {source_key(s) for s in all_sources}
    state["sources"] = {k: v for k, v in state["sources"].items() if k in keys}
    last_ok = lambda s: state["sources"].get(source_key(s), {}).get("last_ok") or ""
    recheck_before = (datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=MIN_RECHECK_HOURS)).isoformat()
    profiles = [s for s in sources if s["type"] == "instagram"]
    due = sorted((s for s in profiles if last_ok(s) < recheck_before), key=last_ok)  # never checked ("") sorts first
    paused = pause_reason(state) if profiles else None
    instagram = [] if paused else due[:PROFILES_PER_RUN]
    if profiles:
        print(f"Instagram: {len(due)} of {len(profiles)} profiles due, checking {len(instagram)}"
              + (f" ({paused})" if paused else ""))
    sources = [s for s in sources if s["type"] != "instagram"] + instagram
    if not sources:  # e.g. every Instagram profile was checked < MIN_RECHECK_HOURS ago: no requests, no commit
        print(f"Done ({scope}): nothing due")
        return
    seen = set(state["seen"])
    loader, ig_blocked = None, False
    to_alert = []
    claude_problem = "claude_login_mac" if scope == "instagram" else "claude_login_github"  # where claude runs
    problems, cleared = set(), set()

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
                    problems |= {"instagram_login"} if login_is_dead(None) else set()
                    continue
                found = fetch_instagram(loader, source, seen, first_run)
                cleared.add("instagram_login")
                state.pop("ig_pause", None)  # a clean check resets the cooldown ladder
            else:
                found = fetch_website(source, st, seen, first_run)
            st.update(last_ok=now_iso(), last_error=None, fail_count=0)
        except ClaudeLoginError as e:  # every later source would fail the same way
            st["last_error"] = str(e)
            st["fail_count"] = st.get("fail_count", 0) + 1
            problems.add(claude_problem)
            print(f"  ! {e} - stopping this run")
            break
        except InstagramBlocked as e:
            ig_blocked = True
            start_cooldown(state)
            if not is_rate_limit(e) and login_is_dead(loader):  # no extra request while rate-limited
                problems.add("instagram_login")
            st["last_error"] = f"Instagram blocked/rate-limited: {e}"
            st["fail_count"] = st.get("fail_count", 0) + 1
            print(f"  ! {st['last_error']} - skipping remaining Instagram sources this run")
            continue
        except Exception as e:  # one broken source must not stop the others
            st["last_error"] = f"{type(e).__name__}: {e}"[:300]
            st["fail_count"] = st.get("fail_count", 0) + 1  # failed runs in a row; the dashboard warns at 3
            print(f"  ! {st['last_error']}")
            continue

        for item in found:
            state["seen"][item["id"]] = item["captured_at"]
            seen.add(item["id"])
            if item["kind"] == "other" or filtered_out(item):  # recorded as seen, so it never comes back
                continue
            store["items"].append(item)
            if not first_run and source.get("alert", True) and item["kind"] in ALERT_KINDS:
                to_alert.append(item)
        dropped = sum(map(filtered_out, found))
        print(f"  {len([i for i in found if i['kind'] != 'other']) - dropped} new"
              + (f", {dropped} filtered out (over budget, out of area or not an item)" if dropped else ""))

    sold_out = {i for st in state["sources"].values() for i in st.get("sold_out", [])}  # sold since they were shown
    store["items"] = [i for i in store["items"] if i["id"] not in sold_out]
    store["items"] = sorted(_prune(store["items"], state, scope, enabled_targets), key=lambda i: i["captured_at"], reverse=True)
    for item in store["items"]:  # refreshed each run at today's rate; the dashboard sorts and shows "≈ S$" by it
        item["price_compare"] = budget_price(item)
    store["compare_currency"] = BUDGET_CURRENCY
    store["source_status"] = {k: {f: v.get(f) for f in ("last_ok", "last_error", "fail_count", "mode")}
                              for k, v in state["sources"].items()}
    store["updated_at"] = now_iso()
    save_json(items_path(scope), store)
    if extract.calls_ok:
        cleared.add(claude_problem)
    report_problems(state, problems, cleared)
    save_json(state_path(scope), state)
    send_alerts(to_alert)
    print(f"Done ({scope}): {len(to_alert)} alerts, {len(store['items'])} items on dashboard")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=list(SCOPE_FILES))
    only = parser.parse_args().only
    for scope in [only] if only else SCOPE_FILES:
        run_scope(scope)
