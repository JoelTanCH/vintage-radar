"""Instagram sources via instaloader, logged in as a burner account.
Deliberately slow and shallow: few posts per profile, pauses between profiles,
and the whole Instagram pass stops at the first sign of rate-limiting to protect the account."""
import base64
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import instaloader

from common import HTTP, build_item, save_thumbnail, seen_only, stable_id
from extract import extract_post

# Each run checks only the N least-recently-checked profiles, to keep the burner under the radar.
# e.g. 32 profiles, 6 per run, a run every 4h -> each profile checked about every 21h (~36 profile visits a day).
PROFILES_PER_RUN = 6
POSTS_PER_PROFILE = 6
FIRST_RUN_POSTS = 3
MAX_POST_AGE_DAYS = 21
PAUSE_BETWEEN_PROFILES_S = (8, 20)


class InstagramBlocked(Exception):
    pass


def make_loader() -> instaloader.Instaloader | None:
    """Logs in from a saved session. Env: IG_USERNAME + IG_SESSION_B64 (base64 of the
    instaloader session file, see README). Returns None when not configured."""
    username, session_b64 = os.environ.get("IG_USERNAME"), os.environ.get("IG_SESSION_B64")
    if not (username and session_b64):
        print("Instagram not configured (IG_USERNAME / IG_SESSION_B64 missing) - skipping")
        return None
    session_file = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"ig-session-{username}"
    session_file.write_bytes(base64.b64decode(session_b64))
    loader = instaloader.Instaloader(quiet=True, download_pictures=False, download_videos=False,
                                     save_metadata=False, max_connection_attempts=1)
    loader.load_session_from_file(username, str(session_file))
    return loader


def fetch_instagram(loader: instaloader.Instaloader, source: dict, seen: set, first_run: bool) -> list[dict]:
    handle = source["target"].lstrip("@").strip("/").split("/")[-1]
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_POST_AGE_DAYS)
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
