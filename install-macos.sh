#!/bin/zsh
# Overseer macOS installer
# Builds, optionally code-signs, and installs OverseerBar.app to /Applications.
# Optional --dmg builds a distributable disk image.
# Safe by default: no notarization, no silent background installs, no network.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
NATIVE_DIR="$ROOT/Native/OverseerBar"
APP_NAME="OverseerBar.app"
APP_SRC="$NATIVE_DIR/$APP_NAME"
INSTALL_DIR="/Applications"
APP_DST="$INSTALL_DIR/$APP_NAME"

BUILD_DMG=0

# ── args ────────────────────────────────────────────────────────────────────
for arg in "$@"; do
  case "$arg" in
    --dmg) BUILD_DMG=1 ;;
    -h|--help)
      echo "Usage: $0 [--dmg]"
      echo "  --dmg   Also build a distributable disk image at $ROOT/Overseer.dmg"
      exit 0 ;;
    *)
      echo "Unknown arg: $arg" >&2; exit 2 ;;
  esac
done

# ── colour helpers ──────────────────────────────────────────────────────────
BOLD="\033[1m"; DIM="\033[2m"
GREEN="\033[32m"; BLUE="\033[34m"; YELLOW="\033[33m"; RED="\033[31m"; RESET="\033[0m"

step()  { printf "${BLUE}==>${RESET} ${BOLD}%s${RESET}\n" "$1" }
ok()    { printf "  ${GREEN}✓${RESET} %s\n" "$1" }
warn()  { printf "  ${YELLOW}⚠${RESET} %s\n" "$1" }
err()   { printf "  ${RED}✗${RESET} %s\n" "$1" >&2 }

# ── preflight ───────────────────────────────────────────────────────────────
if [[ "$(uname)" != "Darwin" ]]; then
  err "This installer is for macOS only."
  exit 1
fi

if [[ ! -x "$NATIVE_DIR/build.sh" ]]; then
  err "build.sh not found at $NATIVE_DIR/build.sh — are you in the overseer-menubar repo?"
  exit 1
fi

printf "${BOLD}Overseer macOS installer${RESET}\n"
printf "${DIM}Builds OverseerBar.app and installs it to /Applications${RESET}\n"
printf "${DIM}No daemon, no model, no network, no silent background installs.${RESET}\n\n"

# Interactive confirmation; skip if no TTY (CI / piped input)
CONTINUE="y"
if [[ -t 0 ]]; then
  read -q "CONTINUE?Install Overseer to /Applications now? (y/n) "
  echo
fi
if [[ "$CONTINUE" != "y" && "$CONTINUE" != "Y" ]]; then
  warn "Aborted."
  exit 0
fi

# ── 1. build ────────────────────────────────────────────────────────────────
step "Building OverseerBar.app (Swift + bundled Python core)…"
(cd "$NATIVE_DIR" && ./build.sh)
ok "Built at $APP_SRC"

# ── 2. code sign (optional) ─────────────────────────────────────────────────
SIGNING_IDENTITY=""
if command -v security >/dev/null 2>&1; then
  SIGNING_IDENTITY="$(security find-identity -v -p codesigning 2>/dev/null \
    | awk -F'"' '/Developer ID Application/{print $2; exit}' || true)"
fi

if [[ -n "$SIGNING_IDENTITY" ]]; then
  step "Code signing with $SIGNING_IDENTITY…"
  codesign --force --deep --sign "$SIGNING_IDENTITY" \
    --options runtime --timestamp "$APP_SRC"
  ok "Signed"
else
  warn "No Developer ID 'Application' identity found in keychain."
  warn "The app will install unsigned. Gatekeeper may block it on other Macs."
  warn "To sign: codesign --force --deep --sign \"Developer ID Application: Your Name\" \\"
  warn "  --options runtime --timestamp $APP_SRC"
fi

# ── 3. install to /Applications ─────────────────────────────────────────────
step "Installing to /Applications…"
if [[ -d "$APP_DST" ]]; then
  warn "$APP_NAME already present — replacing."
  rm -rf "$APP_DST"
fi
cp -R "$APP_SRC" "$APP_DST"
ok "Installed at $APP_DST"

# ── 4. launch ───────────────────────────────────────────────────────────────
step "Launching Overseer…"
open -a "$APP_DST"
ok "Launched — look for the binoculars icon in your menu bar."

# ── done ────────────────────────────────────────────────────────────────────
echo
printf "${GREEN}${BOLD}Done.${RESET} Overseer is installed and running.\n"
printf "${DIM}Click the menu bar icon to open the panel.${RESET}\n"
printf "${DIM}Uninstall: ${BOLD}rm -rf /Applications/OverseerBar.app${RESET}\n"
printf "${DIM}Rebuild later: ${BOLD}cd $NATIVE_DIR && ./build.sh${RESET}\n"

# ── 5. optional DMG ─────────────────────────────────────────────────────────
if [[ "$BUILD_DMG" -eq 1 ]]; then
  DMG_PATH="$ROOT/Overseer.dmg"
  VOL_NAME="Overseer"
  step "Building distributable disk image…"
  if [[ -f "$DMG_PATH" ]]; then rm -f "$DMG_PATH"; fi

  # Create a temporary folder with the app + a symlink to /Applications
  TMP_DMG_ROOT="$(mktemp -d)"
  cp -R "$APP_DST" "$TMP_DMG_ROOT/$APP_NAME"
  ln -s /Applications "$TMP_DMG_ROOT/Applications"

  hdiutil create -srcfolder "$TMP_DMG_ROOT" -ov -format UDZO \
    -volname "$VOL_NAME" "$DMG_PATH" >/dev/null
  rm -rf "$TMP_DMG_ROOT"

  if [[ -n "$SIGNING_IDENTITY" ]]; then
    codesign --sign "$SIGNING_IDENTITY" "$DMG_PATH" >/dev/null 2>&1 || \
      warn "DMG code signing skipped (identity may not apply to disk images)"
  fi

  ok "DMG at $DMG_PATH"
  printf "${DIM}Distribute this file. Users drag OverseerBar.app into Applications.${RESET}\n"
fi
