#!/bin/bash
# T-1  Buffer sizing: RTT idle vs download with pfifo_fast and fq_codel.
#
# Usage:
#   sudo ./scripts/t1_session.sh <pfifo_fast|fq_codel> <idle|download> <rep> [duration_s=65]
#
# Before running (on client A):
#   - idle:     ping -i 0.1 -c 600 192.168.50.1 | tee ping_A.txt
#   - download: iperf3 -c 192.168.50.1 -p 5201 -R -t 120
#               then:  ping -i 0.1 -c 600 192.168.50.1 | tee ping_A.txt
#
# When done, copy ping_A.txt (and iperf3_A.txt if download) into the session folder.
# Run: python3 analysis/week2.py --t1 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}

QDISC=$1; COND=$2; REP=$3; DUR=${4:-65}
if [[ "$QDISC" != pfifo_fast && "$QDISC" != fq_codel ]] || \
   [[ "$COND" != idle && "$COND" != download ]] || \
   ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <pfifo_fast|fq_codel> <idle|download> <rep> [duration_s]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_T-1_${QDISC}_${COND}_r${REP}"
mkdir -p "$D"

# Ensure iperf3 servers are running
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

# Remove any existing root qdisc
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true

# Set the requested qdisc
if [ "$QDISC" = "pfifo_fast" ]; then
  tc qdisc add dev "$WLAN_IF" root pfifo_fast 2>/dev/null || true
elif [ "$QDISC" = "fq_codel" ]; then
  tc qdisc add dev "$WLAN_IF" root fq_codel 2>/dev/null || true
fi

# Record the qdisc state
tc -s qdisc show dev "$WLAN_IF" > "$D/qdisc_initial.txt"
echo "qdisc set: $(tc qdisc show dev "$WLAN_IF" | head -1)"

# Start the logger
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  kill -TERM $LOG_PID 2>/dev/null || true
  wait $LOG_PID 2>/dev/null || true
  # Record final qdisc state (shows backlog counters)
  tc -s qdisc show dev "$WLAN_IF" > "$D/qdisc_final.txt"
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "=================================================================="
echo " T-1 qdisc=$QDISC condition=$COND, r$REP  ->  $D"
echo " NOW on client A:"
if [ "$COND" = download ]; then
  echo "   1) iperf3 -c 192.168.50.1 -p 5201 -R -t $((DUR + 30)) | tee iperf3_A.txt"
  echo "   2) ping -i 0.1 -c $((DUR * 10)) 192.168.50.1 | tee ping_A.txt"
else
  echo "   ping -i 0.1 -c $((DUR * 10)) 192.168.50.1 | tee ping_A.txt"
fi
echo " (logging for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

wait $LOG_PID || true
cleanup

echo
echo "Copy ping_A.txt (and iperf3_A.txt if download) into $D"
echo "Then: python3 analysis/week2.py --t1 $D"
