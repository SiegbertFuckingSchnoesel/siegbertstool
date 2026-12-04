#!/bin/bash
# KFZ — taeglicher Auto-Commit im NAS-Worktree (Muster: bgbrthr-auto-commit)
set -e
WT=~/.local/share/pi-coder-nas/kfz/worktree
cd "$WT"
if [ -n "$(git status --porcelain)" ]; then
  git add -A
  git commit -q -m "auto: Stand $(date '+%d.%m.%Y %H:%M') (kfz-auto-commit)" || true
fi
