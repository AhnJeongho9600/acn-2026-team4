#!/bin/bash
# X-2  Long run: L-2 controller ON, A and B downloading concurrently for 30 minutes;
#      B moves to a predetermined position every 5 minutes.
#
# Usage:
#   sudo ./scripts/measure_x2.sh baseline <position> <rep> [duration_s=90]
#   sudo ./scripts/measure_x2.sh longrun [positions=P1,P2,P1,P2,P1,P2] [duration_s=1860]
# Clients (A and B together, right after START):
#   bash ./scripts/measure_x2_client.sh <A|B> 75      # baseline (60 s window + margin)
#   bash ./scripts/measure_x2_client.sh <A|B> 1830    # long run (1800 s window + margin)
# Long run: every 300 s the script asks to move B; press Enter here when B has
# ARRIVED at the next position. moves.txt gets "epoch position" per line (the
# first line is the start position), one line per visit.
# AP logs, every second: station_dump/survey_dump/tc_qdisc/tc_class + airtime_capture
# (logger.sh), tcp_ss.txt (ss -ti of the iperf3 flows: cwnd, rtt, retransmits) and
# controller_log.csv.
# state.txt: COMPLETE after a full run, MOVES_MISSING if not every move was recorded,
# ABORTED after Ctrl-C or a controller failure (missing = failed early).
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
AP_IP=${AP_IP:-192.168.50.1}
MOVE_EVERY=300

usage() {
  echo "Usage: sudo $0 baseline <position> <rep> [duration_s=90]"
  echo "       sudo $0 longrun [positions=P1,P2,P1,P2,P1,P2] [duration_s=1860]"
  exit 1
}

MODE=${1:-}
if [ "$MODE" = baseline ]; then
  POSLIST=${2:-}; REP=${3:-}; DUR=${4:-90}; CLIENT_DUR=75
  [[ "$POSLIST" =~ ^[A-Za-z0-9_.-]+$ && "$REP" =~ ^[1-9][0-9]*$ ]] || usage
  NAME="baseline_${POSLIST}_r${REP}"
elif [ "$MODE" = longrun ]; then
  POSLIST=${2:-P1,P2,P1,P2,P1,P2}; REP=1; DUR=${3:-1860}; CLIENT_DUR=1830
  [[ "$POSLIST" =~ ^[A-Za-z0-9_.-]+(,[A-Za-z0-9_.-]+){5}$ ]] || { echo "Need six positions in visit order, e.g. P1,P2,P1,P2,P1,P2"; usage; }
  NAME="longrun_r${REP}"
else
  usage
fi
[[ "$DUR" =~ ^[0-9]+$ ]] && (( DUR > CLIENT_DUR )) || { echo "duration_s must be > $CLIENT_DUR"; usage; }
IFS=, read -r -a POS <<< "$POSLIST"
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-2_${NAME}"
mkdir "$D" || { echo "$D already exists; wait one minute and retry"; exit 1; }
printf 'item=X-2\nmode=%s\npositions=%s\nrep=%s\nduration_s=%s\nclient_duration_s=%s\nutc_offset=%s\n' \
  "$MODE" "$POSLIST" "$REP" "$DUR" "$CLIENT_DUR" "$(date +%z)" > "$D/session.txt"

# Ensure iperf3 servers (5201 for A, 5202 for B)
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

# Clean any leftover qdiscs / ifb0 (e.g. from an X-1 run)
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
tc qdisc del dev "$WLAN_IF" clsact 2>/dev/null || true
ip link del ifb0 2>/dev/null || true

CTRL_PID=""
PID_SS_POLL=""
LOG_PID=""

cleanup() {
  tc -s qdisc show dev "$WLAN_IF" > "$D/tc_qdisc_end.log" 2>/dev/null || true
  tc -s class show dev "$WLAN_IF" > "$D/tc_class_end.log" 2>/dev/null || true
  [ -n "$PID_SS_POLL" ] && kill -TERM "$PID_SS_POLL" 2>/dev/null || true
  [ -n "$CTRL_PID" ] && kill -TERM "$CTRL_PID" 2>/dev/null || true
  [ -n "$LOG_PID" ] && kill -TERM "$LOG_PID" 2>/dev/null || true
  wait 2>/dev/null || true
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'echo ABORTED > "$D/state.txt"; cleanup; exit 130' INT TERM

# Same L-2 controller as L-2 / T-3 / A-2 / X-1 ctrl_on (HTB under the controller)
python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
CTRL_PID=$!
sleep 2
kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

{
  echo "=== Initial tc qdisc ==="
  tc -s qdisc show dev "$WLAN_IF"
  echo "=== Initial tc class ==="
  tc -s class show dev "$WLAN_IF"
} > "$D/tc_qdisc_start.log"

# Transport layer: TCP state of the iperf3 flows (AP = sender with -R) every second
(
  while true; do
    echo "=== $(date +%Y-%m-%dT%H:%M:%S.%N%z) ===" >> "$D/tcp_ss.txt"
    ss -tin state established '( sport = :5201 or sport = :5202 )' >> "$D/tcp_ss.txt"
    sleep 1
  done
) &
PID_SS_POLL=$!

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
echo "started_epoch=$(date +%s.%N)" >> "$D/session.txt"
sleep 2

echo "=================================================================="
echo " X-2 [$MODE] controller ON  ->  $D"
echo " B must be at ${POS[0]} now."
echo " START NOW on Client A and Client B:"
echo "   bash ./scripts/measure_x2_client.sh <A/B> $CLIENT_DUR"
if [ "$MODE" = longrun ]; then
  echo " Every $MOVE_EVERY s you will be asked to move B; press Enter here when B has ARRIVED."
fi
echo " Logging for $DUR s (Ctrl-C aborts)."
echo "=================================================================="

# Position timeline: first line = start position, then one line per recorded arrival.
START=$(date +%s)
printf '%s %s\n' "$(date +%s.%N)" "${POS[0]}" > "$D/moves.txt"
NEXT=1; PENDING=""
# Read status >128 = timeout; 1..128 = no usable stdin, so just wait.
while kill -0 "$LOG_PID" 2>/dev/null; do
  if ! kill -0 "$CTRL_PID" 2>/dev/null; then
    echo "Controller stopped unexpectedly; see $D/controller_stdout.txt"
    echo ABORTED > "$D/state.txt"; cleanup; exit 1
  fi
  if [ "$MODE" = longrun ] && [ -z "$PENDING" ] && (( NEXT < ${#POS[@]} )) &&
     (( $(date +%s) - START >= NEXT * MOVE_EVERY )); then
    PENDING=${POS[$NEXT]}
    echo "$(date +%T)  MOVE B to $PENDING now; press Enter here when B has arrived."
  fi
  rc=0; read -r -t 1 _ || rc=$?
  if [ "$rc" = 0 ]; then
    if [ -n "$PENDING" ]; then
      printf '%s %s\n' "$(date +%s.%N)" "$PENDING" >> "$D/moves.txt"
      echo "$(date +%T)  recorded: B at $PENDING"
      PENDING=""; NEXT=$((NEXT+1))
    else
      echo "(no move pending; Enter ignored)"
    fi
  elif [ "$rc" -le 128 ]; then
    sleep 1
  fi
done
wait "$LOG_PID" || true
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
MOVES=$(wc -l < "$D/moves.txt")
echo "moves_recorded=$MOVES" >> "$D/session.txt"
if [ "$MOVES" = "${#POS[@]}" ]; then
  echo COMPLETE > "$D/state.txt"
else
  echo MOVES_MISSING > "$D/state.txt"
  echo "WARNING: only $MOVES of ${#POS[@]} positions recorded in moves.txt"
fi
cleanup

echo
echo "Finished: $D ($(cat "$D/state.txt"))"
echo "Copy iperf3_A.txt, iperf3_B.txt, ping_B.txt and bsss.txt into $D"
