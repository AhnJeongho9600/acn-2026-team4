#!/bin/bash
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
WAN_IF=${WAN_IF:-enx3ea1f978b220}

COND=$1; REP=$2; DUR=${3:-65}; TARGET=${4:-8.8.8.8}
if [[ "$COND" != idle && "$COND" != download ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <idle|download> <rep> [duration_s] [target_ip]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_N-1_${COND}_r${REP}"
mkdir -p "$D"

tcpdump -i "$WAN_IF" -s 0 -nnvv icmp > "$D/tcpdump_wan.log" &
PID_WAN=$!
tcpdump -i "$WLAN_IF" -s 0 -nnvv icmp >"$D/tcpdump_wlan.log" &
PID_WLAN=$!
sleep 1

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  kill -TERM $PID_WAN $PID_WLAN 2>/dev/null || true
  wait $PID_WAN $PID_WLAN 2>/dev/null || true
  kill -TERM $LOG_PID 2>/dev/null || true
  wait $LOG_PID 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "========================================================================"
echo "N-1 measurement: (COND=$COND ; ROUND: $REP ; DURATION=$DUR)"
if [ "$COND" = download ]; then
  echo "Download must already be running: iperf3 -c 192.168.50.1 -p 5201 -R -t $((DUR + 30)))"
fi
echo "Launch on Client A: (Windows: ping -n 70 8.8.8.8 / Linux: ping -i 0.1 -c $((DUR * 10)) $TARGET)"
echo "========================================================================"

wait $LOG_PID || true
cleanup

echo "Finished: \"$D\""