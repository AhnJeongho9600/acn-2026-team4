#!/bin/bash
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
WAN_IF=${WAN_IF:-enx3ea1f978b220}

MTU=$1; REP=$2; DUR=${3:-65}; TARGET=${4:-8.8.8.8}
if [[ "$MTU" != 1500 && "$MTU" != 1280 && "$MTU" != 576 ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <MTU: 1500 | 1280 | 576> <rep> [duration_s] [target_ip]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_N-2_MTU${MTU}_r${REP}"
mkdir -p "$D"

WLAN_MTU=$(ip link show "$WLAN_IF" | grep -oP 'mtu \K[0-9]+')
echo "Original WLAN MTU: $WLAN_MTU" > "$D/mtu_info.txt"
WAN_MTU=$(ip link show "$WAN_IF" | grep -oP 'mtu \K[0-9]+')
echo "Original WAN MTU: $WAN_MTU" >> "$D/mtu_info.txt"
echo "Test WLAN MTU: $MTU" >> "$D/mtu_info.txt"

ip link set dev "$WLAN_IF" mtu "$MTU"
echo "WLAN MTU set to $MTU"

tcpdump -i "$WAN_IF" -s 0 -nnvv > "$D/tcpdump_wan.log" &
PID_WAN=$!
tcpdump -i "$WLAN_IF" -s 0 -nnvv >"$D/tcpdump_wlan.log" &
PID_WLAN=$!
sleep 1

"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  kill -TERM $PID_WAN $PID_WLAN 2>/dev/null || true
  wait $PID_WAN $PID_WLAN 2>/dev/null || true
  kill -TERM $LOG_PID 2>/dev/null || true
  wait $LOG_PID 2>/dev/null || true

  ip link set dev "$WLAN_IF" mtu "$WLAN_MTU" 2>/dev/null || ip link set dev "$WLAN_IF" mtu 1500
  echo "MTU restored to $WLAN_MTU"

  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "========================================================================"
echo "N-1 measurement: (MTU=$MTU ; ROUND: $REP ; DURATION=$DUR)"
echo "Now start the external download on Client A: curl.exe -o NUL https://sin1-sgp.speedtest.network.ovh.net/files/10Mb.dat > curl_A.txt 2>&1"
echo "Launch on Client A: (Windows: ping -n 70 8.8.8.8 / Linux: ping -i 0.1 -c $((DUR * 10)) $TARGET)"
echo "========================================================================"

wait $LOG_PID || true
cleanup

echo "Finished: \"$D\""
