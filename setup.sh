#!/bin/sh
# Downloads the one pinned Stockfish build: the coach's judge.
set -e
cd "$(dirname "$0")"
[ "$(uname)" = Darwin ] || { echo "This fetches the macOS build. On Linux, put a Stockfish 19 binary at bin/stockfish."; exit 1; }
URL=https://github.com/official-stockfish/Stockfish/releases/download/sf_19/stockfish-macos-universal.tar.gz
SHA=a1f0e3bcc5a6927a11fe6fc8e54a779754645f3c2bae2cf13420fd1957adaa77
[ -x bin/stockfish ] && { echo "Stockfish is already here."; exit 0; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
curl -fL --progress-bar "$URL" -o "$TMP/sf.tar.gz"
echo "$SHA  $TMP/sf.tar.gz" | shasum -a 256 -c -
tar -xzf "$TMP/sf.tar.gz" -C "$TMP"
mkdir -p bin
mv "$(find "$TMP" -type f -name 'stockfish*' ! -name '*.*' -size +10M | head -1)" bin/stockfish
chmod +x bin/stockfish
echo "Stockfish is ready."
