# ACN Team 4

## How to start/stop the AP

### Start the AP
To start AP, it's needed to know both AP interface and USB tethering interface, using `ip -br link` command.
Example output:
```bash

```

Then can editing `config/general.conf`:
- `WLAN_IF="wlp0s20f3"` replace with the AP interface
- `WAN_IF="usb0"` replace with the tethering interface

Additionnaly, can edit Client A/B MAC & IP addresses.

Finally, run `sudo ./config/start_ap.sh` to launch the AP.

### How to properly stop the AP

To properly stop AP (and restore back initial network configuration), just run `sudo ./config/stop_ap.sh`. It will revert all changes made by the start_ap.sh script.

## P-1 Measuring

Before launching measurement, on the Client (B for instance), follow theses two steps:
- **Step 1:** `nmcli -t -f SSID dev wifi list --rescan yes | grep -vc '^ACN-Team4-NEW$'` -> this will print the BSSs count
- **Step 2:** `iperf3 -c 192.168.50.1 -R -t 3600` -> Start downloading from server to generate traffic

To launch the measurement, we need two terminals on the AP laptop:
- **Terminal 1:** `sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_P-1_walk_r<round> 3600` -> start the automatic logging into the appropriate **logs/** subfolder
- **Terminal 2:** `./scripts/measure_p1.py` -> get the live measurements (time, current rssi, 5s avg, 60s avg, tx bitrate and MCS)

Now, start walking away and look the values changing into Terminal 2.

To end measurements, close both processes on AP laptop by doing **^C** in Terminals 1 and 2.
By ending Terminal 1, it will print the computed **Busy (%)** under the `busy_pct=` message.
Also do **^C** on the client to end the download.

Finally, generate staircase graph by typing `python3 -B analysis/week1.py --plot report/P-1_staircase.png` .

## N-1 Forwarding Delay

Measure the forwarding delay of ICMP ping replies through the AP by capturing on both the upstream (WAN) and WLAN interfaces simultaneously.

### Idle condition (3 reps)

On the **AP** (1 terminal):
```bash
sudo ./scripts/n1_session.sh idle <rep> 65
```

On **Client A**:
```bash
ping -i 0.1 -c 650 8.8.8.8 | tee ping_A.txt
```

After the script finishes, copy `ping_A.txt` into the session folder printed by the script.

### Download condition (3 reps)

On **Client A** (2 terminals):
```bash
# Terminal 1: start the download first
iperf3 -c 192.168.50.1 -p 5201 -R -t 120 | tee iperf3_A.txt
# Terminal 2: then ping
ping -i 0.1 -c 650 8.8.8.8 | tee ping_A.txt
```

On the **AP**:
```bash
sudo ./scripts/n1_session.sh download <rep> 65
```

Copy `ping_A.txt` and `iperf3_A.txt` into the session folder.

### Analysis

```bash
python3 -B analysis/week2.py --n1 logs/<session_folder>   # single session
python3 -B analysis/week2.py                               # all Week-2 results
```

## N-2 MTU Reduction

Reduce the WLAN MTU and observe fragmentation vs Path MTU Discovery.

### Measuring (3 reps per MTU: 1280 and 576)

On the **AP**:
```bash
sudo ./scripts/n2_session.sh 1280 <rep> 65
# or
sudo ./scripts/n2_session.sh 576 <rep> 65
```

When the script prints START, on **Client A** download from an external server (limit ~50 MB):
```bash
curl -o /dev/null http://proof.ovh.net/files/10Mb.dat
```

Copy `iperf3_A.txt` into the session folder (if applicable). The script automatically restores MTU to its original value.

### Analysis

```bash
python3 -B analysis/week2.py --n2 logs/<session_folder>
```

## T-1 Buffer Sizing

Measure RTT idle vs download with `pfifo_fast` and `fq_codel` to compute the buffer size.

### Measuring (3 reps per combination: 2 qdiscs × 2 conditions = 4 combos × 3 reps = 12 runs)

On the **AP**:
```bash
sudo ./scripts/t1_session.sh pfifo_fast idle <rep>
sudo ./scripts/t1_session.sh pfifo_fast download <rep>
sudo ./scripts/t1_session.sh fq_codel idle <rep>
sudo ./scripts/t1_session.sh fq_codel download <rep>
```

On **Client A** (follow the instructions printed by the script):
- **Idle:** `ping -i 0.1 -c 650 192.168.50.1 | tee ping_A.txt`
- **Download:** start `iperf3 -c 192.168.50.1 -p 5201 -R -t 120 | tee iperf3_A.txt` first, then `ping -i 0.1 -c 650 192.168.50.1 | tee ping_A.txt`

Copy `ping_A.txt` (and `iperf3_A.txt` if download) into the session folder.

### Analysis

```bash
python3 -B analysis/week2.py --t1 logs/<session_folder>   # single session
python3 -B analysis/week2.py --plot-t1 report/T-1_rtt.png  # RTT comparison plot
```

## T-3 Throughput and Airtime Fairness

Measure Jain's fairness index and airtime fairness with A+B concurrent TCP flows, controller off and on.

### Measuring (3 reps per mode)

On the **AP**:
```bash
sudo ./scripts/t3_session.sh ctrl_off <rep>
sudo ./scripts/t3_session.sh ctrl_on <rep>
```

When it prints START, on **Client A** and **Client B** simultaneously:
```bash
# Client A:
iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt
# Client B:
iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
```

Copy `iperf3_A.txt` and `iperf3_B.txt` into the session folder.

### Analysis

```bash
python3 -B analysis/week2.py --t3 logs/<session_folder>
```

## X-1 Cross-Layer (Controller × fq_codel)

Measure aggregate throughput, RTT, and HTTP segment time under 4 combinations of L-2 controller and fq_codel.

### Preparation: generate HTTP segments (once)

On the **AP**:
```bash
./scripts/http_segments.sh 100 2097152
```
This creates 100 × 2 MB segments in `/tmp/http_root/segments/`.

### Measuring (3 reps per combination: 4 combos = 12 runs)

On the **AP**:
```bash
# 1) No controller, pfifo_fast (baseline)
sudo ./scripts/x1_session.sh ctrl_off pfifo_fast above <rep>

# 2) No controller, fq_codel
sudo ./scripts/x1_session.sh ctrl_off fq_codel above <rep>

# 3) Controller on, pfifo_fast (HTB only)
sudo ./scripts/x1_session.sh ctrl_on pfifo_fast above <rep>

# 4) Controller on, fq_codel under HTB
sudo ./scripts/x1_session.sh ctrl_on fq_codel above <rep>
```

When it prints START, on **Client A** and **Client B** simultaneously:
```bash
# Client A (3 terminals):
iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt
ping -i 0.1 -c 700 192.168.50.1 | tee ping_A.txt
./scripts/http_fetch.sh 100 | tee http_A.txt

# Client B:
iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
./scripts/http_fetch.sh 100 | tee http_B.txt
```

Copy all output files (`iperf3_A.txt`, `iperf3_B.txt`, `ping_A.txt`, `http_A.txt`, `http_B.txt`) into the session folder.

### Analysis

```bash
python3 -B analysis/week2.py --x1 logs/<session_folder>
```

## X-2 Long Run (30 minutes)

30-minute continuous measurement with L-2 controller ON, moving B to a new position every 5 minutes.

### Measuring (1 run)

On the **AP**:
```bash
sudo ./scripts/x2_session.sh
```

When it prints START, on **Client A** and **Client B** simultaneously:
```bash
# Client A:
iperf3 -c 192.168.50.1 -p 5201 -R -t 1830 | tee iperf3_A.txt
# Client B:
iperf3 -c 192.168.50.1 -p 5202 -R -t 1830 | tee iperf3_B.txt
```

Every 5 minutes the script will print a move reminder. Move B to the next predetermined position and record the move in a file `moves.txt` inside the session folder:
```
<epoch_seconds> <position_name>
```
(Use `date +%s` to get the epoch seconds at the moment of the move.)

Copy `iperf3_A.txt`, `iperf3_B.txt`, and `moves.txt` into the session folder.

### Analysis

```bash
python3 -B analysis/week2.py --x2 logs/<session_folder>
python3 -B analysis/week2.py --plot-x2 report/X-2_timeseries.png
```

## Full Analysis (all weeks)

```bash
python3 -B analysis/week1.py --plot report/P-1_staircase.png   # Week 1
python3 -B analysis/week2.py                                    # Week 2
```
