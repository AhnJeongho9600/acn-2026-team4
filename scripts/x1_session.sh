#!/bin/bash
# X-1  Cross-layer: 4 combinations of L-2 controller and fq_codel (on/off x on/off).
#
# Usage:
#   sudo ./scripts/x1_session.sh <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> <htb_placement> <rep> [duration_s=85]
#
# htb_placement: "above" (fq_codel under HTB, default) or "below" (fq_codel above HTB).
#   - When ctrl=off, there is no HTB; fq_codel still occupies the selected stage.
#   - "above": IFB pfifo_fast -> WLAN HTB -> fq_codel leaves.
#   - "below": IFB fq_codel -> WLAN HTB -> pfifo_fast leaves.
# fq_codel cannot have an HTB child. The reverse placement uses an upstream IFB;
# both placements/control conditions keep that same extra hop for comparison.
#
# When it prints START, run both timestamped clients together:
#   A: python3 scripts/crosslayer_client.py throughput A --duration 70
#   B: python3 scripts/crosslayer_client.py throughput B --duration 70
# Then, while this AP session is STILL active, start both HTTP clients together:
#   A: python3 scripts/crosslayer_client.py http A
#   B: python3 scripts/crosslayer_client.py http B
# (Windows: use python instead of python3.) Raw text/results are uploaded to the
# same AP folder and retained on each client. A also measures ping during iperf3.
# Choose duration_s long enough for both phases (e.g. 900); 85 is only the legacy
# default. An overrun/failed download is marked invalid, never treated as a result.
# Run: python3 analysis/week2.py --x1 logs/<session_folder>
# Full comparison: python3 analysis/week2.py --x1 logs --plot
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
AP_IP=${AP_IP:-192.168.50.1}
IFB_IF=${IFB_IF:-ifb_x1}
API_PORT=${API_PORT:-8765}
source "$BASE_DIR/scripts/x1_queues.sh"

CTRL=$1; QDISC=$2; PLACEMENT=${3:-above}; REP=$4; DUR=${5:-85}
if [[ "$CTRL" != ctrl_off && "$CTRL" != ctrl_on ]] || \
   [[ "$QDISC" != pfifo_fast && "$QDISC" != fq_codel ]] || \
   [[ "$PLACEMENT" != above && "$PLACEMENT" != below ]] || \
   ! [[ "$REP" =~ ^[0-9]+$ && "$DUR" =~ ^[0-9]+$ ]] || (( DUR < 80 )); then
  echo "Usage: sudo $0 <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> <above|below> <rep> [duration_s]"
  exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-1_${CTRL}_${QDISC}_${PLACEMENT}_r${REP}"
[ ! -e "$D/session.json" ] || { echo "Session already exists; use a new repetition."; exit 1; }
mkdir -p "$D"
x1_preflight "$WLAN_IF" "$IFB_IF"

# iperf3 servers
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

# Clean qdisc
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true

CTRL_PID=""; LOG_PID=""; CAP_PID=""
cleanup() {
  for pid in "$CAP_PID" "$LOG_PID"; do
    if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
  x1_remove_queues "$WLAN_IF" "$IFB_IF"
  if [ -n "$CTRL_PID" ]; then
    kill -TERM "$CTRL_PID" 2>/dev/null || true
    wait "$CTRL_PID" 2>/dev/null || true
    CTRL_PID=""
  fi
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

if [ "$CTRL" = ctrl_on ]; then
  # Controller sets up HTB; we may need to add fq_codel as leaf qdiscs
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!
  sleep 2
  kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

fi

# Configure real, distinct placements. Setup failure aborts this condition;
# cleanup removes only this session's IFB/redirect and restores the root qdisc.
x1_install_queues "$WLAN_IF" "$IFB_IF" "$CTRL" "$QDISC" "$PLACEMENT"

# Record qdisc state
tc -s qdisc show dev "$WLAN_IF" > "$D/qdisc_initial.txt"
tc -s class show dev "$WLAN_IF" >> "$D/qdisc_initial.txt" 2>/dev/null || true
echo "qdisc: $(tc qdisc show dev "$WLAN_IF" | head -1)"

# Start the logger
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
sleep 2

# AP timestamps, actual queue validation, and additional network/transport logs.
# This does not change logger.sh or add a new interactive termination mode.
python3 "$BASE_DIR/scripts/crosslayer_server.py" serve "$D" --kind x1 \
  --duration "$((DUR - 3))" --wlan "$WLAN_IF" --ifb "$IFB_IF" \
  --ctrl "$CTRL" --qdisc "$QDISC" --placement "$PLACEMENT" --rep "$REP" \
  --controller-pid "${CTRL_PID:-0}" --logger-pid "$LOG_PID" --bind "$AP_IP" --port "$API_PORT" \
  > "$D/crosslayer_stdout.txt" 2>&1 &
CAP_PID=$!
for ((i=0; i<100; i++)); do
  [ -f "$D/capture_ready" ] && break
  kill -0 "$CAP_PID" 2>/dev/null || { cat "$D/crosslayer_stdout.txt"; exit 1; }
  sleep 0.1
done
[ -f "$D/capture_ready" ] || { echo "Capture service did not become ready."; exit 1; }

echo "=================================================================="
echo " X-1 $CTRL + $QDISC ($PLACEMENT), r$REP  ->  $D"
echo " START NOW:"
echo "   A: python3 scripts/crosslayer_client.py throughput A --duration 70 --server $AP_IP --api-port $API_PORT"
echo "   B: python3 scripts/crosslayer_client.py throughput B --duration 70 --server $AP_IP --api-port $API_PORT"
echo " Then both: python3 scripts/crosslayer_client.py http A|B --server $AP_IP --api-port $API_PORT"
echo " Windows: use python instead of python3."
echo " (logging for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

tail -f --pid="$CAP_PID" "$D/crosslayer_stdout.txt" || true
wait "$CAP_PID"
wait "$LOG_PID"

echo
echo "Client raw text and calibrated results were saved into $D"
echo "Then: python3 analysis/week2.py --x1 $D"
