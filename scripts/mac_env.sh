# Shared setup for the Mac jobs (sourced): private settings kept out of the repo, and where the tools are.
set -a; source ~/.config/vintage-radar/env; set +a   # Telegram, Claude, Instagram, HTTPS certificate settings
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
