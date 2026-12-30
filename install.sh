#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
command -v codex >/dev/null || { echo "Codex CLI is required." >&2; exit 1; }
command -v python3 >/dev/null || { echo "Python 3 is required." >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
  echo "Python 3.10 or newer is required." >&2
  exit 1
}
if [[ "${1:-}" != "" && "${1:-}" != "--no-setup" ]]; then
  echo "Usage: ./install.sh [--no-setup]" >&2
  exit 1
fi

existing_root="$(codex plugin marketplace list --json | python3 -c 'import json,sys; print(next((x["root"] for x in json.load(sys.stdin)["marketplaces"] if x["name"] == "codex-telegram-integration"), ""))')"
if [[ -z "$existing_root" ]]; then
  codex plugin marketplace add "$repo_dir"
elif [[ "$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$existing_root")" != "$repo_dir" ]]; then
  echo "Marketplace already points to $existing_root. Remove it before installing from this folder." >&2
  exit 1
fi

source_version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["version"])' "$repo_dir/plugin/plugin.json")"
installed_version="$(codex plugin list --json | python3 -c 'import json,sys; print(next((x["version"] for x in json.load(sys.stdin)["installed"] if x["pluginId"] == "telegram-goals@codex-telegram-integration"), ""))')"
if [[ -n "$installed_version" && "$installed_version" != "$source_version" ]]; then
  codex plugin remove telegram-goals@codex-telegram-integration
  installed_version=""
fi
if [[ -z "$installed_version" ]]; then
  codex plugin add telegram-goals@codex-telegram-integration
fi

if [[ "${1:-}" != "--no-setup" ]]; then
  python3 "$repo_dir/plugin/telegram_goals.py" setup
fi
python3 "$repo_dir/scripts/manage_hooks.py" install
echo
echo "At your shell prompt, run codex to open a new Codex CLI session."
echo "At the interactive Codex prompt, type /hooks and trust the Telegram Goals hooks."
echo "Then exit and run codex again so SessionStart launches the watcher."
