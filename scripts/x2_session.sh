#!/bin/bash
# X-2  30-minute long run with L-2 controller ON, A and B downloading.
#      Move B to a new position every 5 minutes and record the time.
#
# Usage:
#   sudo ./scripts/x2_session.sh [duration_s=1860]
#
# When it prints START:
#   A:  iperf3 -c 192.168.50.1 -p 5201 -R -t 1830 | tee iperf3_A.txt
#   B:  iperf3 -c 192.168.50.1 -p 5202 -R -t 1830 | tee iperf3_B.txt
#
# Every 5 minutes (the script will beep/print a reminder), move B to the next position.
# After the run, record the positions and times in a moves.txt file:
#   <epoch_s> <position_name>
#
# Copy iperf3_A.txt, iperf3_B.txt into the session folder.
# Run: python3 analysis/week2.py --x2 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}

DUR=${1:-1860}   # 31 minutes to allow 30-minute measurement window
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_longrun"
mkdir -p "$D"

# iperf3 servers
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

# Clean and start controller
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
CTRL_PID=$!
sleep 2
kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

# Start the logger (long duration)
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  kill -TERM "$CTRL_PID" 2>/dev/null || true
  wait "$CTRL_PID" 2>/dev/null || true
  kill -TERM "$LOG_PID" 2>/dev/null || true
  wait "$LOG_PID" 2>/dev/null || true
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "=================================================================="
echo " X-2 long run (30 min), controller ON  ->  $D"
echo " START NOW:"
echo "   A: iperf3 -c 192.168.50.1 -p 5201 -R -t $((DUR - 30)) | tee iperf3_A.txt"
echo "   B: iperf3 -c 192.168.50.1 -p 5202 -R -t $((DUR - 30)) | tee iperf3_B.txt"
echo ""
echo " Move B every 5 minutes. The script will print reminders."
echo " Record moves in $D/moves.txt: <epoch_s> <position>"
echo "=================================================================="

# Print move reminders every 5 minutes
MOVE_NUM=0
START_EPOCH=$(date +%s)
{
  for ((i=1; i<=6; i++)); do
    sleep 300
    NOW=$(date +%s)
    ELAPSED=$(( (NOW - START_EPOCH) / 60 ))
    echo ""
    echo "==============================="
    echo " !! MOVE B NOW !! (${ELAPSED} min elapsed, move #${i})"
    echo " Record: $(date +%s) <position_name>"
    echo "==============================="
    echo ""
  done
} &
REMIND_PID=$!

# Show controller output while logger runs
tail -f --pid="$LOG_PID" "$D/controller_stdout.txt" || true
wait $LOG_PID || true
kill -TERM $REMIND_PID 2>/dev/null || true
cleanup

echo
echo "Copy iperf3_A.txt, iperf3_B.txt into $D"
echo "Create $D/moves.txt with lines: <epoch_s> <position_name>"
echo "Then: python3 analysis/week2.py --x2 $D"
