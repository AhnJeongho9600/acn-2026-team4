#!/bin/bash
# N-2  MTU reduction: fragmentation vs PMTUD.
#
# Reduces the WLAN MTU to the specified value, captures on both interfaces
# while client A downloads from an external server, then restores MTU to 1500.
#
# Usage:
#   sudo ./scripts/n2_session.sh <1280|576> <rep> [duration_s=65]
#
# Before running:
#   1) Ensure the AP is up (config/start_ap.sh)
#   2) On client A, prepare a download command (DON'T start yet):
#      wget -O /dev/null http://speedtest.tele2.net/10MB.zip   (or any public large file)
#      or: curl -o /dev/null http://proof.ovh.net/files/10Mb.dat
#
# When the script prints START, begin the download on A.
# The script captures packets on upstream and wlan to check fragmentation vs DF+ICMP Frag Needed.
# Limit download to ~50 MB to save mobile data.
#
# After captures finish:
#   python3 analysis/week2.py --n2 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}
WAN_IF=${WAN_IF:-enx3ea1f978b220}

MTU=$1; REP=$2; DUR=${3:-65}
if [[ "$MTU" != 1280 && "$MTU" != 576 ]] || ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <1280|576> <rep> [duration_s]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_N-2_mtu${MTU}_r${REP}"
mkdir -p "$D"

# Record original MTU
ORIG_MTU=$(ip link show "$WLAN_IF" | grep -oP 'mtu \K[0-9]+')
echo "Original MTU: $ORIG_MTU" > "$D/mtu_info.txt"
echo "Test MTU: $MTU" >> "$D/mtu_info.txt"

# Check upstream MTU
UPSTREAM_MTU=$(ip link show "$WAN_IF" | grep -oP 'mtu \K[0-9]+')
echo "Upstream MTU ($WAN_IF): $UPSTREAM_MTU" >> "$D/mtu_info.txt"

# Set reduced MTU
ip link set dev "$WLAN_IF" mtu "$MTU"
echo "WLAN MTU set to $MTU"

# Capture all IP traffic (not just ICMP, to see fragmentation and PMTUD)
tcpdump -i "$WAN_IF"  -w "$D/upstream_capture.pcap" -s 128 'ip' 2>"$D/tcpdump_wan.log" &
PID_WAN=$!
tcpdump -i "$WLAN_IF" -w "$D/wlan_capture.pcap" -s 128 'ip' 2>"$D/tcpdump_wlan.log" &
PID_WLAN=$!
sleep 1

# Start the logger in the background
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!

cleanup() {
  kill -TERM $PID_WAN $PID_WLAN 2>/dev/null || true
  wait $PID_WAN $PID_WLAN 2>/dev/null || true
  kill -TERM $LOG_PID 2>/dev/null || true
  wait $LOG_PID 2>/dev/null || true
  # Restore original MTU
  ip link set dev "$WLAN_IF" mtu "$ORIG_MTU" 2>/dev/null || ip link set dev "$WLAN_IF" mtu 1500
  echo "MTU restored to $ORIG_MTU"
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'cleanup; exit 130' INT TERM

echo "=================================================================="
echo " N-2 MTU=$MTU, r$REP  ->  $D"
echo " START NOW on A: download from an external server (limit ~50 MB)"
echo "   e.g.: curl -o /dev/null http://proof.ovh.net/files/10Mb.dat"
echo " (capturing for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

wait $LOG_PID || true
cleanup

echo
echo "Next: python3 analysis/week2.py --n2 $D"
