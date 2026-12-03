#!/bin/bash
# X-2  30-minute long run with L-2 controller ON, A and B downloading.
#      Move B to a new position every 5 minutes and record the time.
#
# Usage:
#   sudo ./scripts/x2_session.sh [duration_s=1860] [positions_file=positions.txt]
#   sudo ./scripts/x2_session.sh --baseline <position_id> <rep> [duration_s=90]
#
# When it prints START, run both timestamped clients together:
#   A: python3 scripts/crosslayer_client.py throughput A --duration 1830
#   B: python3 scripts/crosslayer_client.py throughput B --duration 1830
# Baseline mode uses --duration 75 instead. Windows: use python instead of python3.
# The common 60/1800-second window starts after BOTH clients' first intervals.
# Move B when reminded; record the ACTUAL arrival using the AP clock:
#   python3 scripts/crosslayer_server.py mark <position_id>
# positions.txt contains six distinct position IDs (initial + five moves).
# Raw client text/results are automatically saved in this AP session folder.
# Run: python3 analysis/week2.py --x2 logs/<session_folder> --baselines logs/baselines.csv --plot
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}

AP_IP=${AP_IP:-192.168.50.1}; API_PORT=${API_PORT:-8765}
KIND=x2; POSITION=""; REP=1
if [ "${1:-}" = --baseline ]; then
  KIND=baseline; POSITION=${2:-}; REP=${3:-}; DUR=${4:-90}; CLIENT_DUR=75; START_TIMEOUT=10
  [[ "$POSITION" =~ ^[A-Za-z0-9_.-]+$ && "$REP" =~ ^[0-9]+$ && "$DUR" =~ ^[0-9]+$ ]] && (( DUR >= 90 )) || { echo "Usage: $0 --baseline <position> <rep> [duration>=90]"; exit 1; }
else
  DUR=${1:-1860}; POSITIONS=${2:-"$BASE_DIR/positions.txt"}; START_TIMEOUT=20
  [[ "$DUR" =~ ^[0-9]+$ ]] && (( DUR >= 1860 )) || { echo "Long-run duration must be >=1860."; exit 1; }
  CLIENT_DUR=$((DUR - 30))
  [ -f "$POSITIONS" ] || { echo "Create positions.txt with six position IDs, one per line."; exit 1; }
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

if [ "$KIND" = baseline ]; then
  D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_baseline_${POSITION}_r$REP"
else
  D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_longrun"
fi
[ ! -e "$D/session.json" ] || { echo "Session already exists; use a new folder/repetition."; exit 1; }
mkdir -p "$D"

# iperf3 servers
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

CTRL_PID=""; LOG_PID=""; CAP_PID=""
cleanup() {
  if [ -n "$CAP_PID" ]; then kill -TERM "$CAP_PID" 2>/dev/null || true; wait "$CAP_PID" 2>/dev/null || true; fi
  kill -TERM "$CTRL_PID" 2>/dev/null || true
  wait "$CTRL_PID" 2>/dev/null || true
  kill -TERM "$LOG_PID" 2>/dev/null || true
  wait "$LOG_PID" 2>/dev/null || true
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Clean and start controller
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
CTRL_PID=$!
sleep 2
kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

# Start the logger (long duration)
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

EXTRA=(--position "$POSITION" --rep "$REP")
[ "$KIND" = baseline ] || EXTRA+=(--positions "$POSITIONS")
python3 "$BASE_DIR/scripts/crosslayer_server.py" serve "$D" --kind "$KIND" \
  --duration "$((DUR - 3))" --wlan "$WLAN_IF" --controller-pid "$CTRL_PID" --logger-pid "$LOG_PID" \
  --bind "$AP_IP" --port "$API_PORT" --start-timeout "$START_TIMEOUT" "${EXTRA[@]}" \
  > "$D/crosslayer_stdout.txt" 2>&1 &
CAP_PID=$!
for ((i=0; i<100; i++)); do
  [ -f "$D/capture_ready" ] && break
  kill -0 "$CAP_PID" 2>/dev/null || { cat "$D/crosslayer_stdout.txt"; exit 1; }
  sleep 0.1
done
[ -f "$D/capture_ready" ] || { echo "Capture service did not become ready."; exit 1; }


echo "=================================================================="
echo " X-2 $KIND, controller ON  ->  $D"
echo " START NOW:"
echo "   A: python3 scripts/crosslayer_client.py throughput A --duration $CLIENT_DUR --server $AP_IP --api-port $API_PORT"
echo "   B: python3 scripts/crosslayer_client.py throughput B --duration $CLIENT_DUR --server $AP_IP --api-port $API_PORT"
echo " Windows: use python instead of python3. Start both within $START_TIMEOUT seconds."
echo ""
echo " Move B every 5 minutes. The script will print reminders."
echo " Record each actual arrival: python3 scripts/crosslayer_server.py mark POSITION --server $AP_IP --port $API_PORT"
echo "=================================================================="

# The AP clock service aligns the common window and prints five-minute reminders.
tail -f --pid="$CAP_PID" "$D/crosslayer_stdout.txt" || true
wait "$CAP_PID"
wait "$LOG_PID"

echo
echo "Raw results saved in $D"
if [ "$KIND" = baseline ]; then
  echo "Add $POSITION,$D to the position,folder baseline CSV (3 repetitions per position)."
else
  echo "Then: python3 analysis/week2.py --x2 $D --baselines logs/baselines.csv --plot"
fi
