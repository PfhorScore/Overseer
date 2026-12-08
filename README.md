# Overseer

**A native macOS menu bar app that watches your AI coding agents and surfaces exactly what needs your attention — nothing more.**

<p align="center">
  <img src="media/screenshots/panel-overview.png" alt="Overseer panel overview" width="700">
</p>

---

## The Problem

You're running OpenCode or Hermes agents. They're working in the background — writing code, running tests, making changes. But every so often they **stop and wait for you**:

- "Can I run `rm -rf ./build`?"
- "Which file should I edit?"
- "This chat needs your input."

You either miss these requests (agent stalls for hours) or you're constantly context-switching to check terminals.

---

## The Solution

Overseer lives in your menu bar. It polls your local agents every 5 seconds and shows you **one consolidated view** of everything waiting on you:

| What you see | What it means |
|--------------|---------------|
| 🔴 Red badge | A permission/form/chat request needs your decision *right now* |
| 🟠 Orange badge | An agent is doing something dangerous (shell, write, browser) |
| 🟢 Green badge | All clear — agents are working or idle |

Click the binoculars → see every pending decision as a card → **Allow once / Always allow / Reject** with one click. No terminal hunting. No missed requests.

---

## What It Works With

| Agent | What Overseer Tracks |
|-------|---------------------|
| **OpenCode** | Permission requests, chat questions, session state, dangerous tools |
| **Hermes** | Approvals, clarify prompts, chat questions, session state, subagents |
| **Claude Code** | Hook-based permission requests (via local HTTP server) |

> **No cloud. No daemon. No model.** Everything runs locally on your machine. Overseer reads agent state files and local APIs — it never sends data anywhere.

---

## Quick Start (macOS)

### Option 1: One-line install (builds + installs to `/Applications` + launches)
```bash
git clone https://github.com/PfhorScore/Overseer.git
cd Overseer
./install-macos.sh
```

### Option 2: Manual build
```bash
cd Native/OverseerBar
./build.sh
open OverseerBar.app
```

**First run:** The app appears in your menu bar (binoculars icon). Grant Accessibility permission if prompted — this lets Overseer focus OpenCode/Hermes windows when you click "Focus" on a session.

---

## What You Get

### 🎯 Decision Cards — One at a Time
Every pending request becomes a card. Swipe through multiple with `‹ 1/3 ›` navigation.

| Request Type | What You See | Actions |
|--------------|--------------|---------|
| **Permission** | Exact command + resource (e.g. `shell: rm -rf ./DerivedData`) | Allow once / Always allow (2nd confirm) / Reject |
| **Form** | Structured fields with JSON preview | Fill → Send answer |
| **Chat** | Agent's question + free-text reply | Type → Send |
| **Hermes Approval** | Command, choices, session, generation | Allow once / Always allow / Deny |
| **Hermes Clarify** | Options as buttons or free-text | Pick or type |

> ⚠️ **Every card carries an "Untrusted agent content — verify before acting" warning.** Overseer shows you exactly what the agent sent — it doesn't interpret or sanitize.

### 📋 Session List — Grouped by Agent
- **OpenCode sessions** → newest first, state glyph (idle/busy/waiting), heuristic "what it's doing" line
- **Hermes sessions** → same, plus subagent count disclosure
- Collapsible per-agent headers, "Show all N" for long lists

### 🔍 Detail View (click `ⓘ`)
Full session metadata: title, harness, agent, kind, state, age, context tokens, CWD, source, key, active tools, current-task summary. Actions: **Focus** (switches to that agent's window), **Copy ID**, **Copy JSON**, **Acknowledge locally**.

### ⚙️ Settings
- Show subagent links
- Chat question cards (heuristic)
- Desktop notifications for new decisions
- Demo cards (UI-only, never sent)
- **Send test notification** button

---

## Safety Model (Read Before Trusting)

Overseer is **safe to use carefully on a trusted local machine**. It is **not** a hardened security boundary.

### What It Protects
- **No auto-actions** — every reply requires explicit input
- **Re-check before write** — re-reads pending state immediately before posting; fails closed on any error
- **No double-answer** — missing/stale requests return errors; chat answers remember answered message IDs locally
- **Demo isolation** — demo IDs (`demo-*`) never reach real APIs or audit log
- **Local audit trail** — every action appends a 0600 line to `~/.local/state/overseer-menubar/approvals.jsonl`
- **Bounded local reads** — polls every 5s; no daemon, no model, no external network

### What It Does NOT Protect Against
- **Prompt injection / deceptive agent content** — commands, resources, questions, and choices come from agents and are untrusted data. **Read them carefully.**
- **Compromised local services or machine** — Overseer trusts local OpenCode/Hermes state, token files, and your macOS user session
- **Heuristic mistakes** — session "waiting" and "dangerous work" states are inferred; authoritative approval APIs used where they exist

---

## Media

| Preview | Description |
|---------|-------------|
| <img src="media/screenshots/panel-overview.png" width="200"> | Full panel: header, sessions, footer |
| <img src="media/screenshots/decision-cards.png" width="200"> | Permission card with actions |
| <img src="media/screenshots/session-detail.png" width="200"> | Detail view with summary & actions |
| <img src="media/screenshots/settings.png" width="200"> | Settings popover |
| <img src="media/screenshots/menubar-badge.png" width="200"> | Menu bar icon with badge |
| <img src="media/gifs/decision-deck.gif" width="200"> | Clicking through pending decisions |

> Full captures in `media/` — see `media/CAPTURE.md` for the checklist.

---

## Distribution (macOS)

The installer builds from source, installs to `/Applications`, and launches:

```bash
./install-macos.sh          # builds + installs + launches
./install-macos.sh --dmg    # also builds Overseer.dmg for sharing
```

If you have a Developer ID in your keychain, it code-signs automatically. Otherwise the app installs unsigned (Gatekeeper blocks on other Macs — users click "Open Anyway" once in System Settings → Privacy & Security).

### Manual Sign & Notarize (for distribution)
```bash
codesign --force --deep --sign "Developer ID Application: Your Name" \
  --options runtime --timestamp \
  /path/to/OverseerBar.app

xcrun notarytool submit "OverseerBar.app.zip" \
  --apple-id "you@example.com" --team-id "TEAMID" \
  --password @keychain:... --wait

xcrun stapler staple "OverseerBar.app"
```

---

## Repository Layout (For Contributors)

```
Native/OverseerBar/   SwiftUI menu-bar app + build.sh
  Sources/*.swift     panel, decision cards, session detail, snapshot store
  build.sh            Xcode-free Swift build script
overseer_core/        platform-free Python collectors and snapshot model
  agents/             one read-only collector per harness (OpenCode, Hermes)
  cli.py              JSON snapshot + explicit reply CLI
  live.py             approval/reply adapters, strict re-checks, audit
  platform.py         cross-platform paths, safe focus command mapping
  hermes_live.py      Hermes gateway client
linux/                GTK panel + tray, installer, smoke test, systemd
linux-cosmic/         native COSMIC window app scaffold (Rust, libcosmic/iced)
media/                screenshots, GIFs, product video, showcase
tests/                unit tests for reply validation and platform safety
```

---

## Honest Limits

- Hermes/OpenCode "waiting" and "dangerous work" states are **heuristics** — neither agent exposes authoritative "waiting for you" state. Pending decision cards come from live APIs instead.
- Every reply path is structurally verified against the local API/schema, but not yet exercised against live pending requests. If a payload differs, the audit log records the failure and nothing is double-answered.
- Idle Hermes sessions > 4h and idle OpenCode sessions with no new message > 8h are hidden. Nothing older than 24h is shown.
- OpenCode age comes from the newest message, not `session.updated` (viewing a session bumps that field without real activity).

---

## License

MIT. See `LICENSE` or the repository for details.

---

*Built for personal use on a trusted local machine. Read the safety model before relying on it for anything critical.*