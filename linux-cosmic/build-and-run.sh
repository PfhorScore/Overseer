#!/usr/bin/env bash
set -euo pipefail

# Build and run the native COSMIC Overseer window app.
# Run from the repo root: ./linux-cosmic/build-and-run.sh
#
# Prerequisites on CachyOS:
#   cargo/rust, libcosmic dev packages, python3 + python-gobject + python-psutil
#   (see linux/README-linux.md for the full dependency list)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT"
export OVERSEER_PROJECT_ROOT="$ROOT"

if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo not found — install Rust first (https://rustup.rs/)" >&2
  exit 1
fi

echo "Building linux-cosmic (this may take several minutes on first run)..."
(cd linux-cosmic && cargo build --release 2>&1) || {
  echo "Build failed — copy the error above and paste it back; I'll patch the source." >&2
  exit 1
}

echo "Running overseer-cosmic..."
exec "$ROOT/linux-cosmic/target/release/overseer-cosmic" "$@"
