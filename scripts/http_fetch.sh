#!/bin/bash
# Fetch HTTP segments sequentially from the AP and report per-segment completion time.
# Run this on the CLIENT (A or B).
#
# Usage:
#   ./scripts/http_fetch.sh [count=100] [server=192.168.50.1:8080]
#
# Output (one line per segment):
#   <seg_number> <completion_time_ms>
#
# Compute the 95th percentile only from complete, successful runs.
# A-2 analysis: python3 analysis/week3.py --a2 logs/<session_folder>
# X-1 analysis: python3 analysis/week2.py --x1 logs/<session_folder>
# Save stdout as http_A.txt or http_B.txt and copy it to the AP session folder.
# X-1 uses the AP's HTTP access log to check timing against the active session.
COUNT=${1:-100}
SERVER=${2:-192.168.50.1:8080}
# Match the default file size in scripts/http_segments.sh (2 MiB).
EXPECTED_BYTES=2097152

echo "# http_fetch: $COUNT segments from http://$SERVER/segments/"
echo "# seg_num completion_ms"
echo "# started_epoch=$(date +%s.%N)"

# Start the next request only after the previous file has finished downloading.
for ((i=1; i<=COUNT; i++)); do
  URL="http://$SERVER/segments/seg_$(printf '%03d' $i).bin"
  # curl's time_total ends after the response body arrives; exclude shell startup.
  # -f fails on HTTP errors; retain response status, body size and raw duration.
  RESULT=$(curl -f -sS -o /dev/null -w '%{http_code} %{size_download} %{time_total}' "$URL")
  CURL_STATUS=$?

  # Stop this run instead of counting an error response or partial file as completed.
  # Keep the partial log, but do not use it as a completed 100-segment measurement.
  if [ "$CURL_STATUS" -ne 0 ]; then
    echo "# ERROR: segment $i download failed (curl exit $CURL_STATUS); run incomplete."
    exit 1
  fi
  read -r HTTP_CODE DOWNLOADED_BYTES TOTAL_SECONDS <<< "$RESULT"
  if [ "$HTTP_CODE" != 200 ] || [ "$DOWNLOADED_BYTES" != "$EXPECTED_BYTES" ]; then
    echo "# ERROR: segment $i returned HTTP $HTTP_CODE, $DOWNLOADED_BYTES bytes; expected HTTP 200, $EXPECTED_BYTES bytes. Run incomplete."
    exit 1
  fi
  echo "# curl $i $RESULT"
  MS=$(LC_ALL=C awk -v seconds="$TOTAL_SECONDS" 'BEGIN {printf "%.3f", seconds * 1000}')
  printf "%3d %s\n" "$i" "$MS"
done
echo "# ended_epoch=$(date +%s.%N)"
echo "# COMPLETE"
