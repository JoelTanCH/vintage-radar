"""Instagram sources via instaloader, logged in as a burner account.
Deliberately slow and shallow: few posts per profile, pauses between profiles,
and the whole Instagram pass stops at the first sign of rate-limiting to protect the account."""
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import instaloader

from common import HTTP, MAX_AGE_DAYS, build_item, save_thumbnail, seen_only, stable_id
from extract import extract_post

# Pacing that holds as profiles are added/removed. The daily visit budget is fixed (that's what Instagram notices);
# profiles are checked round-robin, least recently checked first, and never more often than MIN_RECHECK_HOURS.
# With a run every 40 min (the Mac job, scripts/install_instagram_mac.sh) the budget is 36 visits a day, so:
#   10 profiles -> each checked every 12h (most runs find nothing due and make no Instagram request)
#   32 profiles -> each checked about every 21h;  72 profiles -> about every 2 days
PROFILES_PER_RUN = 1
MIN_RECHECK_HOURS = 12
POSTS_PER_PROFILE = 6
FIRST_RUN_POSTS = 3
PAUSE_BETWEEN_PROFILES_S = (8, 20)


class InstagramBlocked(Exception):
    pass


def make_loader() -> instaloader.Instaloader | None:
    """Logs in with instaloader's saved session for IG_USERNAME (e.g. ~/.config/instaloader/session-kept_objects,
    made by scripts/ig_login_from_chrome.py). Returns None when not configured."""
    username = os.environ.get("IG_USERNAME")
    session_file = instaloader.instaloader.get_default_session_filename(username or "")
    if not (username and Path(session_file).exists()):
        print(f"Instagram not configured (IG_USERNAME unset or no session at {session_file}) - skipping")
        return None
    loader = instaloader.Instaloader(quiet=True, download_pictures=False, download_videos=False,
                                     save_metadata=False, max_connection_attempts=1)
    loader.load_session_from_file(username, session_file)
    return loader


def login_is_dead(loader: instaloader.Instaloader | None) -> bool:
    """After a block: one request to ask Instagram who we are. None = logged out; errors = can't tell (e.g. 429)."""
    if loader is None:
        return bool(os.environ.get("IG_USERNAME"))  # configured, but the session file is missing
    try:
        return loader.test_login() is None
    except Exception:
        return False


def fetch_instagram(loader: instaloader.Instaloader, source: dict, seen: set, first_run: bool) -> list[dict]:
    handle = source["target"].lstrip("@").strip("/").split("/")[-1]
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)  # older posts would be expired() anyway
    items = []
    try:
        profile = instaloader.Profile.from_username(loader.context, handle)
        for n, post in enumerate(profile.get_posts()):
            if n >= POSTS_PER_PROFILE:
                break
            posted = post.date_utc.replace(tzinfo=timezone.utc)
            item_id = stable_id("instagram", post.shortcode)
            if item_id in seen or (posted < cutoff and not post.is_pinned):
                continue
            if first_run and n >= FIRST_RUN_POSTS:  # record older posts without paying to read them
                items.append(seen_only(item_id))
                continue
            image_bytes = HTTP.get(post.url, timeout=30).content
            fields = extract_post(post.caption or "", posted.date().isoformat(), source.get("city", ""), image_bytes)
            if not fields:
                continue
            image = save_thumbnail(image_bytes, item_id) if fields["kind"] != "other" else ""
            items.append(build_item(item_id, source, f"https://www.instagram.com/p/{post.shortcode}/",
                                    post.caption or "", fields, image=image, posted_at=posted.isoformat()))
    except instaloader.exceptions.ProfileNotExistsException:
        print(f"  ! @{handle} not found")
    except (instaloader.exceptions.LoginRequiredException, instaloader.exceptions.AbortDownloadException,
            instaloader.exceptions.ConnectionException) as e:
        raise InstagramBlocked(str(e)) from e
    time.sleep(random.uniform(*PAUSE_BETWEEN_PROFILES_S))
    return items
