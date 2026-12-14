#!/bin/bash
# Live demo helper for Brendan (Q1: T-1, Setup S3 - AP side).
# Usage: sudo ./scripts/brendan_ap.sh [pfifo_fast|fq_codel] [duration_s=45]
set -e

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
AP_IP=${AP_IP:-192.168.50.1}

QDISC=${1:-pfifo_fast}
DUR=${2:-45}

if [[ "$QDISC" != "pfifo_fast" && "$QDISC" != "fq_codel" ]] || ! [[ "$DUR" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 [pfifo_fast|fq_codel] [duration_s=45]"
  exit 1
fi
[ "$(id -u)" = 0 ] || { echo "Run with sudo"; exit 1; }

# Ensure iperf3 server is listening on 5201
if ! ss -ltn "sport = :5201" | grep -q LISTEN; then
  iperf3 -s -p 5201 -D
fi

# Clean any previous qdisc/ifb and apply requested root qdisc
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
tc qdisc replace dev "$WLAN_IF" root "$QDISC"

echo "=================================================================="
echo " AP Demo (Setup S3 / T-1): dev=$WLAN_IF  qdisc=$QDISC  AP=$AP_IP"
echo " Run ./scripts/brendan_client.sh on Client A now. (Ctrl-C to stop)"
echo "=================================================================="
tc -s qdisc show dev "$WLAN_IF"
echo "------------------------------------------------------------------"

cleanup() {
  echo ""
  echo "------------------------------------------------------------------"
  echo "Final tc -s qdisc:"
  tc -s qdisc show dev "$WLAN_IF"
  exit 0
}
trap cleanup INT TERM

samples=0
sum_bytes=0
max_bytes=0

end_ts=$(( $(date +%s) + DUR ))
while [ "$(date +%s)" -lt "$end_ts" ]; do
  out=$(tc -s qdisc show dev "$WLAN_IF")
  backlog_line=$(echo "$out" | grep -m1 "backlog" || true)
  bytes=$(echo "$backlog_line" | sed -n 's/.*backlog \([0-9]*\)b.*/\1/p')
  bytes=${bytes:-0}

  samples=$((samples + 1))
  sum_bytes=$((sum_bytes + bytes))
  if [ "$bytes" -gt "$max_bytes" ]; then
    max_bytes=$bytes
  fi

  printf "[%s] %s\n" "$(date +%H:%M:%S)" "${backlog_line:-backlog 0b 0p}"
  sleep 0.5
done

echo "------------------------------------------------------------------"
if [ "$samples" -gt 0 ]; then
  mean_bytes=$((sum_bytes / samples))
  echo "Summary ($samples polls): mean backlog = ${mean_bytes} B, max backlog = ${max_bytes} B"
fi
tc -s qdisc show dev "$WLAN_IF"
