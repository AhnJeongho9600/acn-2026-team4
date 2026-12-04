#!/bin/bash
echo "Current date: $(date +%Y-%m-%d_%H%M)"
echo "BSSs count: $(nmcli -t -f SSID dev wifi list --rescan yes | grep -vc '^ACN-Team4-NEW$')"