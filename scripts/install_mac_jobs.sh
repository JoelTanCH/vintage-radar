#!/bin/zsh
# (Re)installs the Mac's background jobs. Run by install_instagram_mac.sh, or on its own after changing a job here.
set -eo pipefail
RUNNER=~/.vintage-radar
mkdir -p ~/Library/LaunchAgents

install_job() {  # label, script in scripts/, log, launchd timing keys
  local plist=~/Library/LaunchAgents/$1.plist
  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$1</string>
  <key>ProgramArguments</key><array><string>/bin/zsh</string><string>$RUNNER/scripts/$2</string></array>
  $4
  <key>StandardOutPath</key><string>$3</string>
  <key>StandardErrorPath</key><string>$3</string>
</dict></plist>
PLIST
  launchctl bootout "gui/$(id -u)/$1" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$plist"
}

# Instagram + website backstop: every 40 min while the Mac is awake (catches up after sleep). Each run checks
# PROFILES_PER_RUN profiles (scraper/fetch_instagram.py).
install_job com.vintage-radar.instagram instagram_mac.sh ~/Library/Logs/vintage-radar-instagram.log \
  "<key>StartInterval</key><integer>2400</integer>"
# Telegram chat: always listening, restarted if it stops.
install_job com.vintage-radar.chat telegram_chat_mac.sh ~/Library/Logs/vintage-radar-chat.log \
  "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>"
echo "Mac jobs installed: Instagram every 40 min, Telegram chat always on"
