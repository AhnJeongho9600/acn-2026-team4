#!/bin/bash

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <exp (N-1, N-2, ...)>"
    exit 1
fi

for dirname in $(ls -d ./*$1*); do
    busy_pct=$(grep -oE "busy_pct=[0-9.]+" $dirname/airtime_capture.txt)
    bsss=$(grep -oE "BSSs count: [0-9.]+" $dirname/bsss.txt)
    echo "$dirname: $busy_pct / $bsss";
done