#!/bin/bash
# T-3  Throughput fairness and airtime fairness with A+B concurrent TCP flows.
#
# Usage:
#   sudo ./scripts/t3_session.sh <ctrl_off|ctrl_on> <rep> [duration_s=85]
#
# When it prints START, start both clients concurrently:
#   A:  iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt
#   B:  iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
#
# Afterwards, copy iperf3_A.txt and iperf3_B.txt into the session folder.
# Run: python3 analysis/week2.py --t3 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}

MODE=$1; REP=$2; DUR=${3:-85}
if [[ "$MODE" != ctrl_off && "$MODE" != ctrl_on ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <ctrl_off|ctrl_on> <rep> [duration_s]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_T-3_${MODE}_r${REP}"
mkdir -p "$D"

# Clean qdisc
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true

# iperf3 servers
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

CTRL_PID=""
cleanup() {
  if [ -n "$CTRL_PID" ]; then
    kill -TERM "$CTRL_PID" 2>/dev/null || true
    wait "$CTRL_PID" 2>/dev/null || true
    CTRL_PID=""
  fi
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'kill -TERM $LOG_PID 2>/dev/null; wait $LOG_PID 2>/dev/null; cleanup; exit 130' INT TERM

if [ "$MODE" = ctrl_on ]; then
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!
  sleep 2
  kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }
fi

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
sleep 2

echo "=================================================================="
echo " T-3 $MODE, r$REP  ->  $D"
echo " START NOW on A and B:"
echo "   A: iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt"
echo "   B: iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt"
echo " (logging for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

if [ "$MODE" = ctrl_on ]; then tail -f --pid="$LOG_PID" "$D/controller_stdout.txt" || true; fi
wait $LOG_PID || true
cleanup

echo
echo "Copy iperf3_A.txt and iperf3_B.txt into $D"
echo "Then: python3 analysis/week2.py --t3 $D"
