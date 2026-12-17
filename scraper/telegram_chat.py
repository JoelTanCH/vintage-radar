"""Chat with Claude Code about vintage radar from Telegram. Mac only, kept running by launchd
(scripts/install_mac_jobs.sh). Log: ~/Library/Logs/vintage-radar-chat.log

Each text message from your chat (TELEGRAM_CHAT_ID) goes to `claude -p` in the Mac's clone of the repo, continuing
one conversation, and the reply comes back, e.g. "why no alerts today?" or "hide Kooloo and commit". /new starts a
fresh conversation. Messages from anyone else are ignored."""
import json
import os
import subprocess
import threading
import time
from html import escape
from pathlib import Path

from common import HTTP
from extract import CLAUDE_LOGIN_PROBLEM
from notify import _telegram, send_message

STATE_FILE = Path.home() / ".config/vintage-radar/chat.json"   # {"offset": 123, "session": "<uuid>"}, not in the repo
REPLY_MAX = 4000            # Telegram's limit is 4096 characters a message
CLAUDE_TIMEOUT_S = 20 * 60
SEND_TRIES, SEND_RETRY_S = 20, 30   # keep trying to deliver a reply for ~10 min, e.g. while Wi-Fi reconnects after sleep
REPO = Path(__file__).parent.parent
# Nobody is there to approve tool use, so anything not allowed here is refused. Claude may edit the repo and commit;
# its shell is sandboxed and can't read the private settings or the Instagram login. GitHub pull/push happen here,
# outside Claude: pull before each message, push any commits Claude made after it.
SECRET_DIRS = ["~/.config/vintage-radar", "~/.config/instaloader"]
CLAUDE_SETTINGS = json.dumps({
    "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False, "allowUnsandboxedCommands": False,
                "filesystem": {"denyRead": SECRET_DIRS}},
    "permissions": {"deny": [f"Read({d}/**)" for d in SECRET_DIRS]}})
# Commits are signed with the owner's SSH key, which the sandbox hides from Claude: Claude commits unsigned, and
# _push_new_commits signs before anything leaves the Mac.
UNSIGNED_COMMITS = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false"}
# Only `commit -m`: e.g. `commit -F <file>` could copy a private file into a public commit message.
ALLOWED_TOOLS = ["Read(~/Library/Logs/vintage-radar-*)", "WebFetch", "WebSearch",
                 "Bash(git add *)", "Bash(git commit -m *)"]
RULES = f"""You are answering the owner's Telegram messages about vintage radar: this directory is the Mac's clone of
the public GitHub repo {os.environ.get("GITHUB_REPOSITORY", "JoelTanCH/vintage-radar")} (dashboard:
{os.environ.get("DASHBOARD_URL", "")}). README.md explains how it works.
- Replies are read on a phone: short plain text, no tables or headings.
- The repo is pulled before each message. To commit, run `git add <files>` and then `git commit -m "..."`
  as two separate commands (other forms are refused); the push to GitHub happens automatically after your reply. You can't reach GitHub yourself, e.g. for run logs use data/state.json
  (each source's last_error) and docs/data/items.json (updated_at).
- The repo is public: never commit or print tokens or other secrets.
- Never contact Instagram (it could get the account blocked).
- Mac Instagram job log: ~/Library/Logs/vintage-radar-instagram.log."""


def main() -> None:
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    print("Listening for Telegram messages", flush=True)
    while True:
        for update in _new_updates(state.get("offset", 0)):
            state["offset"] = update["update_id"] + 1
            STATE_FILE.write_text(json.dumps(state))  # before answering: a crash mid-answer mustn't replay the message
            message = update.get("message") or {}
            text = (message.get("text") or "").strip()
            if str(message.get("chat", {}).get("id")) != os.environ["TELEGRAM_CHAT_ID"] or not text:
                continue
            if text == "/new":
                state.pop("session", None)
                send_message("Started a fresh conversation.")
            else:
                _git("pull", "-q", "--rebase", "--autostash")
                _reply(_ask_claude(text, state) + _push_new_commits())
            STATE_FILE.write_text(json.dumps(state))


def _new_updates(offset: int) -> list[dict]:
    """Long poll: waits up to 50s for messages. Messages sent while the Mac sleeps arrive when it wakes (Telegram keeps
    them 24h)."""
    try:  # the token is in the URL: log only the error type
        r = HTTP.get(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/getUpdates", timeout=70,
                     params={"offset": offset, "timeout": 50, "allowed_updates": '["message"]'})
        if r.ok:
            return r.json()["result"]
        print(f"! getUpdates: HTTP {r.status_code}", flush=True)
    except Exception as e:
        print(f"! getUpdates: {type(e).__name__}", flush=True)
    time.sleep(30)
    return []


def _ask_claude(text: str, state: dict) -> str:
    """Continues state["session"] (or starts one) and returns Claude's reply."""
    print(f"> {text[:80]}", flush=True)
    typing = threading.Event()
    threading.Thread(target=_show_typing, args=(typing,), daemon=True).start()
    try:
        result = _run_claude(text, state.get("session"))
        if "No conversation found" in str(result.get("result")):  # the session was deleted: start a fresh one
            result = _run_claude(text, None)
    finally:
        typing.set()
    state["session"] = result.get("session_id", state.get("session"))
    return str(result.get("result") or "(no reply)")


def _run_claude(text: str, session: str | None) -> dict:
    try:
        proc = subprocess.run(
            ["claude", "-p", "--output-format", "json", *(["--resume", session] if session else []),
             "--permission-mode", "acceptEdits", "--settings", CLAUDE_SETTINGS, "--append-system-prompt", RULES,
             "--allowedTools", *ALLOWED_TOOLS],
            input=text, capture_output=True, text=True, cwd=REPO, timeout=CLAUDE_TIMEOUT_S,
            env={**os.environ, **UNSIGNED_COMMITS})
    except subprocess.TimeoutExpired:
        return {"is_error": True, "result": f"Gave up after {CLAUDE_TIMEOUT_S // 60} min - try a smaller ask."}
    try:
        return json.loads(proc.stdout)
    except ValueError:
        if CLAUDE_LOGIN_PROBLEM.search(proc.stdout + proc.stderr):
            return {"is_error": True, "result": "Claude on the Mac is signed out: open Claude Code and run /login."}
        return {"is_error": True, "result": f"claude failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-300:]}"}


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=REPO)


def _push_new_commits() -> str:
    """Pushes commits Claude made; returns a note for the reply, e.g. "\n\n(Pushed 1 commit to GitHub.)"."""
    ahead = _git("rev-list", "--count", "@{u}..HEAD").stdout.strip()
    if ahead in ("", "0"):
        return ""
    for _ in range(3):  # the Mac Instagram job or a GitHub run may push in between
        _git("fetch", "-q")
        # --force-rebase re-creates every commit, which signs it if the owner's git is set to sign
        if _git("rebase", "-q", "--autostash", "--force-rebase", "@{u}").returncode != 0:
            _git("rebase", "--abort")
        elif _git("push", "-q").returncode == 0:
            return f"\n\n(Pushed {ahead} commit{'s' * (ahead != '1')} to GitHub.)"
        time.sleep(10)
    return "\n\n(Committed, but the push to GitHub failed - it'll go out with the next Instagram run.)"


def _show_typing(done: threading.Event) -> None:
    while not done.is_set():  # Telegram shows "typing…" for 5s per call
        _telegram("sendChatAction", {"action": "typing"})
        done.wait(4)


def _reply(text: str) -> None:
    for start in range(0, len(text), REPLY_MAX):
        for _ in range(SEND_TRIES):
            if send_message(escape(text[start:start + REPLY_MAX])):
                break
            time.sleep(SEND_RETRY_S)
        else:
            print("! reply not delivered", flush=True)


if __name__ == "__main__":
    main()
