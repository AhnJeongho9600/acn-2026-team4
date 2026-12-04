#!/bin/bash
# A-2 HTTP: same AP workflow as measure_t3.sh; reuse the existing controller/logger.
# Usage: sudo ./scripts/measure_a2.sh <ctrl_off|ctrl_on> <rep> [duration_s=900]
# After START run http_fetch.sh on A and B simultaneously, then copy http_A.txt
# and http_B.txt into the printed folder. No concurrent iperf3 traffic for A-2.
# Analysis: python3 analysis/week3.py --a2 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}; AP_IP=${AP_IP:-192.168.50.1}
MODE=${1:-}; REP=${2:-}; DUR=${3:-900}
if [[ "$MODE" != ctrl_off && "$MODE" != ctrl_on ]] ||
   ! [[ "$REP" =~ ^[1-9][0-9]*$ && "$DUR" =~ ^[0-9]+$ ]] || (( DUR < 60 )); then
  echo "Usage: sudo $0 <ctrl_off|ctrl_on> <rep> [duration>=60]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
# Verify the normal AP server and all 100 complete files before measuring.
ss -ltn 'sport = :8080' | grep -q LISTEN || { echo "Start the AP HTTP server first."; exit 1; }
[ -f /tmp/http_server.log ] || { echo "Missing AP HTTP access log; start the AP normally."; exit 1; }
for ((i=1; i<=100; i++)); do
  f="/tmp/http_root/segments/seg_$(printf '%03d' "$i").bin"
  [ "$(stat -c%s "$f" 2>/dev/null)" = 2097152 ] || {
    echo "Generate files first: sudo bash scripts/http_segments.sh 100 2097152"; exit 1;
  }
done
D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_A-2_${MODE}_r${REP}"
mkdir "$D" || { echo "$D already exists; wait one minute and retry"; exit 1; }
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
CTRL_PID=""; LOG_PID=""; HTTP_PID=""
# Stop owned processes and remove the controller's queue on any exit.
cleanup() {
  status=$?
  trap - EXIT INT TERM
  for pid in "$LOG_PID" "$HTTP_PID" "$CTRL_PID"; do
    if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  [ "$status" = 0 ] || echo ABORTED > "$D/state.txt"
  if [ -n "${SUDO_USER:-}" ]; then chown -R "$SUDO_USER": "$D" || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
# Use the same L-2 controller as the previous experiments for the ON condition.
if [ "$MODE" = ctrl_on ]; then
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!
  sleep 2
  kill -0 "$CTRL_PID" 2>/dev/null || { cat "$D/controller_stdout.txt"; exit 1; }
fi
# AP access times let analysis check simultaneous starts and session boundaries.
tail -n 0 -F /tmp/http_server.log > "$D/http_server.log" &
HTTP_PID=$!
bash "$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
sleep 2
printf 'item=A-2\ncondition=%s\nrep=%s\nclient_A_ip=%s\nclient_B_ip=%s\nutc_offset=%s\nstarted_epoch=%s\n' \
  "$MODE" "$REP" "$CLIENT_A_IP" "$CLIENT_B_IP" "$(date +%z)" "$(date +%s.%N)" > "$D/session.txt"
tc -s qdisc show dev "$WLAN_IF" > "$D/qdisc_initial.txt"
echo "=================================================================="
echo " A-2 $MODE, r$REP -> $D"
echo " START NOW on A and B together (Bash / Windows Git Bash):"
echo "   A: bash scripts/http_fetch.sh 100 $AP_IP:8080 | tee http_A.txt"
echo "   B: bash scripts/http_fetch.sh 100 $AP_IP:8080 | tee http_B.txt"
echo " Logging for $DUR s; both downloads must finish BEFORE the AP session ends."
echo "=================================================================="
# Keep this condition active for the fixed logging duration; allow enough time
# for both clients' 100 downloads. p95 is computed later from client curl times.
while kill -0 "$LOG_PID" 2>/dev/null; do
  if [ -n "$CTRL_PID" ]; then kill -0 "$CTRL_PID" 2>/dev/null || { echo "Controller stopped unexpectedly."; exit 1; }; fi
  kill -0 "$HTTP_PID" 2>/dev/null || { echo "HTTP log capture stopped."; exit 1; }
  sleep 1
done
wait "$LOG_PID"
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo COMPLETE > "$D/state.txt"
echo "Copy http_A.txt and http_B.txt into $D"
echo "Then: python3 analysis/week3.py --a2 $D"
