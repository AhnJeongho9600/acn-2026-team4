#!/bin/bash
# X-2: controller ON, A+B downloading for 30 minutes; move B every five minutes.
# Usage: sudo ./scripts/x2_session.sh [duration_s=1860] [positions_file=positions.txt]
#        sudo ./scripts/x2_session.sh --baseline <position_id> <rep> [duration_s=90]
# Client commands use iperf_fetch.sh; copy the text logs into the AP folder.
# Record actual arrivals using date on the AP, as printed by each reminder.
# positions.txt lists visits: P1, P2, P1, P2, P1, P2 (one entry per line).
# Measure each distinct position for three separate baseline runs before comparison.
# Analysis: python3 analysis/week2.py --x2 DIR --baselines logs/baselines.csv --plot
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}; AP_IP=${AP_IP:-192.168.50.1}; ITEM=X-2
source "$BASE_DIR/scripts/x_session_common.sh"
MODE=longrun; REP=1; POSITION=""; POSITIONS=()
if [ "${1:-}" = --baseline ]; then
  # Log for 90 ticks; clients run for 75 s to cover a common 60 s window.
  # The start timeout is 15 s; README asks for 10 s to leave startup margin.
  MODE=baseline; POSITION=${2:-}; REP=${3:-}; DUR=${4:-90}; CLIENT_DUR=75; WINDOW=60; START_TIMEOUT=15
  [[ "$POSITION" =~ ^[A-Za-z0-9_.-]+$ && "$REP" =~ ^[1-9][0-9]*$ && "$DUR" =~ ^[0-9]+$ ]] && (( DUR >= 90 )) || {
    echo "Usage: $0 --baseline <position_id> <rep> [duration>=90]"; exit 1;
  }
  POSITIONS=("$POSITION")
else
  # Client/runtime margins cover setup delay; the analyzed window is exactly 1800 s.
  DUR=${1:-1860}; FILE=${2:-"$BASE_DIR/positions.txt"}; CLIENT_DUR=1830; WINDOW=1800; START_TIMEOUT=25
  [[ "$DUR" =~ ^[0-9]+$ ]] && (( DUR >= 1860 )) || { echo "Duration must be >=1860"; exit 1; }
  [ -f "$FILE" ] || { echo "Provide positions.txt with six position IDs, one per line"; exit 1; }
  mapfile -t POSITIONS < <(sed 's/\r$//;/^[[:space:]]*#/d;/^[[:space:]]*$/d' "$FILE")
  # Six visits, not six distinct places: P1/P2 may alternate every five minutes.
  [ "${#POSITIONS[@]}" = 6 ] || { echo "Need six position entries in visit order"; exit 1; }
  for p in "${POSITIONS[@]}"; do [[ "$p" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "Invalid position ID"; exit 1; }; done
  POSITION=${POSITIONS[0]}
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ -n "${CLIENT_A_IP:-}" ] && [ -n "${CLIENT_B_IP:-}" ] || { echo "Set A/B IPs in general.conf"; exit 1; }
if [ "$MODE" = baseline ]; then
  D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_baseline_${POSITION}_r${REP}"
else
  D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_longrun_r${REP}"
fi
mkdir "$D" || { echo "$D already exists; wait one minute and retry"; exit 1; }
CTRL_PID=""; LOG_PID=""
# Stop the session logger/controller and restore the AP's iperf listeners.
cleanup() {
  status=$?; trap - EXIT INT TERM
  for pid in "$LOG_PID" "$CTRL_PID"; do
    if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  x_stop_servers || status=1
  [ "$status" = 0 ] || echo ABORTED > "$D/state.txt"
  if [ -n "${SUDO_USER:-}" ]; then chown -R "$SUDO_USER": "$D" || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
# Both baselines and the long run use the same L-2 controller and client settings.
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
CTRL_PID=$!; sleep 2
kill -0 "$CTRL_PID" || { cat "$D/controller_stdout.txt"; exit 1; }
x_start_servers
bash "$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
printf 'item=X-2\ncondition=%s\nposition=%s\nrep=%s\nclient_A_ip=%s\nclient_B_ip=%s\nutc_offset=%s\nstarted_epoch=%s\n' \
  "$MODE" "$POSITION" "$REP" "$CLIENT_A_IP" "$CLIENT_B_IP" "$(date +%z)" "$(date +%s.%N)" > "$D/session.txt"
cp "$BASE_DIR/config/general.conf" "$D/general.conf"
printf '%s\n' "${POSITIONS[@]}" > "$D/positions.txt"
echo "=================================================================="
echo " X-2 $MODE, controller ON -> $D"
echo " START NOW on A and B together:"
echo "   A: bash scripts/iperf_fetch.sh A $CLIENT_DUR $AP_IP | tee iperf3_A.txt"
echo "   B: bash scripts/iperf_fetch.sh B $CLIENT_DUR $AP_IP | tee iperf3_B.txt"
echo " The common ${WINDOW}-second window starts after BOTH clients begin."
echo "=================================================================="
START_WAIT=$SECONDS; T0=""; NEXT_MOVE=1; FINISHED=0
while kill -0 "$LOG_PID" 2>/dev/null; do
  kill -0 "$CTRL_PID" || { echo "Controller failed"; exit 1; }
  x_check_servers
  x_snapshot
  if [ -z "$T0" ]; then
    if x_both_started; then
      # Start the common window only after both AP server logs contain traffic.
      # B must already be at POSITION; later arrivals are recorded manually.
      T0=$(date +%s.%N)
      printf 'start_epoch=%s\nduration_s=%s\n' "$T0" "$WINDOW" > "$D/window.txt"
      printf '%s %s\n' "$T0" "$POSITION" > "$D/moves.txt"
      echo "Measurement window started at $T0, position $POSITION"
    elif (( SECONDS - START_WAIT > START_TIMEOUT )); then
      echo "Both clients did not start in time; repeat this run"; exit 1
    fi
  else
    ELAPSED=$(awk -v now="$(date +%s.%N)" -v start="$T0" 'BEGIN {print int(now-start)}')
    if (( ELAPSED >= WINDOW )); then FINISHED=1; fi
    if [ "$FINISHED" = 0 ] && { [ "${SERVER_DONE[0]}" = 1 ] || [ "${SERVER_DONE[1]}" = 1 ]; }; then
      echo "A client stopped before the common measurement window ended"; exit 1
    fi
    if [ "$MODE" = longrun ] && (( NEXT_MOVE < 6 && ELAPSED >= NEXT_MOVE * 300 )); then
      # Print the planned move, but never invent an arrival time in moves.txt.
      echo "MOVE B to ${POSITIONS[$NEXT_MOVE]}; after actual arrival, run in another AP terminal:"
      echo "  echo \"\$(date +%s.%N) ${POSITIONS[$NEXT_MOVE]}\" >> \"$D/moves.txt\""
      NEXT_MOVE=$((NEXT_MOVE+1))
    fi
  fi
  sleep 1
done
# A successful AP run needs the full window and all five actual move records.
# Offline analysis also checks the copied client logs and the recorded order.
wait "$LOG_PID"
[ "$FINISHED" = 1 ] || { echo "Measurement window did not finish"; exit 1; }
if [ "$MODE" = longrun ]; then
  [ "$(wc -l < "$D/moves.txt")" = 6 ] || { echo "Missing actual movement records"; exit 1; }
fi
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo COMPLETE > "$D/state.txt"
echo "Copy iperf3_A.txt, iperf3_B.txt and ping_A.txt into $D"
if [ "$MODE" = baseline ]; then
  echo "Add $POSITION,$D to logs/baselines.csv (header: position,folder)."
else
  echo "Then: python3 analysis/week2.py --x2 $D --baselines logs/baselines.csv --plot"
fi
