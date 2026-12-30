#!/usr/bin/env python3
"""Register Telegram Goals as user hooks without replacing existing hooks."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any


MARKER = "Codex Telegram Goals"
EVENTS = {
    "SessionStart": "hook-start",
    "Stop": "hook-check",
    "SessionEnd": "hook-stop",
}


def hooks_path() -> Path:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return home / "hooks.json"


def load_hooks(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"hooks": {}}
    with path.open(encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError(f"Invalid hooks configuration: {path}")
    data.setdefault("hooks", {})
    return data


def remove_our_handlers(data: dict[str, Any]) -> bool:
    changed = False
    hooks = data["hooks"]
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            raise ValueError(f"Invalid hook groups for {event}")
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise ValueError(f"Invalid hook group for {event}")
            handlers = group["hooks"]
            kept = [h for h in handlers if not (
                isinstance(h, dict) and h.get("statusMessage") == MARKER
            )]
            if len(kept) != len(handlers):
                changed = True
            if kept:
                if len(kept) != len(handlers):
                    group = {**group, "hooks": kept}
                kept_groups.append(group)
        hooks[event] = kept_groups
    return changed


def command(action: str) -> str:
    script = Path(__file__).resolve().parent.parent / "plugin" / "telegram_goals.py"
    args = [sys.executable, str(script), action]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def save_hooks(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
        if os.name != "nt":
            path.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)


def manage(action: str) -> None:
    path = hooks_path()
    data = load_hooks(path)
    changed = remove_our_handlers(data)
    if action == "install":
        for event, hook_action in EVENTS.items():
            data["hooks"].setdefault(event, []).append({
                "hooks": [{
                    "type": "command",
                    "command": command(hook_action),
                    "statusMessage": MARKER,
                    "timeout": 3 if event == "SessionEnd" else 10,
                }]
            })
        changed = True
    if changed:
        save_hooks(path, data)
    print(f"Telegram Goals hooks {'registered in' if action == 'install' else 'removed from'} {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    args = parser.parse_args()
    try:
        manage(args.action)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Could not update Codex hooks: {error}", file=sys.stderr)
        raise SystemExit(1) from error
