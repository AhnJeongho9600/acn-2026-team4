#!/usr/bin/env python3
"""Week-2 results (N-1, N-2, T-1, T-3, X-1, X-2) recomputed from the raw logs in logs/.

Usage (from the repo root):
    python3 analysis/week2.py                       # print all Week-2 values
    python3 analysis/week2.py --n1 logs/<folder>     # single N-1 session
    python3 analysis/week2.py --t1 logs/<folder>     # single T-1 session
    python3 analysis/week2.py --t3 logs/<folder>     # single T-3 session
    python3 analysis/week2.py --x1 logs/<folder>     # single X-1 session
    python3 analysis/week2.py --x2 logs/<folder>     # single X-2 session
    python3 analysis/week2.py --n2 logs/<folder>     # single N-2 session
    python3 analysis/week2.py --plot-t1 report/t1_rtt.png   # T-1 RTT comparison plot
    python3 analysis/week2.py --plot-x2 report/x2_timeseries.png  # X-2 time series plot

Inputs:
  logs/<date>_<time>_<item>_<condition>_r<N>/  (from scripts/*_session.sh + scripts/logger.sh)
    station_dump.txt, survey_dump.txt, tc_qdisc.txt, tc_class.txt
    upstream_capture.pcap, wlan_capture.pcap  (N-1, N-2)
    ping_A.txt              (N-1, T-1, X-1)
    iperf3_A.txt, iperf3_B.txt  (T-1 download, T-3, X-1, X-2)
    http_A.txt, http_B.txt  (X-1 HTTP segments)
    controller_log.csv      (T-3 ctrl_on, X-1 ctrl_on, X-2)
    moves.txt               (X-2)
"""
import argparse
import os
import re
import statistics
import sys

# ---- Re-use helpers from week1 ----
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from week1 import (
    find_sessions, read_station_dump, airtime, mean_bitrate,
    iperf_mbps, iperf_file, busy_pct, mean_var, fmt,
    MAC_A, MAC_B, FOLDER_RE
)

# Extended regex for Week-2 folder names
FOLDER_RE2 = re.compile(
    r"^(\d{4}-\d{2}-\d{2})_(\d{4})_(N-1|N-2|T-1|T-3|X-1|X-2)_(.+)_r(\d+)$"
)
FOLDER_RE2_X2 = re.compile(
    r"^(\d{4}-\d{2}-\d{2})_(\d{4})_(X-2)_(.+)$"
)


def find_sessions_w2(logs):
    """Week-2 sessions: {(item, condition, rep): folder path}."""
    sessions = {}
    for name in sorted(os.listdir(logs)):
        path = os.path.join(logs, name)
        if not os.path.isdir(path):
            continue
        m = FOLDER_RE2.match(name)
        if m:
            _, _, item, cond, rep = m.groups()
            sessions[(item, cond, int(rep))] = path
            continue
        m = FOLDER_RE2_X2.match(name)
        if m:
            _, _, item, cond = m.groups()
            sessions[(item, cond, 1)] = path
    return sessions


# ================================================================ N-1
def parse_ping(path):
    """Parse ping output -> list of RTT in ms."""
    rtts = []
    if not os.path.exists(path):
        return rtts
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.search(r"time[=<]\s*([\d.]+)\s*ms", line)
            if m:
                rtts.append(float(m.group(1)))
    return rtts


def parse_pcap_icmp(pcap_path):
    """Extract ICMP echo-reply packets from a pcap using tshark.
    Returns list of (epoch_s, icmp_seq, ip_id, length)."""
    import subprocess
    if not os.path.exists(pcap_path):
        return []
    try:
        out = subprocess.run(
            ["tshark", "-r", pcap_path, "-T", "fields",
             "-e", "frame.time_epoch", "-e", "icmp.seq", "-e", "ip.id", "-e", "frame.len",
             "-Y", "icmp.type == 0"],
            capture_output=True, text=True, timeout=30
        ).stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    pkts = []
    for line in out.strip().splitlines():
        parts = line.split("\t")
        if len(parts) >= 4:
            try:
                pkts.append((float(parts[0]), int(parts[1]), parts[2], int(parts[3])))
            except ValueError:
                continue
    return pkts


def n1_session(folder):
    """Compute forwarding delay for a single N-1 session."""
    wan_pkts = parse_pcap_icmp(os.path.join(folder, "upstream_capture.pcap"))
    wlan_pkts = parse_pcap_icmp(os.path.join(folder, "wlan_capture.pcap"))
    if not wan_pkts or not wlan_pkts:
        # Fallback: use ping RTTs directly
        rtts = parse_ping(os.path.join(folder, "ping_A.txt"))
        if rtts:
            med = statistics.median(rtts)
            p99 = sorted(rtts)[int(len(rtts) * 0.99)]
            return {"median_rtt_ms": med, "p99_rtt_ms": p99, "n": len(rtts)}
        return None

    # Match packets by ICMP sequence number
    wan_by_seq = {}
    for epoch, seq, ipid, length in wan_pkts:
        wan_by_seq.setdefault(seq, []).append(epoch)
    wlan_by_seq = {}
    for epoch, seq, ipid, length in wlan_pkts:
        wlan_by_seq.setdefault(seq, []).append(epoch)

    delays = []
    for seq in sorted(set(wan_by_seq) & set(wlan_by_seq)):
        t_wan = min(wan_by_seq[seq])    # arrival at AP from upstream
        t_wlan = min(wlan_by_seq[seq])  # departure from AP on wlan
        d = (t_wlan - t_wan) * 1000     # ms
        if 0 < d < 1000:               # sanity
            delays.append(d)

    if not delays:
        return None
    return {
        "median_ms": statistics.median(delays),
        "p99_ms": sorted(delays)[int(len(delays) * 0.99)],
        "n": len(delays),
    }


def n1(sessions):
    print("== N-1  Forwarding delay")
    for cond in ("idle", "download"):
        reps = sorted(r for (it, c, r) in sessions if it == "N-1" and c == cond)
        meds, p99s = [], []
        for rep in reps:
            folder = sessions[(("N-1", cond, rep))]
            r = n1_session(folder)
            if r is None:
                print(f"  {cond} r{rep}: no data - {os.path.basename(folder)}")
                continue
            if "median_ms" in r:
                meds.append(r["median_ms"])
                p99s.append(r["p99_ms"])
                print(f"  {cond} r{rep}: forwarding delay median {r['median_ms']:.3f} ms, "
                      f"99th pct {r['p99_ms']:.3f} ms (n={r['n']}) - {os.path.basename(folder)}")
            else:
                meds.append(r["median_rtt_ms"])
                p99s.append(r["p99_rtt_ms"])
                print(f"  {cond} r{rep}: ping RTT median {r['median_rtt_ms']:.2f} ms, "
                      f"99th pct {r['p99_rtt_ms']:.2f} ms (n={r['n']}) - {os.path.basename(folder)}")
        if meds:
            print(f"  -> {cond} median: {mean_var(meds)} ms")
            print(f"  -> {cond} p99:    {mean_var(p99s)} ms")

    # Delay decomposition
    idle_reps = [r for (it, c, r) in sessions if it == "N-1" and c == "idle"]
    dl_reps = [r for (it, c, r) in sessions if it == "N-1" and c == "download"]
    if idle_reps and dl_reps:
        idle_meds = []
        for rep in idle_reps:
            r = n1_session(sessions[("N-1", "idle", rep)])
            if r and "median_ms" in r:
                idle_meds.append(r["median_ms"])
            elif r:
                idle_meds.append(r["median_rtt_ms"] / 2)  # one-way approx
        dl_meds = []
        for rep in dl_reps:
            r = n1_session(sessions[("N-1", "download", rep)])
            if r and "median_ms" in r:
                dl_meds.append(r["median_ms"])
            elif r:
                dl_meds.append(r["median_rtt_ms"] / 2)
        if idle_meds and dl_meds:
            idle_m = statistics.mean(idle_meds)
            dl_m = statistics.mean(dl_meds)
            print(f"  -> processing delay ≈ idle median = {idle_m:.3f} ms (minus tx delay)")
            print(f"  -> queueing delay ≈ download - idle = {dl_m - idle_m:.3f} ms")


# ================================================================ N-2
def n2_session(folder):
    """Analyze fragmentation vs PMTUD for one N-2 session."""
    import subprocess
    result = {}
    mtu_file = os.path.join(folder, "mtu_info.txt")
    if os.path.exists(mtu_file):
        with open(mtu_file) as f:
            result["mtu_info"] = f.read().strip()

    # Check for fragmentation in upstream capture
    upstream = os.path.join(folder, "upstream_capture.pcap")
    wlan_cap = os.path.join(folder, "wlan_capture.pcap")

    for label, pcap in [("upstream", upstream), ("wlan", wlan_cap)]:
        if not os.path.exists(pcap):
            continue
        try:
            # Count fragmented packets
            frag = subprocess.run(
                ["tshark", "-r", pcap, "-Y", "ip.flags.mf == 1 || ip.frag_offset > 0", "-T", "fields", "-e", "frame.number"],
                capture_output=True, text=True, timeout=30
            ).stdout.strip().splitlines()
            result[f"{label}_fragmented"] = len(frag)

            # Count ICMP Fragmentation Needed (type 3, code 4)
            icmp_fn = subprocess.run(
                ["tshark", "-r", pcap, "-Y", "icmp.type == 3 && icmp.code == 4", "-T", "fields", "-e", "frame.number"],
                capture_output=True, text=True, timeout=30
            ).stdout.strip().splitlines()
            result[f"{label}_icmp_frag_needed"] = len(icmp_fn)

            # Count DF-bit set
            df = subprocess.run(
                ["tshark", "-r", pcap, "-Y", "ip.flags.df == 1", "-T", "fields", "-e", "frame.number"],
                capture_output=True, text=True, timeout=30
            ).stdout.strip().splitlines()
            result[f"{label}_df_set"] = len(df)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    # Throughput from iperf or by counting bytes in capture
    thr = iperf_mbps(os.path.join(folder, "iperf3_A.txt"))
    if thr:
        result["throughput_mbps"] = thr

    return result


def n2(sessions):
    print("== N-2  MTU reduction")
    for mtu in ("mtu1280", "mtu576"):
        reps = sorted(r for (it, c, r) in sessions if it == "N-2" and c == mtu)
        for rep in reps:
            folder = sessions[("N-2", mtu, rep)]
            r = n2_session(folder)
            print(f"  {mtu} r{rep}: {os.path.basename(folder)}")
            if "mtu_info" in r:
                for line in r["mtu_info"].splitlines():
                    print(f"    {line}")
            for key in sorted(r):
                if key not in ("mtu_info",):
                    print(f"    {key}: {r[key]}")


# ================================================================ T-1
def t1_session(folder):
    """Parse a T-1 session: RTTs from ping, throughput from iperf, backlog from tc."""
    result = {}

    # Ping RTTs
    rtts = parse_ping(os.path.join(folder, "ping_A.txt"))
    if rtts:
        result["rtt_median_ms"] = statistics.median(rtts)
        result["rtt_mean_ms"] = statistics.mean(rtts)
        result["rtt_p99_ms"] = sorted(rtts)[int(len(rtts) * 0.99)]
        result["rtt_min_ms"] = min(rtts)
        result["rtt_max_ms"] = max(rtts)
        result["rtt_n"] = len(rtts)

    # Throughput
    thr = iperf_mbps(os.path.join(folder, "iperf3_A.txt"))
    if thr:
        result["throughput_mbps"] = thr

    # tc qdisc backlog (mean bytes in queue during the session)
    tc_path = os.path.join(folder, "tc_qdisc.txt")
    if os.path.exists(tc_path):
        backlogs = []
        with open(tc_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.search(r"backlog\s+(\d+)b", line)
                if m:
                    backlogs.append(int(m.group(1)))
        if backlogs:
            result["backlog_mean_bytes"] = statistics.mean(backlogs)
            result["backlog_max_bytes"] = max(backlogs)

    return result


def t1(sessions):
    print("== T-1  Buffer sizing")
    for qdisc in ("pfifo_fast", "fq_codel"):
        for cond in ("idle", "download"):
            key_prefix = f"{qdisc}/{cond}"
            reps = sorted(r for (it, c, r) in sessions
                          if it == "T-1" and c == f"{qdisc}_{cond}")
            if not reps:
                continue
            rtts_all, thrs_all = [], []
            for rep in reps:
                folder = sessions[("T-1", f"{qdisc}_{cond}", rep)]
                r = t1_session(folder)
                print(f"  {key_prefix} r{rep}: RTT median {fmt(r.get('rtt_median_ms'))} ms, "
                      f"p99 {fmt(r.get('rtt_p99_ms'))} ms, "
                      f"throughput {fmt(r.get('throughput_mbps'))} Mbit/s, "
                      f"backlog mean {fmt(r.get('backlog_mean_bytes'), 0)} B, "
                      f"max {fmt(r.get('backlog_max_bytes'), 0)} B"
                      f" - {os.path.basename(folder)}")
                if r.get("rtt_median_ms") is not None:
                    rtts_all.append(r["rtt_median_ms"])
                if r.get("throughput_mbps") is not None:
                    thrs_all.append(r["throughput_mbps"])
            if rtts_all:
                print(f"  -> {key_prefix} RTT median: {mean_var(rtts_all)} ms")

    # Buffer size computation
    idle_pfifo_reps = [r for (it, c, r) in sessions if it == "T-1" and c == "pfifo_fast_idle"]
    dl_pfifo_reps = [r for (it, c, r) in sessions if it == "T-1" and c == "pfifo_fast_download"]
    if idle_pfifo_reps and dl_pfifo_reps:
        idle_rtts = [t1_session(sessions[("T-1", "pfifo_fast_idle", r)])["rtt_median_ms"]
                     for r in idle_pfifo_reps
                     if t1_session(sessions[("T-1", "pfifo_fast_idle", r)]).get("rtt_median_ms")]
        dl_results = [t1_session(sessions[("T-1", "pfifo_fast_download", r)])
                      for r in dl_pfifo_reps]
        dl_rtts = [r["rtt_median_ms"] for r in dl_results if r.get("rtt_median_ms")]
        dl_thrs = [r["throughput_mbps"] for r in dl_results if r.get("throughput_mbps")]
        dl_backlogs = [r["backlog_mean_bytes"] for r in dl_results if r.get("backlog_mean_bytes")]
        if idle_rtts and dl_rtts and dl_thrs:
            idle_rtt = statistics.mean(idle_rtts)
            dl_rtt = statistics.mean(dl_rtts)
            thr = statistics.mean(dl_thrs)
            queue_time_ms = dl_rtt - idle_rtt
            buffer_bytes = queue_time_ms / 1000 * thr * 1e6 / 8
            print(f"  -> pfifo_fast buffer sizing:")
            print(f"     idle RTT = {idle_rtt:.2f} ms, download RTT = {dl_rtt:.2f} ms")
            print(f"     queue time = {queue_time_ms:.2f} ms, throughput = {thr:.2f} Mbit/s")
            print(f"     buffer size ≈ {buffer_bytes:.0f} bytes ({buffer_bytes / 1024:.1f} KB)")
            if dl_backlogs:
                qdisc_bytes = statistics.mean(dl_backlogs)
                driver_bytes = max(0, buffer_bytes - qdisc_bytes)
                print(f"     qdisc backlog ≈ {qdisc_bytes:.0f} bytes, driver/firmware ≈ {driver_bytes:.0f} bytes")


# ================================================================ T-3
def jain_index(xa, xb):
    """Jain's fairness index for two flows."""
    if xa + xb == 0:
        return None
    return (xa + xb) ** 2 / (2 * (xa ** 2 + xb ** 2))


def t3(sessions):
    print("== T-3  Throughput and airtime fairness (A+B concurrent)")
    for mode in ("ctrl_off", "ctrl_on"):
        reps = sorted(r for (it, c, r) in sessions if it == "T-3" and c == mode)
        jains, air_diffs = [], []
        for rep in reps:
            folder = sessions[("T-3", mode, rep)]
            ta = iperf_mbps(iperf_file(folder, "A"))
            tb = iperf_mbps(iperf_file(folder, "B"))
            samples = read_station_dump(os.path.join(folder, "station_dump.txt"))
            air_a, air_b = airtime(samples, MAC_A), airtime(samples, MAC_B)
            j = jain_index(ta, tb) if None not in (ta, tb) else None
            share_diff = abs(air_a - air_b) / (air_a + air_b) * 100 if air_a + air_b > 0 else None
            air_share_b = air_b / (air_a + air_b) * 100 if air_a + air_b > 0 else None
            if j is not None:
                jains.append(j)
            if share_diff is not None:
                air_diffs.append(share_diff)
            print(f"  {mode} r{rep}: A {fmt(ta)} + B {fmt(tb)} Mbit/s, "
                  f"Jain {fmt(j, 4)}, "
                  f"airtime A {air_a:.1f}s B {air_b:.1f}s (B share {fmt(air_share_b, 1)}%), "
                  f"diff {fmt(share_diff, 1)}%"
                  f" - {os.path.basename(folder)}")
        if jains:
            print(f"  -> {mode} Jain's index: {mean_var(jains)}")
        if air_diffs:
            print(f"  -> {mode} airtime share diff: {mean_var(air_diffs)} %")


# ================================================================ X-1
def x1(sessions):
    print("== X-1  Cross-layer: 4 combinations of controller x fq_codel")
    combos = {}
    for (it, c, r), folder in sessions.items():
        if it != "X-1":
            continue
        combos.setdefault(c, []).append((r, folder))

    for cond in sorted(combos):
        reps = sorted(combos[cond], key=lambda x: x[0])
        aggs, rtts_med, p95s = [], [], []
        for rep, folder in reps:
            ta = iperf_mbps(iperf_file(folder, "A"))
            tb = iperf_mbps(iperf_file(folder, "B"))
            agg = (ta + tb) if None not in (ta, tb) else None
            rtts = parse_ping(os.path.join(folder, "ping_A.txt"))
            rtt_med = statistics.median(rtts) if rtts else None
            # HTTP segment completion times
            p95 = None
            for who in ("A", "B"):
                http_path = os.path.join(folder, f"http_{who}.txt")
                if os.path.exists(http_path):
                    times = []
                    with open(http_path) as f:
                        for line in f:
                            if line.startswith("#"):
                                continue
                            parts = line.split()
                            if len(parts) >= 2:
                                try:
                                    times.append(int(parts[1]))
                                except ValueError:
                                    continue
                    if times:
                        p95_val = sorted(times)[int(len(times) * 0.95)]
                        print(f"    {who} HTTP p95 = {p95_val} ms ({len(times)} segments)")
                        if p95 is None or p95_val > p95:
                            p95 = p95_val

            if agg is not None:
                aggs.append(agg)
            if rtt_med is not None:
                rtts_med.append(rtt_med)
            print(f"  {cond} r{rep}: agg {fmt(agg)} Mbit/s, RTT median {fmt(rtt_med)} ms"
                  f" - {os.path.basename(folder)}")
        if aggs:
            print(f"  -> {cond} aggregate: {mean_var(aggs)} Mbit/s")
        if rtts_med:
            print(f"  -> {cond} RTT median: {mean_var(rtts_med)} ms")


# ================================================================ X-2
def x2(sessions):
    print("== X-2  30-minute long run")
    for (it, c, r), folder in sorted(sessions.items()):
        if it != "X-2":
            continue
        print(f"  {os.path.basename(folder)}")

        # Read controller log for 1-second time series
        csv_path = os.path.join(folder, "controller_log.csv")
        if not os.path.exists(csv_path):
            print("    controller_log.csv not found")
            continue

        import csv
        with open(csv_path) as f:
            params = f.readline()
            rows = list(csv.DictReader(f))
        if not rows:
            print("    no ticks in controller log")
            continue

        # Compute per-second aggregate throughput from station_dump
        samples = read_station_dump(os.path.join(folder, "station_dump.txt"))
        per_sec_agg = []
        for prev, cur in zip(samples, samples[1:]):
            thr_a = thr_b = 0
            for mac, label in [(MAC_A, "A"), (MAC_B, "B")]:
                p, c_ = prev.get(mac, {}), cur.get(mac, {})
                if "bytes" in p and "bytes" in c_:
                    d = c_["bytes"] - p["bytes"]
                    if d > 0:
                        if label == "A":
                            thr_a = d * 8 / 1e6
                        else:
                            thr_b = d * 8 / 1e6
            per_sec_agg.append(thr_a + thr_b)

        if per_sec_agg:
            print(f"    {len(per_sec_agg)} seconds of data")
            print(f"    aggregate throughput: mean {statistics.mean(per_sec_agg):.1f} Mbit/s, "
                  f"min {min(per_sec_agg):.1f}, max {max(per_sec_agg):.1f}")

        # Read moves
        moves_path = os.path.join(folder, "moves.txt")
        if os.path.exists(moves_path):
            with open(moves_path) as f:
                for line in f:
                    if line.strip() and not line.startswith("#"):
                        print(f"    move: {line.strip()}")

        # Identify intervals >20% below 60-second mean at same position
        if len(per_sec_agg) >= 60:
            window = 60
            for i in range(len(per_sec_agg) - window):
                local_mean = statistics.mean(per_sec_agg[i:i + window])
                # Check each second in the window
                for j in range(i, i + window):
                    if per_sec_agg[j] < 0.8 * local_mean:
                        print(f"    dip at second {j}: {per_sec_agg[j]:.1f} Mbit/s "
                              f"({per_sec_agg[j] / local_mean * 100:.0f}% of 60s mean {local_mean:.1f})")
                break  # just show the first window as a sample


# ================================================================ main
def main():
    ap = argparse.ArgumentParser(description="Week-2 results from logs/")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--logs", default=os.path.join(here, "..", "logs"), help="logs folder")
    ap.add_argument("--n1", help="analyze a single N-1 session folder")
    ap.add_argument("--n2", help="analyze a single N-2 session folder")
    ap.add_argument("--t1", help="analyze a single T-1 session folder")
    ap.add_argument("--t3", help="analyze a single T-3 session folder")
    ap.add_argument("--x1", help="analyze a single X-1 session folder")
    ap.add_argument("--x2", help="analyze a single X-2 session folder")
    ap.add_argument("--plot-t1", help="save T-1 RTT comparison plot")
    ap.add_argument("--plot-x2", help="save X-2 time-series plot")
    args = ap.parse_args()

    # Single-session analysis
    if args.n1:
        r = n1_session(args.n1)
        print(f"N-1 session: {r}" if r else "N-1: no data")
        return
    if args.n2:
        r = n2_session(args.n2)
        for k, v in r.items():
            print(f"  {k}: {v}")
        return
    if args.t1:
        r = t1_session(args.t1)
        for k, v in sorted(r.items()):
            print(f"  {k}: {v}")
        return
    if args.t3:
        folder = args.t3
        ta = iperf_mbps(iperf_file(folder, "A"))
        tb = iperf_mbps(iperf_file(folder, "B"))
        j = jain_index(ta, tb) if None not in (ta, tb) else None
        samples = read_station_dump(os.path.join(folder, "station_dump.txt"))
        air_a, air_b = airtime(samples, MAC_A), airtime(samples, MAC_B)
        print(f"  A={fmt(ta)}, B={fmt(tb)} Mbit/s, Jain={fmt(j, 4)}, airtime A={air_a:.1f}s B={air_b:.1f}s")
        return

    # Full analysis
    logs = os.path.abspath(args.logs)
    if not os.path.isdir(logs):
        sys.exit(f"logs folder not found: {logs}")
    sessions = find_sessions_w2(logs)
    # Also include week1 sessions (some items reference L-1/L-2 data)
    sessions.update(find_sessions(logs))
    print(f"logs: {logs}  ({len(sessions)} session folders)\n")

    n1(sessions)
    n2(sessions)
    t1(sessions)
    t3(sessions)
    x1(sessions)
    x2(sessions)

    # Plots
    if args.plot_t1:
        plot_t1(sessions, args.plot_t1)
    if args.plot_x2:
        plot_x2(sessions, args.plot_x2)


def plot_t1(sessions, outfile):
    """Bar chart comparing RTT idle vs download for pfifo_fast and fq_codel."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = {}
    for qdisc in ("pfifo_fast", "fq_codel"):
        for cond in ("idle", "download"):
            reps = [r for (it, c, r) in sessions if it == "T-1" and c == f"{qdisc}_{cond}"]
            rtts = []
            for rep in reps:
                r = t1_session(sessions[("T-1", f"{qdisc}_{cond}", rep)])
                if r.get("rtt_median_ms"):
                    rtts.append(r["rtt_median_ms"])
            if rtts:
                data[(qdisc, cond)] = statistics.mean(rtts)

    if len(data) < 2:
        print("  not enough T-1 data for plot")
        return

    labels = list(data.keys())
    vals = [data[k] for k in labels]
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(range(len(labels)), vals, color=["#4c72b0", "#55a868", "#c44e52", "#8172b2"][:len(labels)])
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels([f"{q}\n{c}" for q, c in labels])
    ax.set_ylabel("RTT (ms)")
    ax.set_title("T-1 RTT comparison: pfifo_fast vs fq_codel, idle vs download")
    fig.tight_layout()
    fig.savefig(outfile, dpi=150)
    print(f"  T-1 plot saved: {outfile}")


def plot_x2(sessions, outfile):
    """Time series of aggregate throughput for X-2."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    for (it, c, r), folder in sessions.items():
        if it != "X-2":
            continue
        samples = read_station_dump(os.path.join(folder, "station_dump.txt"))
        per_sec_agg = []
        for prev, cur in zip(samples, samples[1:]):
            thr = 0
            for mac in (MAC_A, MAC_B):
                p, c_ = prev.get(mac, {}), cur.get(mac, {})
                if "bytes" in p and "bytes" in c_:
                    d = c_["bytes"] - p["bytes"]
                    if d > 0:
                        thr += d * 8 / 1e6
            per_sec_agg.append(thr)

        if not per_sec_agg:
            continue

        fig, ax = plt.subplots(figsize=(12, 4))
        ax.plot(range(len(per_sec_agg)), per_sec_agg, linewidth=0.5, alpha=0.7)
        # 60-second rolling average
        if len(per_sec_agg) >= 60:
            roll = [statistics.mean(per_sec_agg[max(0, i - 59):i + 1]) for i in range(len(per_sec_agg))]
            ax.plot(range(len(roll)), roll, linewidth=1.5, label="60s avg", color="red")
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Aggregate throughput (Mbit/s)")
        ax.set_title("X-2 Long-run aggregate throughput with L-2 controller")
        ax.legend()
        fig.tight_layout()
        fig.savefig(outfile, dpi=150)
        print(f"  X-2 plot saved: {outfile}")
        break


if __name__ == "__main__":
    main()
