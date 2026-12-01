#!/bin/bash
# Generate 100 x 2 MB segments in /tmp/http_root for A-2 / X-1 HTTP tests.
# The AP's HTTP server must already be running (config/start_ap.sh starts it on port 8080).
#
# Usage (on the AP):
#   ./scripts/http_segments.sh [count=100] [size_bytes=2097152]
COUNT=${1:-100}
SIZE=${2:-2097152}
DIR="/tmp/http_root/segments"
mkdir -p "$DIR"

echo "Generating $COUNT segments of $SIZE bytes in $DIR ..."
for ((i=1; i<=COUNT; i++)); do
  dd if=/dev/urandom of="$DIR/seg_$(printf '%03d' $i).bin" bs="$SIZE" count=1 2>/dev/null
done
echo "Done. Segments at http://192.168.50.1:8080/segments/seg_001.bin .. seg_$(printf '%03d' $COUNT).bin"
