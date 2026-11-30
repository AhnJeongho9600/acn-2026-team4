#!/bin/bash
apt update && apt upgrade -y
apt install -y iw net-tools dnsmasq network-manager iptables hostapd iperf3 \
  tcpdump tshark curl python3 python3-pip