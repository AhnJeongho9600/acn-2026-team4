#!/bin/bash
# X-1 Client-side measurement script for Client A and Client B.
#
# Usage:
#   ./scripts/measure_x1_client.sh <A|B> [duration_s=70] [out_dir=./x1_logs]
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
AP_IP=${AP_IP:-192.168.50.1}

ROLE=$(echo "$1" | tr '[:lower:]' '[:upper:]')
DUR=${2:-70}
OUT=${3:-~/}

if [[ "$ROLE" != "A" && "$ROLE" != "B" ]] || ! [[ "$DUR" =~ ^[0-9]+$ ]]; then
  echo "Usage: $0 <A|B> [duration_s=70] [out_dir=~/]"
  exit 1
fi

if [ "$ROLE" = "A" ]; then
  PORT=5201
else
  PORT=5202
fi

mkdir -p "$OUT"
PIDS=()

cleanup() {
  for pid in "${PIDS[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap 'cleanup; exit 130' INT TERM

echo "=================================================================="
echo " X-1 Client $ROLE -> AP=$AP_IP (iperf3 port $PORT, ${DUR}s)"
echo " Saving outputs to: $OUT"
echo "=================================================================="

# 1. Concurrent iperf3 download
iperf3 -c "$AP_IP" -p "$PORT" -R -t "$DUR" > "$OUT/iperf3_${ROLE}.txt" 2>&1 &
PIDS+=($!)

# 2. RTT during download (Client B, since Client A on Windows lacks ping -i)
if [ "$ROLE" = "B" ]; then
  ping -i 0.1 -c "$((DUR * 10))" "$AP_IP" > "$OUT/ping_${ROLE}.txt" 2>&1 &
  PIDS+=($!)
fi

# 3. A-2 HTTP 100 x 2 MB sequential segments
# One completion time (s) per line. -f: an HTTP error or a partial download fails
# instead of being recorded as a normal time; the run then stops and has no "# COMPLETE".
(
  for i in $(seq -w 1 100); do
    if t=$(curl -f -s -o /dev/null -w "%{time_total}" "http://${AP_IP}:8080/seg_${i}.bin"); then
      echo "$t"
    else
      echo "# ERROR: seg_${i}.bin failed (curl exit $?); run incomplete"
      exit 1
    fi
  done
  echo "# COMPLETE"
) > "$OUT/http_times_${ROLE}.txt" 2>&1 &
PIDS+=($!)

wait "${PIDS[@]}"
echo "Done! Saved in $OUT:"
ls -lh "$OUT"/*_"${ROLE}".txt
