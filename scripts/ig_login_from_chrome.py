"""Copies the Instagram login from Chrome into an instaloader session file (~/.config/instaloader/session-<user>).
Checks every Chrome profile and only accepts a login whose username is WANTED, so the main account is never saved.
Prints usernames and status only, never cookies."""
import glob
import os
import shutil
import sqlite3
import sys
import tempfile

import browser_cookie3
import instaloader

WANTED = sys.argv[1] if len(sys.argv) > 1 else "kept_objects"
cookie_files = sorted(glob.glob(os.path.expanduser("~/Library/Application Support/Google/Chrome/*/Cookies")))
if not cookie_files:
    sys.exit("No Chrome profiles found.")

def has_instagram_login(cookie_file: str) -> bool:
    """Cookie names are stored unencrypted, so this check needs no Keychain prompt (copy: Chrome locks the DB)."""
    copy = os.path.join(tempfile.mkdtemp(), "Cookies")
    shutil.copy(cookie_file, copy)
    with sqlite3.connect(copy) as db:
        return bool(db.execute("select 1 from cookies where host_key like '%instagram.com' and name='sessionid'").fetchone())


seen = []
for cookie_file in cookie_files:
    profile = cookie_file.split("/")[-2]
    if not has_instagram_login(cookie_file):
        continue
    try:
        cookies = {c.name: c.value for c in browser_cookie3.chrome(cookie_file=cookie_file, domain_name="instagram.com")}
    except Exception as e:
        print(f"{profile}: couldn't read cookies ({type(e).__name__}: {str(e)[:120]})")
        continue
    loader = instaloader.Instaloader(quiet=True)
    loader.context.update_cookies(cookies)
    user = loader.test_login()
    print(f"{profile}: active Instagram account is {user or '(login expired)'}")
    seen.append(user)
    if user == WANTED:
        loader.context.username = user
        loader.save_session_to_file()
        print(f"Saved session for {user}.")
        sys.exit(0)

sys.exit(f"No Chrome profile has {WANTED} as the active Instagram account"
         + (f" (found: {', '.join(u for u in seen if u)})." if any(seen) else ".")
         + f" Switch to {WANTED} on instagram.com in Chrome, quit Chrome (Cmd+Q), and run again.")
