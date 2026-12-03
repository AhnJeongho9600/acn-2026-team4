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
# For X-1, use crosslayer_client.py to also retain AP-clock timing for analysis/week2.py.
COUNT=${1:-100}
SERVER=${2:-192.168.50.1:8080}
# Match the default file size in scripts/http_segments.sh (2 MiB).
EXPECTED_BYTES=2097152

echo "# http_fetch: $COUNT segments from http://$SERVER/segments/"
echo "# seg_num completion_ms"

for ((i=1; i<=COUNT; i++)); do
  URL="http://$SERVER/segments/seg_$(printf '%03d' $i).bin"
  T_START=$(date +%s%N)
  # Keep the original timing and output format, but reject failed downloads.
  # -f fails on HTTP errors; -w reports the response code and received body size.
  RESULT=$(curl -f -sS -o /dev/null -w '%{http_code} %{size_download}' "$URL")
  CURL_STATUS=$?
  T_END=$(date +%s%N)

  # Stop this run instead of counting an error response or partial file as completed.
  # Keep the partial log, but do not use it as a completed 100-segment measurement.
  if [ "$CURL_STATUS" -ne 0 ]; then
    echo "# ERROR: segment $i download failed (curl exit $CURL_STATUS); run incomplete."
    exit 1
  fi
  read -r HTTP_CODE DOWNLOADED_BYTES <<< "$RESULT"
  if [ "$HTTP_CODE" != 200 ] || [ "$DOWNLOADED_BYTES" != "$EXPECTED_BYTES" ]; then
    echo "# ERROR: segment $i returned HTTP $HTTP_CODE, $DOWNLOADED_BYTES bytes; expected HTTP 200, $EXPECTED_BYTES bytes. Run incomplete."
    exit 1
  fi
  MS=$(( (T_END - T_START) / 1000000 ))
  printf "%3d %d\n" "$i" "$MS"
done
