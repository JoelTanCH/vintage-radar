#!/bin/zsh
# One-time setup of the Mac Instagram job (re-run it to refresh the Instagram login or Telegram settings).
# Before running:
#   1. In Chrome, make the Instagram account active on instagram.com, then quit Chrome (Cmd+Q).
#   2. Send your Telegram bot any message.
#   3. Copy the bot token (Telegram: @BotFather -> /mybots -> your bot -> API Token) to the clipboard.
# Usage: zsh scripts/install_instagram_mac.sh [instagram_username]   (default kept_objects)
set -eo pipefail
IG_USER=${1:-kept_objects}
SRC=${0:A:h}/..
RUNNER=~/.vintage-radar          # own clone outside ~/Documents, which macOS blocks for background jobs
ENV_FILE=~/.config/vintage-radar/env
LABEL=com.vintage-radar.instagram
PLIST=~/Library/LaunchAgents/$LABEL.plist
LOG=~/Library/Logs/vintage-radar-instagram.log
RUN_EVERY_S=2400               # 40 min; each run checks PROFILES_PER_RUN profiles (scraper/fetch_instagram.py)

echo "1/5 Telegram"
TOKEN=$(pbpaste | grep -oE '[0-9]{6,}:[A-Za-z0-9_-]{30,}' | head -1 || true)
[[ -n "$TOKEN" ]] || { echo "No Telegram bot token on the clipboard ($(pbpaste | wc -c | tr -d ' ') chars copied)."; exit 1; }
CHAT_ID=$(curl -s "https://api.telegram.org/bot$TOKEN/getUpdates" | python3 -c '
import sys, json
ids = [u["message"]["chat"]["id"] for u in json.load(sys.stdin).get("result", []) if "message" in u]
print(ids[-1] if ids else "")')
[[ -n "$CHAT_ID" ]] || { echo "No recent messages to the bot - send it 'hi' in Telegram, then re-run."; exit 1; }

echo "2/5 Local copy of the repo in $RUNNER"
[[ -d $RUNNER/.git ]] || git clone -q "$(git -C "$SRC" remote get-url origin)" "$RUNNER"
git -C "$RUNNER" pull -q --rebase
git -C "$RUNNER" config user.name "$(git -C "$SRC" config user.name)"
git -C "$RUNNER" config user.email "$(git -C "$SRC" config user.email)"
[[ -x $RUNNER/.venv/bin/python ]] || "$SRC/.venv/bin/python" -m venv "$RUNNER/.venv"
"$RUNNER/.venv/bin/pip" install -q --disable-pip-version-check -r "$RUNNER/requirements.txt" browser_cookie3

echo "3/5 Instagram login from Chrome"
"$RUNNER/.venv/bin/python" "$RUNNER/scripts/ig_login_from_chrome.py" "$IG_USER"

echo "4/5 Private settings in $ENV_FILE"
mkdir -p "${ENV_FILE:h}"
umask 077
cat > "$ENV_FILE" <<EOF
TELEGRAM_BOT_TOKEN=$TOKEN
TELEGRAM_CHAT_ID=$CHAT_ID
IG_USERNAME=$IG_USER
CLAUDE_CONFIG_DIR=${CLAUDE_CONFIG_DIR:-$HOME/.claude}
DASHBOARD_URL=https://$(git -C "$SRC" remote get-url origin | sed -E 's#.*github.com[:/]([^/]+)/([^/.]+).*#\1.github.io/\2#')/
EOF
# Networks that inspect HTTPS (e.g. Cloudflare WARP) need their certificate bundle, and launchd doesn't read ~/.zshrc
for var in SSL_CERT_FILE REQUESTS_CA_BUNDLE NODE_EXTRA_CA_CERTS; do
  if [[ -n ${(P)var} ]]; then echo "$var=${(P)var}" >> "$ENV_FILE"; fi
done

echo "5/5 Background job (every $((RUN_EVERY_S / 60)) min while the Mac is awake; catches up after sleep)"
mkdir -p ~/Library/LaunchAgents
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/zsh</string><string>$RUNNER/scripts/instagram_mac.sh</string></array>
  <key>StartInterval</key><integer>$RUN_EVERY_S</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "Installed. First Instagram run now (takes a few minutes)..."
zsh "$RUNNER/scripts/instagram_mac.sh" 2>&1 | tee -a "$LOG"
