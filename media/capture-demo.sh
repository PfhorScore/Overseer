#!/usr/bin/env bash
# Helper: launch Overseer app + open showcase HTML side by side for capture
echo "Launching Overseer app..."
open ~/Projects/overseer-menubar/Native/OverseerBar/OverseerBar.app
sleep 1
echo "Opening showcase HTML (fallback mockup)..."
open ~/Projects/overseer-menubar/media/showcase/index.html
echo ""
echo "=== Capture checklist ==="
echo "1. Panel overview       -> media/screenshots/panel-overview.png"
echo "2. Decision card        -> media/screenshots/decision-card-permission.png"
echo "3. Session detail       -> media/screenshots/session-detail.png"
echo "4. Settings popover     -> media/screenshots/settings-popover.png"
echo "5. Menu bar badge       -> media/screenshots/menu-bar-badge.png"
echo ""
echo "GIF ideas (Kap / LiceCap / ffmpeg):"
echo "  panel-open-close.gif   decision-deck.gif   focus-copy.gif"
echo "  summary-update.gif     settings-toggle.gif"
