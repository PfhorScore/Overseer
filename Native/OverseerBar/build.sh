#!/bin/zsh
# Small native host for the Overseer snapshot. No daemon, no model, no network.
set -euo pipefail
ROOT="${0:A:h}"
APP="$ROOT/OverseerBar.app"

mkdir -p "$APP/Contents/MacOS"
mkdir -p "$APP/Contents/Resources"
cp "$ROOT/Info.plist" "$APP/Contents/Info.plist"

# Compile asset catalog
/usr/bin/xcrun actool --output-format human-readable-text     --platform macosx     --minimum-deployment-target 13.0     --compile "$APP/Contents/Resources"     "$ROOT/Sources/Assets.xcassets"

# Bundle the Python core so the app is self-contained
cp -R "$ROOT/../../overseer_core" "$APP/Contents/Resources/"

/usr/bin/xcrun swiftc -O -swift-version 5 -parse-as-library \
    "$ROOT"/Sources/*.swift \
    -o "$APP/Contents/MacOS/OverseerBar" \
    -framework SwiftUI -framework AppKit -framework UserNotifications

echo "built $APP"
echo ""
echo "For distribution to other users:"
echo "  1. Code sign: codesign --force --deep --sign \"Developer ID Application: Your Name\" --options runtime --timestamp \"$APP\""
echo "  2. Notarize:  xcrun notarytool submit \"$APP.zip\" --apple-id \"you@example.com\" --team-id \"TEAMID\" --password @keychain:... --wait"
echo "  3. Staple:    xcrun stapler staple \"$APP\""
