#!/bin/bash
# Capture a still from a YouTube live stream, update HA local file camera
# Runs entirely outside the Home Assistant container
# Writes latest still to mounted volume

set -euo pipefail

# --- Configuration ---
# the stream gets a new video id whenever it restarts, so find the live one by title;
# anchored because the channel also runs a Dakkies Strand beach webcam
CHANNEL_STREAMS="https://www.youtube.com/@KeytoCapeTown/streams"
TITLE_PATTERN="^Strand beach webcam"
FILENAME="strand_beach_webcam_still"
OUTPUT="/root/.homeassistant/private/${FILENAME}.jpg"
TMP="/tmp/${FILENAME}.tmp.jpg"
ERR="/tmp/${FILENAME}.err"
# ha runs with host networking, so it's on localhost here too
WEBHOOK="http://localhost:8123/api/webhook/strand_beach_webcam_capture"

# Absolute paths to binaries (host installation)
YTDLP="/usr/local/bin/yt-dlp"
FFMPEG="/usr/bin/ffmpeg"
# youtube won't hand out stream urls without a js runtime, and cron's PATH doesn't include deno
DENO="/root/.deno/bin/deno"

# --- Reporting ---
# every run tells ha how it went, so bot detection can be told apart from a missing stream;
# a run that stops on an unexpected error still reports, through the exit trap
STATUS="error"
REASON="The script stopped before saving the still."

report() {
    rm -f "$ERR"
    curl -s -m 10 -X POST --data-urlencode "status=${STATUS}" \
        --data-urlencode "reason=${REASON}" "$WEBHOOK" > /dev/null || true
}
trap report EXIT

# logs a failed step's errors, and keeps yt-dlp's first error as the reason
fail() {
    cat "$ERR" >&2
    if grep -q "not a bot" "$ERR"; then
        STATUS="bot_detected"
    fi
    REASON=$(grep -m 1 "ERROR" "$ERR" || echo "$1")
    exit 1
}

# --- Capture ---
{
    echo "=== $(date) ==="

    # no || fail here: head closing the pipe early can fail yt-dlp even when it found the stream
    VIDEO_ID=$("$YTDLP" --js-runtimes "deno:${DENO}" --flat-playlist --playlist-end 10 \
        --match-filter "live_status=is_live & title~='${TITLE_PATTERN}'" \
        --print id "$CHANNEL_STREAMS" 2> "$ERR" | head -n 1 || true)
    if [ -z "$VIDEO_ID" ]; then
        # an error in the listing is a failed lookup, not a stream that isn't live
        if grep -q "ERROR" "$ERR"; then
            fail "The channel's streams couldn't be listed."
        fi
        echo "No live stream found"
        STATUS="no_stream"
        REASON="No live stream found."
        exit 1
    fi

    # live streams only offer separate audio and video, and a still needs only video
    STREAM=$("$YTDLP" --js-runtimes "deno:${DENO}" -f bv -g \
        "https://www.youtube.com/watch?v=${VIDEO_ID}" 2> "$ERR") \
        || fail "The stream's address couldn't be found."

    # Capture single frame, write atomically
    # Force dimensions to fit HA picture entity card
    "$FFMPEG" -y -loglevel error \
        -i "$STREAM" \
        -vf "scale=1920:1080" \
        -frames:v 1 \
        -update 1 \
        "$TMP" 2> "$ERR" \
        || fail "The frame couldn't be captured."

    # Atomic move
    mv "$TMP" "$OUTPUT"

    echo "Capture successful: $OUTPUT"
    STATUS="ok"
    REASON=""

}
