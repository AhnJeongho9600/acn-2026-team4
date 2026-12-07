#!/usr/bin/env python3
"""Week-2 results (N-1, N-2, T-1, T-3) recomputed from the raw logs in logs/.

Usage (from the repo root):
    python3 analysis/week2.py            # print all Week-2 values + summary table
    python3 analysis/week2.py --t3 DIR   # print T-3 metrics for a single session folder

Inputs (PDF 8.3: every number must be recomputable from logs/):
  N-1: tcpdump_wan.log, tcpdump_wlan.log, station_dump.txt
  N-2: curl_A.txt, tcpdump_wan.log, tcpdump_wlan.log, mtu_info.txt
  T-1: ping_A.txt, iperf3_A.txt, tc_qdisc_poll.log, tc_qdisc.txt
  T-3: iperf3_A.txt, iperf3_B.txt, station_dump.txt

Mean and sample variance (n-1) are taken over the repetitions r1..rN.
If a session was repeated, the latest folder of that (item, condition, rep) is used.
"""
import argparse
import bisect
from datetime import datetime
import os
import re
import statistics
import sys

MAC_A = "38:68:93:37:85:ed"
MAC_B = "10:63:c8:c1:5a:81"
FOLDER_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4})_(N-1|N-2|T-1|T-3)_(.+)_r(\d+)$")
MIN_BYTES_PER_S = 100_000


# ---------------------------------------------------------------- helpers
def mean_var(values, nd=2):
    vals = [v for v in values if v is not None]
    if not vals:
        return None, None, 0
    m = statistics.mean(vals)
    v = statistics.variance(vals) if len(vals) > 1 else None
    return m, v, len(vals)


def fmt_mv(values, nd=2):
    m, v, n = mean_var(values, nd)
    if m is None:
        return "NA"
    vs = f"{v:.{nd}f}" if v is not None else "NA"
    return f"mean {m:.{nd}f}, variance {vs} (n={n})"


def fmt_med_var(values, nd=2):
    vals = [v for v in values if v is not None]
    if not vals:
        return "NA"
    med = statistics.median(vals)
    v = statistics.variance(vals) if len(vals) > 1 else None
    vs = f"{v:.{nd}f}" if v is not None else "NA"
    return f"median {med:.{nd}f}, variance {vs} (n={n})" if (n := len(vals)) else "NA"


def percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (k - f) * (sorted_vals[c] - sorted_vals[f])


def find_sessions(logs_dir="logs"):
    """{(item, condition, rep): folder path}, keeping the latest folder per key."""
    sessions = {}
    for name in sorted(os.listdir(logs_dir)):
        m = FOLDER_RE.match(name)
        path = os.path.join(logs_dir, name)
        if m and os.path.isdir(path):
            _, _, item, cond, rep = m.groups()
            sessions[(item, cond, int(rep))] = path
    return sessions


def read_station_dump(path):
    """List of samples; each sample = {mac: {"signal": dBm, "rate": Mbit/s, "bytes": tx bytes}}."""
    samples, cur, mac = [], None, None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("=== TIMESTAMP"):
                cur = {}
                samples.append(cur)
                mac = None
            elif line.startswith("Station"):
                mac = line.split()[1].lower()
                if cur is not None:
                    cur[mac] = {}
            elif cur is not None and mac:
                key, _, val = line.strip().partition(":")
                val = val.strip()
                if key == "signal" and val:
                    cur[mac]["signal"] = float(val.split()[0])
                elif key == "tx bitrate" and val:
                    cur[mac]["rate"] = float(val.split()[0])
                elif key == "tx bytes" and val:
                    cur[mac]["bytes"] = int(val.split()[0])
    return samples


def airtime(samples, mac):
    """Sum over seconds of (delta tx bytes * 8) / tx bitrate, in seconds."""
    total = 0.0
    for prev, cur in zip(samples, samples[1:]):
        p, c = prev.get(mac, {}), cur.get(mac, {})
        if "bytes" in p and "bytes" in c and c.get("rate", 0) > 0:
            d = c["bytes"] - p["bytes"]
            if d > 0:
                total += d * 8 / (c["rate"] * 1e6)
    return total


def mean_bitrate(samples, mac):
    """Mean tx bitrate (Mbit/s) over seconds with real traffic."""
    rates = [
        c[mac]["rate"]
        for p, c in zip(samples, samples[1:])
        if "bytes" in p.get(mac, {})
        and {"bytes", "rate"} <= c.get(mac, {}).keys()
        and c[mac]["bytes"] - p[mac]["bytes"] >= MIN_BYTES_PER_S
    ]
    if rates:
        return statistics.mean(rates)
    # Fallback for low-traffic sessions (e.g. N-1 idle ping): any sample with rate > 0
    all_rates = [s[mac]["rate"] for s in samples if s.get(mac, {}).get("rate", 0) > 0]
    return statistics.mean(all_rates) if all_rates else None


def iperf_mbps(path):
    """Receiver throughput in Mbit/s from an iperf3 client output."""
    if not os.path.exists(path):
        return None
    value = None
    unit_scale = {"Kbits/sec": 1e-3, "Mbits/sec": 1.0, "Gbits/sec": 1e3}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "receiver" in line:
                parts = line.split()
                for i, tok in enumerate(parts):
                    if tok in unit_scale:
                        value = float(parts[i - 1]) * unit_scale[tok]
    return value


# ---------------------------------------------------------------- N-1
TS_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2}\.\d+)\s+IP\b.*?\blength\s+(\d+)\)")
ICMP_REPLY_RE = re.compile(r"ICMP echo reply,\s+id\s+(\d+),\s+seq\s+(\d+)")


def parse_ts_sec(h, m, s):
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_icmp_replies(path):
    """Return dict {(id, seq): (timestamp_sec, ip_len)} and fallback {seq: (timestamp_sec, ip_len)}."""
    by_id_seq = {}
    by_seq = {}
    cur_ts = None
    cur_len = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            tm = TS_RE.match(line)
            if tm:
                cur_ts = parse_ts_sec(tm.group(1), tm.group(2), tm.group(3))
                cur_len = int(tm.group(4))
                continue
            if cur_ts is not None:
                im = ICMP_REPLY_RE.search(line)
                if im:
                    icmp_id = int(im.group(1))
                    seq = int(im.group(2))
                    by_id_seq.setdefault((icmp_id, seq), (cur_ts, cur_len))
                    by_seq.setdefault(seq, (cur_ts, cur_len))
                cur_ts = None
    return by_id_seq, by_seq


def station_rates_at_time(path, mac):
    """Positive PHY rates with AP-local seconds of day, on the tcpdump clock."""
    result=[]; stamp=None; station=None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("=== TIMESTAMP "):
                date=datetime.fromisoformat(line.strip().removeprefix("=== TIMESTAMP ").removesuffix(" ==="))
                stamp=date.hour*3600+date.minute*60+date.second+date.microsecond/1e6
                station=None
            elif line.startswith("Station "):
                station=line.split()[1].lower()
            elif stamp is not None and station==mac and line.strip().startswith("tx bitrate:"):
                rate=float(line.split(":",1)[1].split()[0])
                if rate>0: result.append((stamp,rate))
    # A capture can cross midnight. Copies on either side keep nearest-time matching local.
    return sorted((t+day,r) for t,r in result for day in (-86400,0,86400))


def analyze_n1_session(folder):
    wan_id_seq, wan_seq = parse_icmp_replies(os.path.join(folder, "tcpdump_wan.log"))
    wlan_id_seq, wlan_seq = parse_icmp_replies(os.path.join(folder, "tcpdump_wlan.log"))

    delays_us = []
    packets = []
    # Prefer (id, seq) matching; fallback to seq if NAT rewrote id
    common_keys = set(wan_id_seq.keys()) & set(wlan_id_seq.keys())
    if common_keys:
        for k in sorted(common_keys):
            t_wan, pkt_len = wan_id_seq[k]
            t_wlan, _ = wlan_id_seq[k]
            dt = t_wlan - t_wan
            if dt < -43200:
                dt += 86400
            if dt >= 0:
                delays_us.append(dt * 1e6)
                packets.append((t_wlan,pkt_len))
    else:
        for seq in sorted(set(wan_seq.keys()) & set(wlan_seq.keys())):
            t_wan, pkt_len = wan_seq[seq]
            t_wlan, _ = wlan_seq[seq]
            dt = t_wlan - t_wan
            if dt < -43200:
                dt += 86400
            if dt >= 0:
                delays_us.append(dt * 1e6)
                packets.append((t_wlan,pkt_len))

    delays_us.sort()
    # PDF N-1: packet length / bitrate at that time, not length / a session mean.
    # The logger samples about once a second; use the nearest sample within 2 s.
    # Missing rate samples stay missing and do not change the measured forwarding delays.
    samples=station_rates_at_time(os.path.join(folder,"station_dump.txt"),MAC_A)
    times=[t for t,_ in samples]; rates=[]; transmissions=[]
    for stamp,length in packets:
        i=bisect.bisect_left(times,stamp)
        choices=[j for j in (i-1,i) if 0<=j<len(samples)]
        if not choices: continue
        j=min(choices,key=lambda j:abs(times[j]-stamp))
        if abs(times[j]-stamp)<=2:
            rates.append(samples[j][1])
            transmissions.append(length*8.0/samples[j][1]) # bits / Mbit/s = microseconds
    if not transmissions:
        raise ValueError(f"{folder}: no bitrate samples near matched ICMP replies")
    rate_mbps=statistics.mean(rates)
    tx_delay_us=statistics.mean(transmissions)

    return {
        "n_matched": len(delays_us),
        "median_us": statistics.median(delays_us) if delays_us else None,
        "p99_us": percentile(delays_us, 99) if delays_us else None,
        "rate_mbps": rate_mbps,
        "tx_delay_us": tx_delay_us,
        "n_tx_matched": len(transmissions),
    }


def analyze_n1(sessions):
    print("\n=== N-1: Forwarding and Queueing Delay ===")
    idle_reps = sorted((rep, p) for (it, cond, rep), p in sessions.items() if it == "N-1" and cond == "idle")
    dl_reps = sorted((rep, p) for (it, cond, rep), p in sessions.items() if it == "N-1" and cond == "download")

    idle_res = {rep: analyze_n1_session(p) for rep, p in idle_reps}
    dl_res = {rep: analyze_n1_session(p) for rep, p in dl_reps}

    for rep, r in idle_res.items():
        print(f"  idle r{rep}: matched={r['n_matched']}, median={r['median_us']:.2f} us, p99={r['p99_us']:.2f} us, bitrate={r['rate_mbps']:.1f} Mbps, tx_delay={r['tx_delay_us']:.2f} us")
    for rep, r in dl_res.items():
        print(f"  dl   r{rep}: matched={r['n_matched']}, median={r['median_us']/1000:.4f} ms ({r['median_us']:.2f} us), p99={r['p99_us']/1000:.4f} ms ({r['p99_us']:.2f} us), bitrate={r['rate_mbps']:.1f} Mbps, tx_delay={r['tx_delay_us']:.2f} us")
    for mode,results in (("idle",idle_res),("download",dl_res)):
        for rep,r in results.items():
            if r['n_tx_matched']!=r['n_matched']:
                print(f"  Note: {mode} r{rep} has bitrate samples for {r['n_tx_matched']}/{r['n_matched']} matched replies")

    idle_meds_us = [r["median_us"] for r in idle_res.values()]
    dl_meds_ms = [r["median_us"] / 1000.0 for r in dl_res.values()]
    dl_p99_ms = [r["p99_us"] / 1000.0 for r in dl_res.values()]

    # Processing delay = idle_median - tx_delay_idle
    # Queueing delay = dl_median - proc_delay - tx_delay_dl
    q_pcts = []
    mean_proc_us = statistics.mean(
        r["median_us"] - (r["tx_delay_us"] or 0.0) for r in idle_res.values()
    ) if idle_res else 0.0
    for rep, r in dl_res.items():
        if rep in idle_res:
            proc_us = idle_res[rep]["median_us"] - (idle_res[rep]["tx_delay_us"] or 0.0)
        else:
            proc_us = mean_proc_us
        q_us = r["median_us"] - proc_us - (r["tx_delay_us"] or 0.0)
        q_pcts.append(100.0 * q_us / r["median_us"])

    print(f"  -> Idle forwarding delay, median (us):             {fmt_mv(idle_meds_us, 2)}")
    print(f"  -> Forwarding delay during download, median (ms):  {fmt_mv(dl_meds_ms, 4)}")
    print(f"  -> Forwarding delay during download, p99 (ms):     {fmt_mv(dl_p99_ms, 4)}")
    print(f"  -> Queueing delay / median during download (%):    {fmt_mv(q_pcts, 2)}")

    return {
        "idle_med_us": idle_meds_us,
        "dl_med_ms": dl_meds_ms,
        "dl_p99_ms": dl_p99_ms,
        "q_pct": q_pcts,
    }


# ---------------------------------------------------------------- N-2
CURL_UNIT = {"": 1.0, "k": 1024.0, "K": 1024.0, "M": 1024.0**2, "G": 1024.0**3}


def parse_curl_speed_bytes_s(path):
    """Parse final Average Speed Dload from curl_A.txt in Bytes/s, and whether 100% completed."""
    if not os.path.exists(path):
        return None, False
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    # curl progress uses \r
    lines = [l.strip() for l in re.split(r"[\r\n]+", text) if l.strip()]
    completed = False
    speed_bps = None
    for line in lines:
        parts = line.split()
        # Look for lines starting with %Total (0..100) and having >= 11 columns (Time Left is blank at 100%)
        if parts and parts[0].isdigit() and len(parts) >= 11:
            pct = int(parts[0])
            if pct == 100:
                completed = True
            avg_dload = parts[6]
            m = re.match(r"^([0-9.]+)([kKMG]?)$", avg_dload)
            if m:
                speed_bps = float(m.group(1)) * CURL_UNIT[m.group(2)]
    return speed_bps, completed


def inspect_n2_tcpdump(folder, mtu):
    """Detect PMTUD (ICMP frag needed on WAN), IP fragmentation (offset > 0 on WLAN), or blackhole."""
    wan_frag_need = 0
    wlan_ip_frag = 0
    wan_gt_mtu = 0
    wlan_gt_mtu = 0

    wan_path = os.path.join(folder, "tcpdump_wan.log")
    wlan_path = os.path.join(folder, "tcpdump_wlan.log")

    if os.path.exists(wan_path):
        with open(wan_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "need to frag" in line:
                    wan_frag_need += 1
                m = re.search(r"length (\d+)\)", line)
                if m and int(m.group(1)) > mtu:
                    wan_gt_mtu += 1

    if os.path.exists(wlan_path):
        with open(wlan_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "offset " in line and "offset 0," not in line:
                    wlan_ip_frag += 1
                m = re.search(r"length (\d+)\)", line)
                if m and int(m.group(1)) > mtu:
                    wlan_gt_mtu += 1

    return wan_frag_need, wlan_ip_frag, wan_gt_mtu, wlan_gt_mtu


def analyze_n2(sessions):
    print("\n=== N-2: MTU Reduction (1500, 1280, 576) ===")
    speeds_by_mtu = {}
    behaviors_1280 = []

    for mtu in (1500, 1280, 576):
        cond = f"MTU{mtu}"
        reps = sorted((rep, p) for (it, c, rep), p in sessions.items() if it == "N-2" and c == cond)
        speeds_mbps = []
        for rep, p in reps:
            spd_Bps, done = parse_curl_speed_bytes_s(os.path.join(p, "curl_A.txt"))
            spd_mbps = (spd_Bps * 8.0 / 1e6) if spd_Bps is not None else None
            speeds_mbps.append(spd_mbps)
            wan_fn, wlan_frag, wan_gt, wlan_gt = inspect_n2_tcpdump(p, mtu)
            if not done:
                beh = "blackhole"
            elif wan_fn > 0:
                beh = "PMTUD"
            elif wlan_frag > 0:
                beh = "fragmentation"
            else:
                beh = "normal"
            if mtu == 1280:
                behaviors_1280.append(beh)
            print(f"  MTU {mtu} r{rep}: done={done}, speed={spd_mbps:.2f} Mbps, wan_frag_need={wan_fn}, wlan_ip_frag={wlan_frag}, wan_len>{mtu}={wan_gt}, wlan_len>{mtu}={wlan_gt} -> {beh}")
        speeds_by_mtu[mtu] = speeds_mbps

    ratio_from_means = None
    paired_ratios = []
    if speeds_by_mtu[1500] and speeds_by_mtu[576]:
        ratio_from_means = 100.0 * statistics.mean(speeds_by_mtu[576]) / statistics.mean(speeds_by_mtu[1500])
        for s576, s1500 in zip(speeds_by_mtu[576], speeds_by_mtu[1500]):
            if s576 is not None and s1500:
                paired_ratios.append(100.0 * s576 / s1500)

    beh_1280 = statistics.mode(behaviors_1280) if behaviors_1280 else "NA"
    print(f"  -> Behavior at MTU 1280:                               {beh_1280}")
    print(f"  -> Throughput MTU 1500 (Mbps):                         {fmt_mv(speeds_by_mtu[1500], 2)}")
    print(f"  -> Throughput MTU 1280 (Mbps):                         {fmt_mv(speeds_by_mtu[1280], 2)}")
    print(f"  -> Throughput MTU 576 (Mbps):                          {fmt_mv(speeds_by_mtu[576], 2)}")
    print(f"  -> Throughput MTU 576 / MTU 1500 (from means, %):      {ratio_from_means:.2f}%" if ratio_from_means is not None else "  -> Throughput MTU 576 / MTU 1500: NA")
    print(f"  -> Throughput MTU 576 / MTU 1500 (paired reps, %):     {fmt_mv(paired_ratios, 2)}")

    return {
        "beh_1280": beh_1280,
        "ratio_from_means": ratio_from_means,
        "paired_ratios": paired_ratios,
    }


# ---------------------------------------------------------------- T-1
PING_TIME_RE = re.compile(r"time([=<])([0-9.]+)\s*ms")
BACKLOG_RE = re.compile(r"backlog\s+(\d+)b\b")


def parse_ping_ms(path):
    """Return list of RTT samples in ms from Windows/Linux ping output."""
    if not os.path.exists(path):
        return []
    rtts = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = PING_TIME_RE.search(line)
            if m:
                val = float(m.group(2))
                if m.group(1) == "<" and val == 1.0:
                    val = 0.5
                rtts.append(val)
    return rtts


def parse_qdisc_backlog_bytes(folder):
    """Mean backlog in bytes from tc_qdisc_poll.log (fallback tc_qdisc.txt)."""
    for fname in ("tc_qdisc_poll.log", "tc_qdisc.txt"):
        p = os.path.join(folder, fname)
        if os.path.exists(p):
            vals = []
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    m = BACKLOG_RE.search(line)
                    if m:
                        vals.append(int(m.group(1)))
            if vals:
                return statistics.mean(vals)
    return 0.0


def analyze_t1(sessions):
    print("\n=== T-1: Bufferbloat (pfifo_fast vs fq_codel) ===")
    data = {}
    for qdisc in ("pfifo_fast", "fq_codel"):
        for mode in ("idle", "download"):
            cond = f"{qdisc}_{mode}"
            reps = sorted((rep, p) for (it, c, rep), p in sessions.items() if it == "T-1" and c == cond)
            rep_rtts = []
            rep_mbps = []
            rep_backlogs = []
            for rep, p in reps:
                rtts = parse_ping_ms(os.path.join(p, "ping_A.txt"))
                mean_rtt = statistics.mean(rtts) if rtts else None
                rep_rtts.append(mean_rtt)
                mbps = iperf_mbps(os.path.join(p, "iperf3_A.txt"))
                rep_mbps.append(mbps)
                bl = parse_qdisc_backlog_bytes(p)
                rep_backlogs.append(bl)
                extra = f", iperf={mbps:.2f} Mbps, backlog={bl:.1f} B" if mode == "download" else ""
                print(f"  {cond} r{rep}: n={len(rtts)}, mean_rtt={mean_rtt:.2f} ms{extra}")
            data[(qdisc, mode)] = {"rtts": rep_rtts, "mbps": rep_mbps, "backlogs": rep_backlogs,
                                   "reps": [rep for rep,_ in reps]}

    idle_pfifo = data[("pfifo_fast", "idle")]["rtts"]
    dl_pfifo = data[("pfifo_fast", "download")]["rtts"]
    mbps_pfifo = data[("pfifo_fast", "download")]["mbps"]
    bl_pfifo = data[("pfifo_fast", "download")]["backlogs"]
    dl_fq = data[("fq_codel", "download")]["rtts"]

    # Send-buffer size (pfifo_fast) per rep: (rtt_dl - rtt_idle)/1000 * (mbps * 1e6 / 8) / 1024 KB
    buf_kb_reps = []
    qdisc_share_reps = []
    driver_kb_reps = []
    delay_ms_reps = []
    mean_idle = statistics.mean(idle_pfifo) if idle_pfifo else 0.0
    for i in range(len(dl_pfifo)):
        r_idle = idle_pfifo[i] if i < len(idle_pfifo) else mean_idle
        r_dl = dl_pfifo[i]
        bw = mbps_pfifo[i]
        bl = bl_pfifo[i]
        if r_dl is not None and r_idle is not None and bw is not None:
            buf_bytes = ((r_dl - r_idle) / 1000.0) * (bw * 1e6 / 8.0)
            buf_kb_reps.append(buf_bytes / 1024.0)
            qdisc_share_reps.append((100.0 * bl / buf_bytes) if buf_bytes > 0 else 0.0)
            delay_ms_reps.append(r_dl-r_idle)
            driver_kb_reps.append((buf_bytes-bl)/1024.0)

    # PDF T-1 repeats the same buffer / qdisc / driver estimate with fq_codel.
    # Pair idle and download by repetition, as for the baseline. Preserve signed
    # estimates: a negative residual means the delay/backlog model needs explaining.
    idle_fq=data[("fq_codel","idle")]
    download_fq=data[("fq_codel","download")]
    idle_by_rep=dict(zip(idle_fq["reps"],idle_fq["rtts"]))
    fq_delay_ms=[]; fq_buf_kb=[]; fq_qdisc_share=[]; fq_driver_kb=[]
    for rep,r_dl,bw,bl in zip(download_fq["reps"],dl_fq,download_fq["mbps"],download_fq["backlogs"]):
        r_idle=idle_by_rep.get(rep)
        if r_idle is None or r_dl is None or bw is None:
            raise ValueError(f"T-1 fq_codel r{rep}: need matching idle/download RTT and throughput")
        delay=r_dl-r_idle
        buf_bytes=delay/1000.0*(bw*1e6/8.0)
        fq_delay_ms.append(delay); fq_buf_kb.append(buf_bytes/1024.0)
        fq_qdisc_share.append(100.0*bl/buf_bytes if buf_bytes>0 else None)
        fq_driver_kb.append((buf_bytes-bl)/1024.0)

    print(f"  -> Idle RTT (pfifo_fast, ms):               {fmt_mv(idle_pfifo, 2)}")
    print(f"  -> RTT during download (pfifo_fast, ms):    {fmt_mv(dl_pfifo, 2)}")
    print(f"  -> Send-buffer size (pfifo_fast, KB):       {fmt_mv(buf_kb_reps, 2)}")
    print(f"  -> qdisc share of total buffer (%):         {fmt_mv(qdisc_share_reps, 2)}")
    print(f"  -> Buffer delay (pfifo_fast, ms):          {fmt_mv(delay_ms_reps, 2)}")
    print(f"  -> Driver/firmware queues (pfifo_fast, KB): {fmt_mv(driver_kb_reps, 2)}")
    print(f"  -> Idle RTT (fq_codel, ms):                {fmt_mv(idle_fq['rtts'], 2)}")
    print(f"  -> RTT during download (fq_codel, ms):      {fmt_mv(dl_fq, 2)}")
    print(f"  -> Buffer delay (fq_codel, ms):            {fmt_mv(fq_delay_ms, 2)}")
    print(f"  -> Send-buffer size (fq_codel, KB):        {fmt_mv(fq_buf_kb, 2)}")
    print(f"  -> qdisc share (fq_codel, %):              {fmt_mv(fq_qdisc_share, 2)}")
    print(f"  -> Driver/firmware queues (fq_codel, KB):   {fmt_mv(fq_driver_kb, 2)}")

    return {
        "idle_rtt": idle_pfifo,
        "dl_rtt_pfifo": dl_pfifo,
        "buf_kb": buf_kb_reps,
        "qdisc_share": qdisc_share_reps,
        "dl_rtt_fq": dl_fq,
        "driver_kb": driver_kb_reps,
        "fq_buf_kb": fq_buf_kb,
        "fq_qdisc_share": fq_qdisc_share,
        "fq_driver_kb": fq_driver_kb,
    }


# ---------------------------------------------------------------- T-3
def analyze_t3_session(folder):
    xA = iperf_mbps(os.path.join(folder, "iperf3_A.txt"))
    xB = iperf_mbps(os.path.join(folder, "iperf3_B.txt"))
    j = None
    if xA is not None and xB is not None and (xA > 0 or xB > 0):
        j = (xA + xB) ** 2 / (2.0 * (xA**2 + xB**2))

    sd_path = os.path.join(folder, "station_dump.txt")
    shareA = shareB = diff_pp = None
    if os.path.exists(sd_path):
        samples = read_station_dump(sd_path)
        tA = airtime(samples, MAC_A)
        tB = airtime(samples, MAC_B)
        if tA + tB > 0:
            shareA = 100.0 * tA / (tA + tB)
            shareB = 100.0 * tB / (tA + tB)
            diff_pp = abs(shareA - shareB)

    return {"xA": xA, "xB": xB, "jain": j, "shareA": shareA, "shareB": shareB, "diff_pp": diff_pp}


def analyze_t3(sessions, reps_filter=(5, 6, 7)):
    print("\n=== T-3: Throughput Fairness & Airtime Fairness ===")
    res = {}
    for mode in ("ctrl_off", "ctrl_on"):
        reps = sorted(
            (rep, p)
            for (it, c, rep), p in sessions.items()
            if it == "T-3" and c == mode and (reps_filter is None or rep in reps_filter)
        )
        jains = []
        diffs = []
        for rep, p in reps:
            r = analyze_t3_session(p)
            jains.append(r["jain"])
            diffs.append(r["diff_pp"])
            print(
                f"  {mode} r{rep}: A={r['xA']:.2f} Mbps, B={r['xB']:.2f} Mbps, "
                f"J={r['jain']:.4f}, airtime A/B={r['shareA']:.1f}%/{r['shareB']:.1f}%, |A-B|={r['diff_pp']:.2f} %p"
            )
        res[mode] = {"jain": jains, "diff_pp": diffs}

    print(f"  -> Jain's index, controller off:            {fmt_mv(res['ctrl_off']['jain'], 4)}")
    print(f"  -> Jain's index, controller on:             {fmt_mv(res['ctrl_on']['jain'], 4)}")
    print(f"  -> Airtime share |A-B|, controller on (%p): {fmt_mv(res['ctrl_on']['diff_pp'], 2)}")
    return res


def print_summary_table(n1, n2, t1, t3):
    print("\n" + "=" * 88)
    print("SUMMARY FOR 4_results.xlsx (Week 2)")
    print("=" * 88)
    rows = [
        ("N-1", "Idle forwarding delay, median", "us", n1["idle_med_us"], 2),
        ("N-1", "Forwarding delay during download, median", "ms", n1["dl_med_ms"], 4),
        ("N-1", "Forwarding delay during download, 99th percentile", "ms", n1["dl_p99_ms"], 4),
        ("N-1", "Queueing delay / median during download", "%", n1["q_pct"], 2),
        ("N-2", "Behavior at MTU 1280", "choose", n2["beh_1280"], 0),
        ("N-2", "Throughput at MTU 576 / throughput at MTU 1500", "%", n2["paired_ratios"], 2),
        ("T-1", "Idle RTT", "ms", t1["idle_rtt"], 2),
        ("T-1", "RTT during download (pfifo_fast)", "ms", t1["dl_rtt_pfifo"], 2),
        ("T-1", "Send-buffer size (pfifo_fast)", "KB", t1["buf_kb"], 2),
        ("T-1", "qdisc share of total buffer (pfifo_fast)", "%", t1["qdisc_share"], 2),
        ("T-1", "Driver/firmware queues (pfifo_fast)", "KB", t1["driver_kb"], 2),
        ("T-1", "RTT during download (fq_codel)", "ms", t1["dl_rtt_fq"], 2),
        ("T-1", "Send-buffer size (fq_codel)", "KB", t1["fq_buf_kb"], 2),
        ("T-1", "qdisc share of total buffer (fq_codel)", "%", t1["fq_qdisc_share"], 2),
        ("T-1", "Driver/firmware queues (fq_codel)", "KB", t1["fq_driver_kb"], 2),
        ("T-3", "Jain's index, controller off", "-", t3["ctrl_off"]["jain"], 4),
        ("T-3", "Jain's index, controller on", "-", t3["ctrl_on"]["jain"], 4),
        ("T-3", "Airtime share difference |A-B|, controller on", "%p", t3["ctrl_on"]["diff_pp"], 2),
    ]
    print(f"{'Item':<4} | {'Measurand':<48} | {'Unit':<6} | {'Mean / Value':<12} | {'Median':<10} | {'Variance':<10} | {'n'}")
    print("-" * 112)
    for item, name, unit, vals, nd in rows:
        if isinstance(vals, str):
            print(f"{item:<4} | {name:<48} | {unit:<6} | {vals:<12} | {'-':<10} | {'-':<10} | -")
        else:
            clean = [v for v in vals if v is not None]
            m = statistics.mean(clean) if clean else None
            med = statistics.median(clean) if clean else None
            var = statistics.variance(clean) if len(clean) > 1 else None
            ms = f"{m:.{nd}f}" if m is not None else "NA"
            meds = f"{med:.{nd}f}" if med is not None else "NA"
            vs = f"{var:.{nd}f}" if var is not None else "NA"
            print(f"{item:<4} | {name:<48} | {unit:<6} | {ms:<12} | {meds:<10} | {vs:<10} | {len(clean)}")


def main():
    ap = argparse.ArgumentParser(description="Compute Week-2 results from raw logs.")
    ap.add_argument("--logs", default="logs", help="Path to logs/ directory (default: logs)")
    ap.add_argument("--t3", metavar="DIR", help="Analyze a single T-3 session folder")
    ap.add_argument("--x1", metavar="DIR", help="Analyze one X-1 session, or a logs directory containing the full comparison")
    ap.add_argument("--x2", metavar="DIR", help="Analyze the full X-2 30-minute session")
    ap.add_argument("--baselines", metavar="CSV", help="X-2 position,folder mapping (default: matching baseline folders beside the long run)")
    ap.add_argument("--output", metavar="DIR", help="Directory for cross-layer CSV/JSON/plots")
    ap.add_argument("--plot", action="store_true", help="Also plot X-1/X-2 results (requires matplotlib)")
    args = ap.parse_args()

    # Cross-layer analysis lives separately from the N-1/N-2/T-1/T-3 calculations.
    if sum(bool(v) for v in (args.t3, args.x1, args.x2)) > 1:
        ap.error("choose only one of --t3, --x1, or --x2")
    if args.x1 or args.x2:
        import crosslayer
        out = args.output or os.path.join(os.path.dirname(__file__), "out", "X-1" if args.x1 else "X-2")
        try:
            if args.x1:
                crosslayer.analyze_x1(args.x1, out, args.plot)
            else:
                crosslayer.analyze_x2(args.x2, args.baselines, out, args.plot)
        except (ValueError, KeyError, OSError) as exc:
            ap.error(str(exc))
        return

    if args.t3:
        r = analyze_t3_session(args.t3)
        print(f"T-3 {args.t3}: A={r['xA']:.2f} Mbps, B={r['xB']:.2f} Mbps, J={r['jain']:.4f}, "
              f"airtime A/B={r['shareA']:.1f}%/{r['shareB']:.1f}%, |A-B|={r['diff_pp']:.2f} %p")
        return

    sessions = find_sessions(args.logs)
    n1 = analyze_n1(sessions)
    n2 = analyze_n2(sessions)
    t1 = analyze_t1(sessions)
    t3 = analyze_t3(sessions)
    print_summary_table(n1, n2, t1, t3)


if __name__ == "__main__":
    main()
