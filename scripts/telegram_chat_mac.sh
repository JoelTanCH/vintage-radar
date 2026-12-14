#!/bin/zsh
# Telegram chat with Claude (scraper/telegram_chat.py), kept running by launchd. Log: ~/Library/Logs/vintage-radar-chat.log
set -eo pipefail
cd "${0:A:h}/.."
source scripts/mac_env.sh
exec .venv/bin/python -u scraper/telegram_chat.py
