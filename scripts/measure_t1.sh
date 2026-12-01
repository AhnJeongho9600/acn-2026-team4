#!/bin/bash
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
AP_IP=${AP_IP:-192.168.50.1}

QDISC=$1; COND=$2; REP=$3; DUR=${4:-65}
if [[ "$QDISC" != pfifo_fast && "$QDISC" != fq_codel ]] || [[ "$COND" != idle && "$COND" != download ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <pfifo_fast|fq_codel> <idle|download> <rep> [duration_s]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_T-1_${QDISC}_${COND}_r${REP}"
mkdir -p "$D"

echo "Initial qdisc: $(tc -s qdisc show dev "$WLAN_IF")" > "$D/tc_qdisc_start.log"
tc qdisc replace dev "$WLAN_IF" root "$QDISC"
echo "Testing qdisc: $(tc -s qdisc show dev "$WLAN_IF")" >> "$D/tc_qdisc_start.log"

tcpdump -i "$WLAN_IF" -s 0 -nn icmp > "$D/tcpdump_ping.log" &
PID_TCPDUMP=$!

(
  while true; do
    echo "=== $(date +%Y-%m-%dT%H:%M:%S.%N%z) ===" >> "$D/tc_qdisc_poll.log"
    tc -s qdisc show dev "$WLAN_IF" >> "$D/tc_qdisc_poll.log"
    sleep 1
  done
) &
PID_TC_POLL=$!
sleep 1

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  tc -s qdisc show dev "$WLAN_IF" > "$D/tc_qdisc_end.log" 2>/dev/null || true
  kill -TERM $PID_TCPDUMP $PID_TC_POLL 2>/dev/null || true
  wait $PID_TCPDUMP $PID_TC_POLL 2>/dev/null || true
  kill -TERM $LOG_PID 2>/dev/null || true
  wait $LOG_PID 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "========================================================================"
echo "T-1 measurement: (QDISC=$QDISC ; COND=$COND ; ROUND: $REP ; DURATION=$DUR)"
if [ "$COND" = download ]; then
  echo "Download must already be running: iperf3 -c $AP_IP -p 5201 -R -t $((DUR + 30))"
fi
echo "Ping AP from Client A: (Windows: ping -n 70 $AP_IP / Linux: ping -i 0.1 -c $((DUR * 10)) $AP_IP)"
echo "========================================================================"

wait $LOG_PID || true
cleanup

echo "Finished: \"$D\""