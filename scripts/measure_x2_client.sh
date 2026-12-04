#!/bin/bash
# X-2 Client-side measurement script for Client A and Client B.
#
# Usage:
#   ./scripts/measure_x2_client.sh <A|B> <duration_s> [out_dir=~/]
#     duration_s: 75 for a baseline, 1830 for the long run (as printed by measure_x2.sh)
# Writes iperf3_<A|B>.txt (1-second intervals) and, on B, ping_B.txt (ping -D: epoch
# per reply). Each file starts with "# started_epoch=" and ends with "# ended_epoch="
# and "# COMPLETE" (or "# ERROR ...") so it can be aligned with the AP logs.
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
AP_IP=${AP_IP:-192.168.50.1}

ROLE=$(echo "${1:-}" | tr '[:lower:]' '[:upper:]')
DUR=${2:-}
OUT=${3:-$HOME}

if [[ "$ROLE" != "A" && "$ROLE" != "B" ]] || ! [[ "$DUR" =~ ^[1-9][0-9]*$ ]]; then
  echo "Usage: $0 <A|B> <duration_s: 75 baseline, 1830 long run> [out_dir=~/]"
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
echo " X-2 Client $ROLE -> AP=$AP_IP (iperf3 port $PORT, ${DUR}s)"
echo " Saving outputs to: $OUT"
echo "=================================================================="

# Run a command into a log framed by start/end epochs and a COMPLETE/ERROR marker.
framed() {
  local out=$1; shift
  (
    echo "# started_epoch=$(date +%s.%N)"
    if "$@" 2>&1; then st="COMPLETE"; else st="ERROR: $1 exit $?"; fi
    echo "# ended_epoch=$(date +%s.%N)"
    echo "# $st"
  ) > "$out" &
  PIDS+=($!)
}

# 1. Continuous iperf3 download, 1-second intervals
framed "$OUT/iperf3_${ROLE}.txt" iperf3 -c "$AP_IP" -p "$PORT" -R -t "$DUR" -i 1

# 2. RTT during download with a timestamp per reply (Client B; Windows ping on A lacks -D/-i)
if [ "$ROLE" = "B" ]; then
  framed "$OUT/ping_${ROLE}.txt" ping -D -i 0.2 -c "$((DUR * 5))" "$AP_IP"
fi

wait "${PIDS[@]}"
echo "Done! Saved in $OUT:"
ls -lh "$OUT"/*_"${ROLE}".txt
