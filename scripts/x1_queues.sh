#!/bin/bash
# X-1 queue placement helpers, sourced by x1_session.sh (not a new controller).
# Placement names follow the PDF: under = fq_codel UNDER HTB (as HTB leaves);
# above = fq_codel ABOVE HTB (before it, on an IFB). fq_codel cannot contain an
# HTB child on one interface, so "above" needs the separate IFB stage.
#
# Every run uses the SAME IFB diversion before the WLAN root:
#   under: WLAN egress hook -> IFB pfifo_fast -> WLAN HTB -> fq_codel leaves
#   above: WLAN egress hook -> IFB fq_codel  -> WLAN HTB -> pfifo_fast leaves
#   none : placement does not apply (fq_codel off, or controller off). With
#          ctrl_off + fq_codel, fq_codel is the WLAN root, as in T-1.
# The IFB driver reinjects egress traffic through the original WLAN qdisc and
# sets skb_iif to the IFB. An explicit pass rule for that input device prevents
# redirecting the returned packet again. No IP address or server changes.
# Keep this extra hop in control-off/fq-off runs too; do not mix old no-IFB runs
# into the factorial comparison.

X1_IFB_CREATED=0
X1_CLSACT_CREATED=0

# Refuse an existing IFB/redirect setup so another session's rules stay intact.
x1_preflight() {
  local dev=$1 ifb=$2
  if ip link show dev "$ifb" >/dev/null 2>&1; then
    echo "ERROR: $ifb already exists; inspect the previous session before reusing it." >&2
    return 1
  fi
  # Do not replace filters owned by another application/session.
  if tc qdisc show dev "$dev" | grep -Eq 'qdisc (clsact|ingress) '; then
    echo "ERROR: $dev already has ingress/clsact rules; refusing to overwrite them." >&2
    return 1
  fi
}

# Select the fq_codel stage; when fq_codel is OFF both stages use pfifo_fast.
x1_install_queues() {
  local dev=$1 ifb=$2 ctrl=$3 qdisc=$4 placement=$5 leaf=pfifo_fast upstream=pfifo_fast
  if [ "$qdisc" = fq_codel ]; then
    if [ "$placement" = above ]; then upstream=fq_codel; else leaf=fq_codel; fi
  fi
  # The existing L-2 controller creates HTB and keeps updating the same WLAN
  # classes. Its bitrate reading, cap calculation, and MAC/IP matching are intact.
  if [ "$ctrl" = ctrl_on ]; then
    for handle in 10 20 30; do
      tc qdisc replace dev "$dev" parent "1:$handle" "$leaf"
    done
  else
    tc qdisc replace dev "$dev" root "$leaf"
  fi

  # IFB provides the separate queue stage before the WLAN root qdisc.
  ip link add name "$ifb" type ifb
  X1_IFB_CREATED=1
  ip link set dev "$ifb" mtu "$(cat "/sys/class/net/$dev/mtu")" up
  tc qdisc replace dev "$ifb" root "$upstream"
  tc qdisc add dev "$dev" clsact
  X1_CLSACT_CREATED=1
  tc filter add dev "$dev" egress protocol all pref 1 flower indev "$ifb" action pass
  tc filter add dev "$dev" egress protocol all pref 2 matchall \
    action mirred egress redirect dev "$ifb"
}

x1_remove_queues() {
  local dev=$1 ifb=$2
  # Remove the redirection first so packets cannot be sent into a deleted IFB.
  if [ "$X1_CLSACT_CREATED" = 1 ]; then
    tc qdisc del dev "$dev" clsact 2>/dev/null || true
    X1_CLSACT_CREATED=0
  fi
  if [ "$X1_IFB_CREATED" = 1 ]; then
    ip link del dev "$ifb" 2>/dev/null || true
    X1_IFB_CREATED=0
  fi
}
