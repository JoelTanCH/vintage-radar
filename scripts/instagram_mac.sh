#!/bin/zsh
# The Instagram half of the refresh, run every 40 min on the Mac by launchd: Instagram logs out GitHub's servers but
# trusts this home connection. Installed by scripts/install_instagram_mac.sh. Log: ~/Library/Logs/vintage-radar-instagram.log
set -eo pipefail
cd "${0:A:h}/.."
set -a; source ~/.config/vintage-radar/env; set +a   # Telegram + Claude + Instagram settings, kept out of the repo
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
echo "=== $(date '+%F %T')"
git pull -q --rebase
.venv/bin/python scraper/run.py --only instagram
git add docs/data docs/img data
git diff --cached --quiet && exit 0
git commit -q -m "instagram refresh $(date -u +%FT%TZ)"
# The GitHub (websites) run may push in between; it never touches the Instagram files, so a rebase is conflict-free.
for attempt in 1 2 3; do git pull -q --rebase && git push -q && exit 0; sleep 30; done
exit 1
