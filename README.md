# Vintage radar

Tracks vintage drops and fairs/flea markets/pop-ups (Bangkok, Singapore, Japan) from websites and Instagram,
refreshes every 4 hours, shows everything on one dashboard (GitHub Pages) and pings Telegram.
Telegram gets drops only (`ALERT_KINDS` in `scraper/notify.py`); events are on the dashboard.
If a login stops working (Instagram, or Claude on the Mac/GitHub), Telegram also gets a prompt to paste into
Claude Code to fix it (`PROBLEM_FIXES` in `scraper/notify.py`), once a day until it works again.

```
docs/sources.json ─┬─► run.py --only website   (GitHub Actions, every 4h) ──► docs/data/items.json ───────────┬─► docs/index.html
                   │     Shopify /products.json, else page diff + Claude extraction                         │   (dashboard)
                   └─► run.py --only instagram (your Mac, every 40 min)    ──► docs/data/items-instagram.json ─┘
                         instaloader (burner) + Claude reads caption & flyer image         both runs ──► Telegram alerts
```

Instagram runs on the Mac because Instagram logs the account out when it's used from GitHub's servers. Each half
keeps its own files (`scraper/common.py` `SCOPE_FILES`), so their commits never conflict.

Each item keeps the exact source link, when it was captured and a snapshot of what the source said. Use
**Verify** on the dashboard to compare that snapshot with the live post. The first run of a new source only sets a
baseline: those items appear on the dashboard but don't trigger alerts.

## Setup (about 15 minutes)

1. **Repo.** Create a GitHub repo (public, because GitHub Pages on private repos needs a paid plan) and push this folder:
   `git init && git add . && git commit -m init && git branch -M main && git remote add origin <url> && git push -u origin main`
2. **Pages.** Go to Settings → Pages → Deploy from a branch → `main` / `/docs`. The dashboard will be at `https://<you>.github.io/<repo>/`.
3. **Secrets.** Go to Settings → Secrets and variables → Actions and add:
   | Secret | How to get it |
   |---|---|
   | `CLAUDE_CODE_OAUTH_TOKEN` | Run `claude setup-token` (uses your Claude Pro/Max subscription; valid 1 year). An API key also works: store it as `ANTHROPIC_API_KEY` and pass that in the workflow instead |
   | `TELEGRAM_BOT_TOKEN` | Message @BotFather on Telegram, send `/newbot`, and copy the token |
   | `TELEGRAM_CHAT_ID` | Send your bot any message, open `https://api.telegram.org/bot<TOKEN>/getUpdates`, and copy `chat.id` |
4. **Dashboard editing.** Create a fine-grained token at github.com/settings/personal-access-tokens, limited to this repo
   only, with *Contents: Read & write* and *Actions: Read & write*. Paste it into the dashboard's Settings tab.
   The token is stored only in that browser.
5. **First run.** Go to Actions → refresh → Run workflow, or press **Refresh now** on the dashboard.
6. **Instagram (on the Mac).** Make the burner the active account on instagram.com in Chrome, quit Chrome, send your
   bot a message, copy the bot token, then run `zsh scripts/install_instagram_mac.sh <burner>`. It keeps its own copy of
   the repo in `~/.vintage-radar`, private settings in `~/.config/vintage-radar/env`, and a launchd job that runs
   every 40 min while the Mac is awake (log: `~/Library/Logs/vintage-radar-instagram.log`). Re-run it to refresh the login.
7. **Telegram chat (on the Mac, installed with step 6).** Anything you send the bot goes to Claude Code in
   `~/.vintage-radar` and the reply comes back, e.g. "why no alerts today?" or "hide Kooloo and commit". One ongoing
   conversation; send `/new` to start over. Only your chat is answered. Claude may edit the repo, use git and start
   GitHub syncing is done for it; its shell is sandboxed and it can't read your private settings or Instagram login (`scraper/telegram_chat.py`; log:
   `~/Library/Logs/vintage-radar-chat.log`). Answers only while the Mac is awake; messages sent while it sleeps are
   answered when it wakes (within 24h). After changing a Mac job, run `zsh scripts/install_mac_jobs.sh`.
   To stop it: `launchctl bootout gui/$(id -u)/com.vintage-radar.instagram`.

## Managing sources

Use Dashboard → **Sources** to add or delete a source, turn it on or off, and turn alerts on or off per source.
Changes are committed to `docs/sources.json`, which is the single list that both the scraper and the dashboard read.

- **Website:** any URL. Shopify shops are detected automatically and every new product is tracked. Use a collection URL
  such as `shop.com/collections/new-arrivals` to narrow it down. Other pages are re-read only when their vintage-related text changes.
- **Instagram:** an `@handle` or a profile URL.

## Notes

- **Instagram risk.** Only the burner account can get rate-limited or banned. Each run visits 1 profile (the least recently checked; 36 a day), reads at most 6 posts per
  profile with pauses in between, and stops all Instagram fetching at the first block. If the Sources tab shows "Instagram blocked",
  log in to the burner again in Chrome and re-run `scripts/install_instagram_mac.sh`.
- **Usage.** Extraction runs Claude Code (`claude -p`) with `claude-opus-5-5` at low effort, about one call per new Instagram post
  or changed web page, counted against your Claude subscription's usage limits (the Mac job uses your local Claude Code login). If runs start hitting those limits, set the
  `CLAUDE_MODEL` env var in the workflow to `claude-haiku-5-5`. The token from `claude setup-token` expires after a year.
- **Filters** (`scraper/common.py` `filtered_out`). These are dropped: drops over `MAX_DROP_PRICE` (S$500, converted at daily ECB
  rates), events outside `EVENT_COUNTRIES` (Thailand, Singapore, Japan), "drops" that are classes, workshops or gift
  cards, anything matching `UNWANTED_WORDS` (e.g. T-shirts), and sold-out items (also removed later if they sell out after being shown). Switching off or deleting a source removes its items from the dashboard.
- **Retention.** Drops stay for 30 days after the shop or account posted them (`MAX_AGE_DAYS`). Events stay until
  7 days after they end (`scraper/common.py` `expired`).
- **Local run:** `python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python scraper/run.py`
  (set the same environment variables). Preview the dashboard with `python -m http.server -d docs`.
