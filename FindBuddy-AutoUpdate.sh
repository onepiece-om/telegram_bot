(
set -e
cd /home/ubuntu/telegram_bot
test -x .venv/bin/python && test -f .env || { echo "Check .venv and .env first"; exit 1; }
test "$(git branch --show-current)" = main || { echo "Expected branch main"; exit 1; }
sudo tee /usr/local/bin/findbuddy-update >/dev/null <<'SCRIPT'
#!/bin/bash
set -euo pipefail
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain --untracked-files=no)" || { echo "Local edits found. Update skipped."; exit 1; }
git fetch --quiet origin main
rev=$(git rev-parse FETCH_HEAD)
if [ "$(git rev-parse HEAD)" = "$rev" ]; then echo "Already up to date"; exit 0; fi
git merge-base --is-ancestor HEAD "$rev"
if git ls-tree -r --name-only "$rev" | grep -E '^(\.env$|data/|\.venv/)' >/dev/null; then echo "Protected files in commit"; exit 1; fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git archive "$rev" | tar -x -C "$tmp"
py="$PWD/.venv/bin/python"
if ! cmp -s requirements.txt "$tmp/requirements.txt"; then
  /usr/bin/python3 -m venv "$tmp/.venv"
  "$tmp/.venv/bin/python" -m pip install -q -r "$tmp/requirements.txt"
  (cd "$tmp" && .venv/bin/python -m unittest -q test_bot)
  "$py" -m pip install -q -r "$tmp/requirements.txt"
fi
(cd "$tmp" && "$py" -m unittest -q test_bot)
git merge --ff-only "$rev"
touch /run/findbuddy-update/restart
SCRIPT
sudo tee /etc/systemd/system/findbuddy-update.service >/dev/null <<'UNIT'
[Unit]
Description=Check and test FindBuddy updates
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=ubuntu
WorkingDirectory=/home/ubuntu/telegram_bot
Environment=GIT_TERMINAL_PROMPT=0
RuntimeDirectory=findbuddy-update
TimeoutStartSec=10min
ExecStart=/bin/bash /usr/local/bin/findbuddy-update
ExecStartPost=+/bin/sh -c 'if test -f /run/findbuddy-update/restart; then /usr/bin/systemctl restart telegrambot.service; fi'
UNIT
sudo tee /etc/systemd/system/findbuddy-update.timer >/dev/null <<'TIMER'
[Unit]
Description=Check FindBuddy main every minute

[Timer]
OnActiveSec=10s
OnUnitInactiveSec=60s
AccuracySec=2s

[Install]
WantedBy=timers.target
TIMER
sudo systemctl daemon-reload
sudo systemctl start findbuddy-update.service
sudo systemctl enable --now findbuddy-update.timer
sudo systemctl is-active findbuddy-update.timer telegrambot.service
)
