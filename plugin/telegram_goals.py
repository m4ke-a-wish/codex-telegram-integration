#!/usr/bin/env python3
"""Portable Telegram notifications for Codex CLI goal state changes."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


APP_NAME = "codex-telegram-goals"
POLL_SECONDS = 5
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class TelegramError(Exception):
    pass


class AppServerError(Exception):
    pass


def config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_NAME


def state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        path.chmod(0o700)


def write_json_private(path: Path, value: dict[str, Any]) -> None:
    private_dir(path.parent)
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary, path)
        if os.name != "nt":
            path.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as file:
            value = json.load(file)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def load_config() -> dict[str, Any] | None:
    config = read_json(config_path())
    if not config:
        return None
    if not isinstance(config.get("token"), str) or not isinstance(config.get("chat_id"), int):
        return None
    return config


def telegram_call(token: str, method: str, payload: dict[str, Any]) -> Any:
    url = f"https://api.telegram.org/bot{token}/{method}"
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        # urllib's exception string contains the URL, which contains the token.
        raise TelegramError(f"Telegram returned HTTP {error.code} for {method}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise TelegramError(f"Could not complete Telegram {method} request") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise TelegramError(f"Telegram rejected {method}")
    return result.get("result")


def send_to_paired_chat(config: dict[str, Any], message: str) -> None:
    telegram_call(config["token"], "sendMessage", {
        "chat_id": config["chat_id"],
        "text": message,
        "disable_web_page_preview": True,
    })


def setup(reconfigure: bool = False) -> int:
    existing = load_config()
    if existing and not reconfigure:
        print(f"Already paired with one Telegram chat (ID {existing['chat_id']}).")
        print("Run 'python3 plugin/telegram_goals.py setup --reconfigure' to pair a different chat.")
        return 0
    if not sys.stdin.isatty():
        print("Run setup in an interactive terminal so the bot token stays private.", file=sys.stderr)
        return 1

    token = getpass.getpass("Telegram bot token from @BotFather: ").strip()
    if not token or "/" in token or any(char.isspace() for char in token):
        print("Invalid token format.", file=sys.stderr)
        return 1

    try:
        bot = telegram_call(token, "getMe", {})
        if not isinstance(bot, dict) or not bot.get("is_bot"):
            raise TelegramError("The token does not belong to a bot")
        webhook = telegram_call(token, "getWebhookInfo", {})
        if isinstance(webhook, dict) and webhook.get("url"):
            raise TelegramError("This bot has a webhook. Use a dedicated bot without a webhook")
        username = bot.get("username")
        nonce = secrets.token_urlsafe(12)
        print("\nPair one private Telegram chat:")
        if isinstance(username, str) and username:
            print(f"  Open https://t.me/{username}?start={nonce} and press Start")
        print(f"  Or send /start {nonce} to the bot in a private chat")
        print("Waiting up to 3 minutes...", flush=True)

        deadline = time.monotonic() + 180
        offset: int | None = None
        chat_id: int | None = None
        while time.monotonic() < deadline and chat_id is None:
            remaining = max(1, int(deadline - time.monotonic()))
            args: dict[str, Any] = {"timeout": min(20, remaining), "limit": 100}
            if offset is not None:
                args["offset"] = offset
            updates = telegram_call(token, "getUpdates", args)
            if not isinstance(updates, list):
                raise TelegramError("Telegram returned invalid updates")
            for update in updates:
                if not isinstance(update, dict):
                    continue
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = max(offset or 0, update_id + 1)
                message = update.get("message")
                if not isinstance(message, dict):
                    continue
                chat = message.get("chat") or {}
                sender = message.get("from") or {}
                if chat.get("type") != "private":
                    continue
                if chat.get("id") != sender.get("id") or not isinstance(chat.get("id"), int):
                    continue
                if message.get("text", "").strip() == f"/start {nonce}":
                    chat_id = chat["id"]
                    break

        if chat_id is None:
            print("Pairing timed out. Run setup again when ready.", file=sys.stderr)
            return 1

        config = {"token": token, "chat_id": chat_id, "bot_username": username}
        # Verify the bot can deliver to this chat before saving the pairing.
        send_to_paired_chat(config, "Codex goal alerts: pairing check received.")
        write_json_private(config_path(), config)
        print(f"Paired with private chat {chat_id}. Goal alerts will go only there.")
        return 0
    except TelegramError as error:
        print(str(error), file=sys.stderr)
        return 1


class AppServer:
    def __init__(self) -> None:
        self.process = subprocess.Popen(
            ["codex", "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self.messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.request_id = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.request("initialize", {"clientInfo": {
                "name": "telegram-goals", "title": "Telegram Goals", "version": "0.1.0"
            }})
            self._send({"method": "initialized", "params": {}})
        except Exception:
            self.close()
            raise

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            try:
                message = json.loads(line)
                if isinstance(message, dict):
                    self.messages.put(message)
            except ValueError:
                continue
        self.messages.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        try:
            assert self.process.stdin is not None
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError):
            raise AppServerError("Codex app-server disconnected") from None

    def request(self, method: str, params: dict[str, Any]) -> Any:
        self.request_id += 1
        request_id = self.request_id
        self._send({"method": method, "params": params, "id": request_id})
        deadline = time.monotonic() + 20
        while True:
            try:
                response = self.messages.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                raise AppServerError("Codex app-server timed out") from None
            if response is None:
                raise AppServerError("Codex app-server exited")
            if response.get("id") != request_id:
                continue
            if response.get("error"):
                error = response["error"]
                message = error.get("message", "Codex app-server error") if isinstance(error, dict) else "Codex app-server error"
                raise AppServerError(message)
            return response.get("result")

    def get_goal(self, thread_id: str) -> dict[str, Any] | None:
        result = self.request("thread/goal/get", {"threadId": thread_id})
        goal = result.get("goal") if isinstance(result, dict) else None
        return goal if isinstance(goal, dict) else None

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.reader.join(timeout=1)
        if self.process.stdin is not None:
            self.process.stdin.close()
        if self.process.stdout is not None:
            self.process.stdout.close()


def goal_key(goal: dict[str, Any] | None) -> str | None:
    if goal is None:
        return None
    identity = f"{goal.get('createdAt', '')}\n{goal.get('objective', '')}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def make_message(goal: dict[str, Any] | None, previous: dict[str, Any], project: str) -> str:
    status = goal.get("status") if goal else None
    labels = {
        "active": "▶️ Codex goal started/resumed",
        "paused": "⏸️ Codex goal paused",
        "blocked": "⚠️ Codex goal stalled (blocked)",
        "usage_limited": "⚠️ Codex goal hit a usage limit",
        "budget_limited": "⚠️ Codex goal hit its token budget",
        "complete": "✅ Codex goal achieved",
        None: "🗑️ Codex goal cleared",
    }
    label = labels.get(status, f"Codex goal status: {status}")
    objective = (goal or previous).get("objective") or ""
    objective = " ".join(str(objective).split())
    if len(objective) > 240:
        objective = objective[:237] + "..."
    parts = [label]
    if project:
        parts.append(f"Project: {project}")
    if objective:
        parts.append(f"Goal: {objective}")
    return "\n".join(parts)


def reconcile(goal: dict[str, Any] | None, thread_id: str, project: str, config: dict[str, Any]) -> bool:
    lock = acquire_lock(state_dir() / f"{thread_id}.state.lock", blocking=True)
    assert lock is not None
    try:
        path = state_dir() / f"{thread_id}.json"
        previous = read_json(path)
        current = {
            "key": goal_key(goal),
            "status": goal.get("status") if goal else None,
            "objective": goal.get("objective") if goal else None,
        }
        if previous is None:
            # The first read establishes a baseline, so installing the plugin
            # does not send alerts for old completed or blocked goals.
            write_json_private(path, current)
            return False
        if previous.get("key") == current["key"] and previous.get("status") == current["status"]:
            return False
        if current["key"] is None and previous.get("key") is None:
            write_json_private(path, current)
            return False
        send_to_paired_chat(config, make_message(goal, previous, project))
        write_json_private(path, current)
        return True
    finally:
        lock.close()


def acquire_lock(path: Path, blocking: bool = False):
    private_dir(path.parent)
    lock = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if path.stat().st_size == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(lock.fileno(), flags)
    except (OSError, BlockingIOError):
        lock.close()
        return None
    return lock


def log_watch_error(error: Exception) -> None:
    # Never log urllib exceptions: their text can contain the bot token URL.
    name = type(error).__name__
    try:
        private_dir(state_dir())
        with (state_dir() / "watcher.log").open("a", encoding="utf-8") as file:
            file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name}\n")
    except OSError:
        pass


def watch(thread_id: str, project: str) -> int:
    config = load_config()
    if config is None:
        return 0
    lock = acquire_lock(state_dir() / f"{thread_id}.lock")
    if lock is None:
        return 0
    stop_file = state_dir() / f"{thread_id}.stop"
    client: AppServer | None = None
    try:
        while not stop_file.exists() and config_path().exists() and Path(__file__).exists():
            try:
                if client is None:
                    client = AppServer()
                goal = client.get_goal(thread_id)
                reconcile(goal, thread_id, project, config)
            except (AppServerError, TelegramError, OSError, ValueError) as error:
                log_watch_error(error)
                if isinstance(error, AppServerError) and client is not None:
                    client.close()
                    client = None
            for _ in range(POLL_SECONDS * 2):
                if stop_file.exists():
                    break
                time.sleep(0.5)
    finally:
        if client is not None:
            client.close()
        lock.close()
    return 0


def hook_start() -> int:
    if load_config() is None:
        return 0
    event = read_hook_input()
    thread_id = event.get("session_id")
    if not isinstance(thread_id, str) or not THREAD_ID_RE.fullmatch(thread_id):
        return 0
    project = Path(str(event.get("cwd") or "")).name
    stop_file = state_dir() / f"{thread_id}.stop"
    stop_file.unlink(missing_ok=True)
    state_file = state_dir() / f"{thread_id}.json"
    if not state_file.exists():
        # A new session has no previous goal. Record that before launching the
        # watcher so a short goal cannot finish before its first poll.
        if event.get("source") == "startup":
            write_json_private(state_file, {"key": None, "status": None, "objective": None})
        else:
            # A resumed session may already have a goal: baseline its status
            # without sending an alert for an old transition.
            client: AppServer | None = None
            try:
                client = AppServer()
                goal = client.get_goal(thread_id)
                write_json_private(state_file, {
                    "key": goal_key(goal),
                    "status": goal.get("status") if goal else None,
                    "objective": goal.get("objective") if goal else None,
                })
            except (AppServerError, OSError):
                pass
            finally:
                if client is not None:
                    client.close()
    spawn_detached([sys.executable, str(Path(__file__).resolve()), "watch", thread_id, project])
    return 0


def spawn_detached(command: list[str]) -> None:
    if os.name == "nt":
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
        )
        return
    actions = [
        (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
        (os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0),
        (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0),
    ]
    try:
        os.posix_spawn(command[0], command, os.environ.copy(), file_actions=actions, setsid=True)
    except NotImplementedError:
        # Some POSIX systems do not offer POSIX_SPAWN_SETSID.
        pid = os.fork()
        if pid:
            return
        try:
            os.setsid()
            descriptor = os.open(os.devnull, os.O_RDWR)
            for target in (0, 1, 2):
                os.dup2(descriptor, target)
            if descriptor > 2:
                os.close(descriptor)
            os.execv(command[0], command)
        finally:
            os._exit(127)


def hook_stop() -> int:
    event = read_hook_input()
    thread_id = event.get("session_id")
    if isinstance(thread_id, str) and THREAD_ID_RE.fullmatch(thread_id):
        private_dir(state_dir())
        (state_dir() / f"{thread_id}.stop").touch()
    return 0


def hook_check() -> int:
    config = load_config()
    if config is None:
        return 0
    event = read_hook_input()
    thread_id = event.get("session_id")
    if not isinstance(thread_id, str) or not THREAD_ID_RE.fullmatch(thread_id):
        return 0
    project = Path(str(event.get("cwd") or "")).name
    client: AppServer | None = None
    try:
        client = AppServer()
        reconcile(client.get_goal(thread_id), thread_id, project, config)
    except (AppServerError, TelegramError, OSError, ValueError) as error:
        log_watch_error(error)
    finally:
        if client is not None:
            client.close()
    return 0


def read_hook_input() -> dict[str, Any]:
    try:
        event = json.load(sys.stdin)
        return event if isinstance(event, dict) else {}
    except (OSError, ValueError):
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram alerts for Codex goal states")
    subparsers = parser.add_subparsers(dest="command", required=True)
    setup_parser = subparsers.add_parser("setup", help="Pair one Telegram private chat")
    setup_parser.add_argument("--reconfigure", action="store_true")
    subparsers.add_parser("test", help="Send a test alert to the paired chat")
    subparsers.add_parser("hook-start")
    subparsers.add_parser("hook-check")
    subparsers.add_parser("hook-stop")
    watch_parser = subparsers.add_parser("watch")
    watch_parser.add_argument("thread_id")
    watch_parser.add_argument("project")
    args = parser.parse_args()
    if args.command == "setup":
        return setup(args.reconfigure)
    if args.command == "test":
        config = load_config()
        if config is None:
            print("Run setup first.", file=sys.stderr)
            return 1
        try:
            send_to_paired_chat(config, "✅ Codex Telegram goal alerts are working.")
            print("Test alert sent to the paired chat.")
            return 0
        except TelegramError as error:
            print(str(error), file=sys.stderr)
            return 1
    if args.command == "hook-start":
        return hook_start()
    if args.command == "hook-check":
        return hook_check()
    if args.command == "hook-stop":
        return hook_stop()
    if args.command == "watch":
        if not THREAD_ID_RE.fullmatch(args.thread_id):
            return 1
        return watch(args.thread_id, args.project)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
