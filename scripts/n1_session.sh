#!/bin/bash
# N-1  Forwarding-delay measurement.
#
# Captures ping replies on BOTH the upstream (WAN) and WLAN interfaces simultaneously,
# then matches ICMP packets by sequence number to compute forwarding delay.
#
# Usage:
#   sudo ./scripts/n1_session.sh <idle|download> <rep> [duration_s=65] [target=8.8.8.8]
#
# When "download" is chosen, start an iperf3 download on client A BEFORE running this:
#   A:  iperf3 -c 192.168.50.1 -p 5201 -R -t 120
# Then start the ping (from A):
#   A:  ping -i 0.1 -c 600 8.8.8.8 | tee ping_A.txt
# (or ping -i 1 -c 60 for 60 pings over 60 s)
#
# This script captures on both interfaces for DURATION seconds and saves:
#   - upstream_capture.pcap  (packets on WAN_IF)
#   - wlan_capture.pcap      (packets on WLAN_IF)
#   - station_dump.txt, survey_dump.txt, tc_qdisc.txt, tc_class.txt  (from logger.sh)
#
# After both captures finish, run:
#   python3 analysis/week2.py --n1 logs/<session_folder>
# to compute forwarding delay, processing delay, and queueing delay.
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

# Start packet captures on both interfaces (ICMP only to keep files small)
tcpdump -i "$WAN_IF"  -w "$D/upstream_capture.pcap" icmp 2>"$D/tcpdump_wan.log" &
PID_WAN=$!
tcpdump -i "$WLAN_IF" -w "$D/wlan_capture.pcap" icmp 2>"$D/tcpdump_wlan.log" &
PID_WLAN=$!
sleep 1

# Start the logger in the background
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

echo "=================================================================="
echo " N-1 forwarding delay ($COND), r$REP  ->  $D"
echo " NOW on client A: ping -i 0.1 -c $((DUR * 10)) $TARGET | tee ping_A.txt"
if [ "$COND" = download ]; then
  echo " (download must already be running: iperf3 -c 192.168.50.1 -p 5201 -R -t $((DUR + 30)))"
fi
echo " (capturing for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

wait $LOG_PID || true
cleanup

echo
echo "Captures saved. Next steps:"
echo "  1) Copy ping_A.txt into $D"
echo "  2) Run: python3 analysis/week2.py --n1 $D"
