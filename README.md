# Codex Telegram Goals

Get Telegram messages when a Codex CLI goal starts, resumes, pauses, becomes
blocked, reaches a usage or token limit, completes, or is cleared. The plugin
uses Codex lifecycle hooks and the documented `thread/goal/get` app-server
method. It never edits the Codex program or reads Codex's private database.

## Requirements

- Codex CLI with plugin hooks and goal support (tested with `codex-cli 0.162.0`)
- Python 3.10 or newer (standard library only)
- Outbound HTTPS access to Telegram's Bot API
- A dedicated Telegram bot token from [@BotFather](https://t.me/BotFather)

## Install on Linux or macOS

Clone or download this repository, then run:

```bash
git clone https://github.com/m4ke-a-wish/codex-telegram-integration.git
cd codex-telegram-integration
./install.sh
```

The installer registers this folder as a personal Codex plugin marketplace,
installs `telegram-goals@codex-telegram-integration`, adds its three commands to
your user-level `~/.codex/hooks.json`, and starts pairing. Existing hooks in
that file are preserved. Keep the cloned folder in place because the hook
commands point to it. The installer asks for
the bot token without echoing it. Then open the printed Telegram link and
press **Start**, or send the printed `/start <code>` message to the bot in a
private chat. The one-time code prevents somebody else's `/start` from pairing
their chat first. The plugin stores exactly one chat ID and sends alerts only
to that chat.

After pairing, open a **new** Codex CLI session. At your terminal's shell
prompt (for example, `root@host:~#`), run `codex`. At the interactive Codex
prompt, type `/hooks` and press Enter, then review and trust the Telegram Goals
hooks. `/hooks` is a Codex command, not a shell command. Sessions that were
already open during installation need to be reopened to load the plugin.
Exit Codex and run `codex` once more so the trusted `SessionStart` hook starts
the watcher. If you already paired Telegram but the hooks do not appear, run
`./install.sh --no-setup` from the clone and open a new Codex session. You can
verify delivery from the shell with:

```bash
python3 plugin/telegram_goals.py test
```

The bot token is stored in
`~/.config/codex-telegram-goals/config.json` with owner-only permissions (or
under `$XDG_CONFIG_HOME`). It is never put in the plugin repository or shell
arguments. The watcher stores its last observed status under
`~/.local/state/codex-telegram-goals/` (or `$XDG_STATE_HOME`).

## Install from a GitHub repository

Once this repository is pushed to GitHub, the same clone-and-`./install.sh`
flow works on another machine. The plugin is installed through Codex's
marketplace mechanism, and Codex updates do not overwrite this repository,
the user hook file, or the pairing file. After pulling plugin updates, rerun
`./install.sh --no-setup` and review hooks again if Codex requests it.

On Windows, install Python 3.10+, then from a clone of this repository run:

```powershell
git clone https://github.com/m4ke-a-wish/codex-telegram-integration.git
Set-Location codex-telegram-integration
.\install.ps1
```

The Windows installer and hook path have not been tested on this Linux VPS.

## How alerts work

Each Codex CLI session starts a small local watcher. Every five seconds, it
asks `codex app-server` for that thread's goal. A `Stop` hook also checks at
the end of each turn, so a quickly completed goal is not missed. When the
goal or its status changes, the plugin sends one message to the paired chat.
A saved last-seen status prevents duplicate alerts after normal restarts.
`SessionEnd` stops the watcher. A goal that was already complete or blocked
when the plugin was first installed is treated as a baseline, so it does not
generate an old alert.

"Stalled" means Codex explicitly marked the goal `blocked`; the plugin does
not guess that a goal is stuck merely because it has been quiet. Polling can
miss an intermediate state if a goal changes multiple times within five
seconds. It will still report the latest observed state.

The setup uses Telegram `getUpdates`, so use a dedicated bot without another
polling consumer or webhook. If you want to pair another chat later, run
`python3 plugin/telegram_goals.py setup --reconfigure` and restart Codex CLI.

## Uninstall

```bash
python3 scripts/manage_hooks.py uninstall
codex plugin remove telegram-goals@codex-telegram-integration
codex plugin marketplace remove codex-telegram-integration
```

Remove the local config and state directories if you also want to delete the
pairing and alert history.

## References

- [Codex plugin hooks](https://learn.chatgpt.com/docs/hooks)
- [Codex app-server goal API](https://learn.chatgpt.com/docs/app-server)
- [Telegram Bot API](https://core.telegram.org/bots/api)
