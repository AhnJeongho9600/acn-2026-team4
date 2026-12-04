#!/bin/bash
# X-1  Cross-layer interaction: L-2 controller x fq_codel (under HTB & above HTB).
#
# Usage:
#   sudo ./scripts/measure_x1.sh <ctrl_on|ctrl_off> <fq_codel_off|fq_codel_above|fq_codel_under> <rep> [duration_s=600]
# The duration must cover the clients' iperf3 AND all 100 HTTP downloads: the queue
# setup and controller are removed when it ends.
# Press Enter on the AP after BOTH clients print "Done!" to end the session early;
# session.txt then has ended_by=enter (otherwise ended_by=duration).
# state.txt: COMPLETE after a full run, ABORTED after Ctrl-C (missing = failed early).
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
AP_IP=${AP_IP:-192.168.50.1}
HTTP_ROOT=${HTTP_ROOT:-/tmp/http_root}

CTRL=$1; FQ=$2; REP=$3; DUR=${4:-600}
if [[ ! "$CTRL" =~ ^(ctrl_on|ctrl_off)$ ]] || [[ ! "$FQ" =~ ^(fq_codel_off|fq_codel_above|fq_codel_under)$ ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <ctrl_on|ctrl_off> <fq_codel_off|fq_codel_above|fq_codel_under> <rep> [duration_s]"
  exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-1_${CTRL}_${FQ}_r${REP}"
mkdir -p "$D"
printf 'item=X-1\nctrl=%s\nfq=%s\nrep=%s\nduration_s=%s\nutc_offset=%s\n' \
  "$CTRL" "$FQ" "$REP" "$DUR" "$(date +%z)" > "$D/session.txt"

# Ensure iperf3 servers (5201 for A, 5202 for B) and HTTP server (8080, 100 x 2 MB segments)
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done
mkdir -p "$HTTP_ROOT"
if [ ! -f "$HTTP_ROOT/seg_100.bin" ]; then
  echo "Creating 100 x 2 MB segment files in $HTTP_ROOT..."
  for i in $(seq -w 1 100); do
    truncate -s 2M "$HTTP_ROOT/seg_${i}.bin"
  done
fi
ss -ltn "sport = :8080" | grep -q LISTEN || (
  python3 -m http.server 8080 --directory "$HTTP_ROOT" >/tmp/http_server.log 2>&1 &
)

# Clean any leftover qdiscs / ifb0
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
tc qdisc del dev "$WLAN_IF" clsact 2>/dev/null || true
ip link del ifb0 2>/dev/null || true

CTRL_PID=""
PID_TC_POLL=""
LOG_PID=""

cleanup() {
  tc -s qdisc show dev "$WLAN_IF" > "$D/tc_qdisc_end.log" 2>/dev/null || true
  tc -s class show dev "$WLAN_IF" > "$D/tc_class_end.log" 2>/dev/null || true
  if [ "$CTRL" = "ctrl_on" ] && [ "$FQ" = "fq_codel_above" ]; then
    tc -s qdisc show dev ifb0 >> "$D/tc_qdisc_end.log" 2>/dev/null || true
  fi
  [ -n "$PID_TC_POLL" ] && kill -TERM "$PID_TC_POLL" 2>/dev/null || true
  [ -n "$CTRL_PID" ] && kill -TERM "$CTRL_PID" 2>/dev/null || true
  [ -n "$LOG_PID" ] && kill -TERM "$LOG_PID" 2>/dev/null || true
  wait 2>/dev/null || true
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  tc qdisc del dev "$WLAN_IF" clsact 2>/dev/null || true
  ip link del ifb0 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'echo ABORTED > "$D/state.txt"; cleanup; exit 130' INT TERM

# Configure qdisc / controller for the selected combination
if [ "$CTRL" = "ctrl_off" ]; then
  if [ "$FQ" = "fq_codel_off" ]; then
    tc qdisc replace dev "$WLAN_IF" root pfifo_fast
  else
    tc qdisc replace dev "$WLAN_IF" root fq_codel
  fi
else
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!
  sleep 2
  kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

  if [ "$FQ" = "fq_codel_under" ]; then
    for pair in "1:10 10:" "1:20 20:" "1:30 30:"; do
      set -- $pair
      tc qdisc replace dev "$WLAN_IF" parent "$1" handle "$2" fq_codel
    done
  elif [ "$FQ" = "fq_codel_above" ]; then
    modprobe ifb numifbs=1 2>/dev/null || true
    ip link add ifb0 type ifb 2>/dev/null || true
    ip link set ifb0 up
    tc qdisc replace dev ifb0 root fq_codel
    # Redirect wlan0 egress once via fwmark guard (mark 99) so ifb0 reinjection enters wlan0 HTB without looping
    tc qdisc add dev "$WLAN_IF" clsact
    tc filter add dev "$WLAN_IF" egress prio 1 handle 99 fw action ok
    tc filter add dev "$WLAN_IF" egress prio 2 matchall action skbedit mark 99 pipe action mirred egress redirect dev ifb0
  fi
fi

{
  echo "=== Initial tc qdisc ==="
  tc -s qdisc show dev "$WLAN_IF"
  echo "=== Initial tc class ==="
  tc -s class show dev "$WLAN_IF"
  [ "$CTRL" = "ctrl_on" ] && [ "$FQ" = "fq_codel_above" ] && { echo "=== ifb0 ==="; tc -s qdisc show dev ifb0; }
} > "$D/tc_qdisc_start.log"

# Poll tc -s qdisc every second
(
  while true; do
    echo "=== $(date +%Y-%m-%dT%H:%M:%S.%N%z) ===" >> "$D/tc_qdisc_poll.log"
    tc -s qdisc show dev "$WLAN_IF" >> "$D/tc_qdisc_poll.log"
    sleep 1
  done
) &
PID_TC_POLL=$!

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
echo "started_epoch=$(date +%s.%N)" >> "$D/session.txt"
sleep 2

echo "=================================================================="
echo " X-1 [$CTRL / $FQ] r$REP  ->  $D"
echo " START NOW on Client A and Client B:"
echo "   bash ./scripts/measure_x1_client.sh <A/B>"
echo " Logging for up to $DUR s. Press Enter here after BOTH clients print 'Done!'"
echo " to end the session early (Ctrl-C aborts)."
echo "=================================================================="

# Enter stops logger.sh with TERM; it then finishes the frame capture and its
# busy summary as at a normal end. Read status >128 = timeout; 1..128 = no
# usable stdin, so just wait for the duration.
ENDED_BY=duration
while kill -0 "$LOG_PID" 2>/dev/null; do
  rc=0; read -r -t 1 _ || rc=$?
  if [ "$rc" = 0 ]; then
    ENDED_BY=enter
    echo "Ending session early..."
    kill -TERM "$LOG_PID" 2>/dev/null || true
    break
  elif [ "$rc" -le 128 ]; then
    sleep 1
  fi
done
wait "$LOG_PID" || true
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo "ended_by=$ENDED_BY" >> "$D/session.txt"
echo COMPLETE > "$D/state.txt"
cleanup

echo
echo "Finished: $D"
echo "Copy iperf3_A.txt, iperf3_B.txt, ping_B.txt, and http_times_A.txt / http_times_B.txt into $D"
