# Overseer — Screenshot & GIF Capture Guide

Capture material from the running macOS app: `Native/OverseerBar/OverseerBar.app`

## Screenshots (macOS built-in)

| Shot | Shortcut | What to show |
|------|----------|--------------|
| Panel overview | `⌘⇧4` → space → click Overseer panel | Full panel: header, approvals card, sessions list, footer |
| Decision card | `⌘⇧4` → select region | Permission card with Allow once / Always / Reject buttons |
| Session detail | `⌘⇧4` → select region | ⓘ detail view with summary, active tools, Focus / Copy JSON |
| Settings popover | `⌘⇧4` → select region | Gear → Settings toggles + test notification |
| Menu bar icon | `⌘⇧4` → select region | Menu bar with binoculars icon + decision count badge |

Save to: `media/screenshots/`

### Recommended filenames
- `panel-overview.png` — full panel, 1–2 sessions visible
- `decision-card-permission.png` — permission card mid-click
- `session-detail.png` — detail view with summary line
- `settings-popover.png` — settings gear open
- `menu-bar-badge.png` — menu bar icon with red decision count

---

## GIFs (animated demos)

Use one of these on macOS:

| Tool | Install | Notes |
|------|---------|-------|
| **Kap** | `brew install --cask kap` | Menu bar GIF recorder, easiest |
| **LiceCap** | `brew install --cask licecap` | Classic, simple |
| **ffmpeg** | `brew install ffmpeg` | Record screen → convert to GIF |

### ffmpeg route (if you prefer CLI)

```bash
# 1. Record a 5–10s screen region (QuickTime Player → File → New Screen Recording)
# 2. Convert to GIF:
ffmpeg -i recording.mov -vf "fps=15,scale=500:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse" -loop 0 output.gif
```

### Recommended GIFs

| GIF | What to demonstrate |
|-----|---------------------|
| `panel-open-close.gif` | Click menu bar icon → panel opens → click away → closes |
| `decision-deck.gif` | Click through pending decisions (›/‹ arrows) |
| `focus-copy.gif` | Click Focus on a session → OpenCode activates → session ID copied to clipboard |
| `summary-update.gif` | Session title is stale, summary line shows current task |
| `settings-toggle.gif` | Open settings → toggle demo cards on/off |

Save to: `media/gifs/`

---

## Where to put them

```
media/
├── screenshots/
│   ├── panel-overview.png
│   ├── decision-card-permission.png
│   ├── session-detail.png
│   ├── settings-popover.png
│   └── menu-bar-badge.png
├── gifs/
│   ├── panel-open-close.gif
│   ├── decision-deck.gif
│   ├── focus-copy.gif
│   ├── summary-update.gif
│   └── settings-toggle.gif
└── showcase.html   # HTML mockup (fallback if you can't capture live)
```

---

## HTML Showcase (fallback)

If you can't capture live screenshots right now, open `media/showcase.html` in a browser — it's a static mockup of the Overseer panel that you can screenshot instead. It replicates the SwiftUI design:

- Binoculars icon + Overseer title
- Decision card (permission: Allow once / Always / Reject)
- Session rows with state glyphs, summaries, Focus / ⓘ buttons
- Settings gear popover
- Footer with safety note
