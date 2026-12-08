# Overseer Linux (CachyOS/Arch)

Linux port of Overseer using the shared `overseer_core` and a GTK panel.

## Native COSMIC UI

**True COSMIC-native UI** (libcosmic/iced, same look as COSMIC Settings) requires a
COSMIC/libcosmic Rust applet/app build. I did not ship a compiled libcosmic binary
from this macOS session because it needs the CachyOS/COSMIC build environment and
libcosmic API pinning.

**What is shipped now (works today):**
- `linux/overseer_panel.py` — GTK panel with functional parity (sessions, decision
  deck, explicit replies, settings, safe focus). It follows system theme/icons and
  works on COSMIC as a GTK app, but it is **not** a libcosmic-native widget.
- `linux/overseer_tray.py` — minimal tray fallback.

**To make it truly COSMIC-native on your CachyOS PC (recommended next step):**
1. Install Rust + COSMIC dev deps on CachyOS.
2. Create a libcosmic app using `overseer_core.cli --json --approvals` as the backend
   (same safety model). The Python core is already portable.
3. Or build a COSMIC applet that shows counts and opens the panel.

I can generate the libcosmic scaffold on the CachyOS machine when you're on it.

## Status

- **Core parity:** same collector, approvals, re-check-before-write, fail-closed behavior, audit log, demo isolation.
- **Linux panel (`linux/overseer_panel.py`):** grouped sessions, collapse/show-all, subagent toggles, heuristic current-task summary, detail view, decision cards (permission/form/chat/Hermes), explicit replies, settings, notifications (best-effort), safe focus allowlist.
- **Tray MVP (`linux/overseer_tray.py`):** lightweight fallback.
- **Remaining real-world verification:** run on actual CachyOS desktop with live OpenCode/Hermes pending requests and notification/focus behavior.

## Dependencies (CachyOS/Arch)

```bash
sudo pacman -S --needed python python-psutil python-gobject libappindicator-gtk3 libnotify xdg-utils wl-clipboard
# optional for Hermes live prompt support:
python -m pip install --user websocket-client
```

On some systems use Ayatana appindicator (`libayatana-appindicator`).

## Run

```bash
cd ~/Projects/overseer-menubar
PYTHONPATH=. python3 linux/overseer_panel.py   # recommended
PYTHONPATH=. python3 linux/overseer_tray.py    # minimal tray fallback
```

The tray/panel polls every 5 seconds and runs:

```bash
python3 -m overseer_core.cli --json --approvals
```

## Safety model (kept)

- No auto-approve/auto-reply.
- Replies are explicit user actions.
- Core re-checks pending state before replying and fails closed.
- Demo IDs (`demo-*`) are never sent.
- Local audit log remains: `~/.local/state/overseer-menubar/approvals.jsonl`.

## Install (CachyOS/Arch)

```bash
cd ~/Projects/overseer-menubar
./linux/install-linux.sh              # installs panel + tray
./linux/install-linux.sh --autostart  # also autostart panel
./linux/install-linux.sh --systemd    # also install+enable user service
overseer-panel
```

The installer writes:
- `~/.local/bin/overseer-panel`
- `~/.local/bin/overseer-tray`
- `~/.local/share/applications/overseer-panel.desktop`
- `~/.local/share/applications/overseer-tray.desktop`
- `~/.config/overseer-menubar/focus-map.json` (map macOS bundle IDs to Linux desktop IDs/commands)

## Optional systemd user service

```bash
mkdir -p ~/.config/systemd/user
cp linux/systemd-user/overseer-tray.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now overseer-tray.service
```

## Manual test checklist

1. `./linux/smoke-linux.sh` (compile + tests + CLI smoke + focus-safety checks)
2. Start panel; confirm sessions appear and refresh.
3. Trigger a real OpenCode/Hermes permission; confirm card appears.
4. Use explicit Allow once / Reject; confirm action + audit log.
5. Confirm no action occurs without click (and demo IDs never send).
6. Confirm notification appears (or tray still shows decision count if notifications unavailable).

## Linux limitations / TODO

- GTK panel is theme-following but not true libcosmic-native.
- Focus/open uses safe command mapping (`xdg-open`/`gtk-launch`/mapped command). Only `http/https/hermes` URLs are opened.
- macOS bundle focus targets need mapping in `~/.config/overseer-menubar/focus-map.json`.
- Needs real verification on CachyOS with OpenCode/Hermes running.
