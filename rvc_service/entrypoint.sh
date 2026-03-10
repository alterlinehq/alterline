#!/bin/bash
set -e

VOICES_DIR="${RVC_VOICES_DIR:-/workspace/voices}"

# Download voices on cold start.
# VOICE_URLS: comma-separated list of URLs — voices are named voice_1, voice_2, etc.
#   e.g. VOICE_URLS="https://.../peter.zip,https://.../morty.zip"
if [ -n "${VOICE_URLS:-}" ]; then
    IFS=',' read -ra URLS <<< "$VOICE_URLS"
    i=1
    for VOICE_URL in "${URLS[@]}"; do
        VOICE_NAME="voice_$i"
        VOICE_DIR="$VOICES_DIR/$VOICE_NAME"
        if [ -z "$(ls -A "$VOICE_DIR" 2>/dev/null)" ]; then
            echo "[$i] Downloading '$VOICE_NAME' from $VOICE_URL ..."
            mkdir -p "$VOICE_DIR"
            TMP=$(mktemp /tmp/voice_XXXXXX.zip)
            curl -fL --progress-bar "$VOICE_URL" -o "$TMP"
            unzip -o "$TMP" -d "$VOICE_DIR"
            rm "$TMP"
            echo "[$i] '$VOICE_NAME' ready at $VOICE_DIR"
        else
            echo "[$i] '$VOICE_NAME' already present — skipping."
        fi
        i=$((i + 1))
    done
fi

exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8001}"
