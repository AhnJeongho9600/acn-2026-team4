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
# The 95th percentile is computed by analysis/week2.py.
COUNT=${1:-100}
SERVER=${2:-192.168.50.1:8080}

echo "# http_fetch: $COUNT segments from http://$SERVER/segments/"
echo "# seg_num completion_ms"

for ((i=1; i<=COUNT; i++)); do
  URL="http://$SERVER/segments/seg_$(printf '%03d' $i).bin"
  T_START=$(date +%s%N)
  curl -s -o /dev/null "$URL"
  T_END=$(date +%s%N)
  MS=$(( (T_END - T_START) / 1000000 ))
  printf "%3d %d\n" "$i" "$MS"
done
