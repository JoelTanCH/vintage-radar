#!/bin/zsh
# The Instagram half of the refresh, run every 40 min on the Mac by launchd: Instagram logs out GitHub's servers but
# trusts this home connection. Installed by scripts/install_instagram_mac.sh. Log: ~/Library/Logs/vintage-radar-instagram.log
set -eo pipefail
cd "${0:A:h}/.."
set -a; source ~/.config/vintage-radar/env; set +a   # Telegram + Claude + Instagram settings, kept out of the repo
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
echo "=== $(date '+%F %T')"
git pull -q --rebase
# Backup for GitHub's unreliable schedule (on 14 Dec it skipped 8 hourly triggers in a row): when the website data
# is 4.5h+ old and no refresh is queued or running, start one, e.g. data from 09:00 -> refresh started at 13:30.
if .venv/bin/python -c 'import datetime as d, json, sys
age = d.datetime.now(d.timezone.utc) - d.datetime.fromisoformat(json.load(open("docs/data/items.json"))["updated_at"])
sys.exit(age.total_seconds() < 4.5 * 3600)' && [[ $(gh run list -w refresh.yml -L 1 --json status -q '.[0].status') == completed ]]; then
  echo "Website data is stale - starting the GitHub refresh"
  gh workflow run refresh.yml || true
fi
.venv/bin/python scraper/run.py --only instagram
git add docs/data docs/img data
git diff --cached --quiet && exit 0
git commit -q -m "instagram refresh $(date -u +%FT%TZ)"
# The GitHub (websites) run may push in between; it never touches the Instagram files, so a rebase is conflict-free.
for attempt in 1 2 3; do git pull -q --rebase && git push -q && exit 0; sleep 30; done
exit 1
