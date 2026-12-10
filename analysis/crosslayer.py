#!/usr/bin/env python3
"""X-1/X-2 analysis from ordinary shell/iperf/logger text files.

Client scripts collect data; files are copied to the AP folder as in T-3.
No crosslayer_client.py/crosslayer_server.py, upload API, or client JSON is used.
Older sessions use AP iperf timestamps; measure_x2_client.sh uses start/end epochs.
Launch timestamps include command setup time and assume aligned computer clocks.
"""
import bisect
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import re
import statistics as st

from week3 import metadata, read, table, analyze_a2, access_requests, stats

# Inputs: session.txt, AP/client iperf logs, ping_A.txt and original AP logger files.
# X-1 also uses HTTP client/access logs and IFB counters; X-2 uses window.txt,
# moves.txt, positions.txt, per-layer snapshots and a position-to-baseline CSV.
# Outputs: per-run/comparison CSVs, timing/result JSON and optional PNG plots.
# Throughput is Mbit/s; RTT/HTTP times are ms; timestamps/durations are seconds.
# measure_x1.sh writes fq + http_times_A/B.txt + ping_B.txt. measure_x2.sh writes
# mode/positions + framed client logs + moves.txt + tcp_ss.txt. Keep these original
# formats readable alongside the earlier timestamped sessions; never rewrite logs.
INTERVAL=re.compile(r'\[\s*\d+\]\s+(\d+\.\d+)\s*-\s*(\d+\.\d+)\s+sec\s+\S+\s+\S+\s+([\d.]+)\s+([KMG]?bits/sec)')
METRICS=('aggregate_mbps','loaded_rtt_ms','http_A_p95_ms','http_B_p95_ms')
RATE_SCALE={'bits/sec':1e-6,'Kbits/sec':.001,'Mbits/sec':1,'Gbits/sec':1000}


def fields(path):
    """Read key=value session/window metadata as strings."""
    return dict(s.split('=',1) for s in read(path).splitlines() if '=' in s)


def write_json(path,data):
    """Save structured results; reject NaN/Infinity instead of hiding invalid values."""
    Path(path).write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def mv(values):
    """Count, mean and sample variance (n-1) of repeated-run values."""
    return dict(n=len(values),mean=st.mean(values),variance=st.variance(values) if len(values)>1 else None)


def stamped(path):
    """Return (capture epoch, original line, filename:line) from a stamped text log."""
    stamp=None; result=[]
    for n,line in enumerate(read(path).splitlines(),1):
        if line.startswith('# epoch='):
            stamp=float(line.split('=',1)[1])
        elif stamp is not None:
            result.append((stamp,line,f'{Path(path).name}:{n}')); stamp=None
    return result


def interval_log(path,client=False):
    """Parse iperf interval rates in Mbit/s; return rows, estimated start and output lag."""
    raw=read(path)
    if client and ('# COMPLETE' not in raw or '# ERROR' in raw):
        raise ValueError(f'{path}: client iperf run did not complete')
    if ('receiver' if client else 'sender') not in raw:
        raise ValueError(f'{path}: missing final iperf summary')
    rows=[]
    for epoch,line,source in stamped(path):
        if re.search(r'\b(sender|receiver)\b',line): continue
        m=INTERVAL.search(line)
        if not m: continue
        a,b,rate,unit=m.groups(); a=float(a); b=float(b)
        if not 0<b-a<=2.1: continue
        rows.append(dict(a=a,b=b,rate=float(rate)*{'bits/sec':1e-6,'Kbits/sec':.001,'Mbits/sec':1,'Gbits/sec':1000}[unit],epoch=epoch,source=source))
    if not rows: raise ValueError(f'{path}: no timestamped interval output')
    if any(y['epoch']<x['epoch']-.1 for x,y in zip(rows,rows[1:])):
        raise ValueError(f'{path}: clock moved backwards')
    # Estimate the start from the least-delayed output line: capture time - interval end.
    # Residuals detect buffering/clock jumps; they do not measure packet delay.
    origin=min(r['epoch']-r['b'] for r in rows)
    residuals=[r['epoch']-(origin+r['b']) for r in rows]
    if max(residuals)>3:
        raise ValueError(f'{path}: buffered output or clock jump prevents reliable one-second alignment')
    return rows,origin,max(residuals)


def flow(folder,role):
    """Align one client's received rates to AP time; return intervals and timing limits."""
    folder=Path(folder)
    client,client_origin,client_lag=interval_log(folder/f'iperf3_{role}.txt',True)
    server,ap_origin,server_lag=interval_log(folder/f'iperf_server_{role}.txt')
    if abs(client[-1]['b']-server[-1]['b'])>2:
        raise ValueError(f'{role}: client/server test durations differ')
    intervals=[dict(start=ap_origin+r['a'],end=ap_origin+r['b'],mbps=r['rate']) for r in client]
    quality=dict(role=role,ap_origin_epoch=ap_origin,client_to_ap_offset_s=ap_origin-client_origin,
                 client_output_lag_max_s=client_lag,server_output_lag_max_s=server_lag,
                 method='AP and client force-flushed interval output; endpoint start/printing delay remains')
    return intervals,quality


def rate(rows,start,end):
    """Mean Mbit/s = sum(interval rate * overlap seconds) / requested duration."""
    cursor=start; total=0.0
    for r in rows:
        lo=max(cursor,r['start']); hi=min(end,r['end'])
        if hi<=lo: continue
        # Allow small interval-rounding gaps, but never fill missing seconds with zero.
        if lo-cursor>.025: raise ValueError(f'Missing throughput samples around epoch {cursor}')
        total+=(hi-lo)*r['mbps']; cursor=hi
        if cursor>=end-1e-6: break
    if cursor<end-.025: raise ValueError(f'Throughput does not cover the full window ending {end}')
    return total/(end-start)


def bins(a,b,start,seconds):
    """One row per AP-clock second: A rate, B rate and their sum, all in Mbit/s."""
    result=[]
    for i in range(seconds):
        x=rate(a,start+i,start+i+1); y=rate(b,start+i,start+i+1)
        result.append(dict(elapsed_s=i,epoch=start+i,A_mbps=x,B_mbps=y,aggregate_mbps=x+y))
    return result


def x1_fields(meta):
    """Normalize condition labels only; keep the actual queue layout in its raw logs."""
    meta=dict(meta)
    if 'fq' in meta:
        if meta['fq'] not in ('fq_codel_off','fq_codel_under','fq_codel_above'):
            raise ValueError('Unknown X-1 fq setting')
        meta['qdisc']='off' if meta['fq']=='fq_codel_off' else 'fq_codel'
        meta['placement']=meta['fq'].removeprefix('fq_codel_') if meta['ctrl']=='ctrl_on' and meta['qdisc']=='fq_codel' else 'none'
    elif meta.get('qdisc')=='pfifo_fast':
        meta['qdisc']='off'
    if meta.get('ctrl') not in ('ctrl_off','ctrl_on'):
        raise ValueError('Unknown X-1 controller setting')
    return meta


def receiver_summary(path):
    """Read the completed receiver result, without treating unstamped lines as epochs."""
    raw=read(path)
    matches=[(n,INTERVAL.search(line)) for n,line in enumerate(raw.splitlines(),1) if 'receiver' in line]
    matches=[(n,m) for n,m in matches if m]
    if len(matches)!=1 or 'iperf Done.' not in raw or 'iperf3: error' in raw or '# ERROR' in raw:
        raise ValueError(f'{path}: need one complete receiver summary')
    n,m=matches[0]; a,b,value,unit=m.groups()
    if float(a)!=0 or float(b)<=0: raise ValueError(f'{path}: invalid receiver interval')
    return float(value)*RATE_SCALE[unit],float(b),f'{Path(path).name}:{n}'


def x1_shell_session(folder,output,meta):
    """Analyze measure_x1.sh logs; retain the limits of its unstamped client output."""
    start=float(meta['started_epoch']); end=float(meta['ended_epoch'])
    if end-start<60: raise ValueError('X-1 AP session is shorter than 60 seconds')
    initial=read(folder/'tc_qdisc_start.log'); final=read(folder/'tc_qdisc_end.log')
    ctrl=meta['ctrl']; qdisc=meta['qdisc']; placement=meta['placement']
    for raw in (initial,final):
        if ctrl=='ctrl_on':
            if not re.search(r'qdisc htb \S+ root',raw): raise ValueError('Missing HTB queue evidence')
            if placement=='under' and not all(re.search(r'qdisc fq_codel \S+ parent 1:'+c+r'\b',raw) for c in ('10','20')):
                raise ValueError('Missing fq_codel leaf for A or B')
        elif not re.search(r'qdisc '+('pfifo_fast' if qdisc=='off' else 'fq_codel')+r' \S+ root',raw):
            raise ValueError('Root qdisc does not match X-1 condition')
    if placement=='above':
        # The current script uses IFB only for above. Verify that its queue carried traffic.
        match=re.search(r'qdisc fq_codel \S+ root.*?\bSent (\d+) bytes',final,re.S)
        if not match or int(match[1])<1048576: raise ValueError('Missing IFB traffic evidence')
    if ctrl=='ctrl_on':
        rows=list(csv.DictReader(read(folder/'controller_log.csv').splitlines()[1:]))
        if not rows or float(rows[0]['time'])>start+3 or float(rows[-1]['time'])<end-3:
            raise ValueError('Controller decisions do not cover the AP session')
    rates={}; durations={}; sources={}; http=[]
    for role in ('A','B'):
        rates[role],durations[role],sources[role]=receiver_summary(folder/f'iperf3_{role}.txt')
        if durations[role]<60 or durations[role]>end-start:
            raise ValueError(f'{role}: receiver duration is outside the AP duration')
        raw=read(folder/f'http_times_{role}.txt')
        lines=[s.strip() for s in raw.splitlines() if s.strip()]
        if not lines or lines[-1]!='# COMPLETE' or len(lines)!=101 or any(not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',s) for s in lines[:-1]):
            raise ValueError(f'{role}: need 100 successful HTTP timings and # COMPLETE')
        values=[float(s)*1000 for s in lines[:-1]]
        if any(v<=0 or not math.isfinite(v) for v in values) or sum(values)/1000>end-start:
            raise ValueError(f'{role}: invalid HTTP timings or downloads longer than AP session')
        http.append(dict(client=role,**stats(values)))
        table(output/f'http_{role}_samples.csv',[dict(segment=i+1,completion_ms=v) for i,v in enumerate(values)])
    ping=[float(m[1]) for m in re.finditer(r'\btime=([\d.]+)\s*ms',read(folder/'ping_B.txt'))]
    if not ping: raise ValueError('Missing B ping replies')
    # The client launches ping, iperf and HTTP together. Without absolute X-1 client
    # timestamps, use whole-run receiver/RTT statistics; do not claim an aligned window.
    note=('Whole-run receiver rates and B ping; exact A/B overlap, HTTP start/end times '
          'and per-segment byte counts were not saved. HTTP overlaps iperf in this format.')
    result=dict(folder=str(folder),placement=placement,ctrl=ctrl,qdisc=qdisc,rep=int(meta['rep']),
                aggregate_mbps=sum(rates.values()),loaded_rtt_ms=st.mean(ping),
                http_A_p95_ms=http[0]['p95'],http_B_p95_ms=http[1]['p95'],
                concurrent_s=None,loaded_ping_samples=len(ping),rtt_client='B',quality_note=note)
    table(output/'http_summary.csv',http); table(output/'x1_run.csv',[result])
    write_json(output/'x1_timing.json',dict(AP_start=start,AP_end=end,receiver_duration_s=durations,
                                          receiver_sources=sources,concurrent_s=None,note=note))
    return result


def x1_session(folder,output):
    """Validate one X-1 run and save aggregate rate, loaded RTT and A/B HTTP p95."""
    folder=Path(folder); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta=x1_fields(metadata(folder,'X-1'))
    if 'fq' in meta:
        return x1_shell_session(folder,output,meta)
    # v2 = placement names under/above/none (v1 runs used the old, reversed names).
    if meta.get('topology')!='ifb-egress-v2': raise ValueError('X-1 requires the same IFB hop in every condition (v2 naming)')
    counters=[int(n) for n in re.findall(r'\bSent (\d+) bytes',read(folder/'ifb_qdisc.txt'))]
    if len(counters)<2 or max(counters)-min(counters)<1048576:
        raise ValueError('IFB counters do not confirm that measurement traffic used the queue path')
    a,qa=flow(folder,'A'); b,qb=flow(folder,'B')
    # Only the overlapping A+B interval represents concurrent download.
    start=max(a[0]['start'],b[0]['start']); end=min(a[-1]['end'],b[-1]['end'])
    if end-start<60: raise ValueError('X-1 requires at least 60 seconds of concurrent throughput')
    if start<float(meta['started_epoch'])-1 or end>float(meta['ended_epoch']):
        raise ValueError('Throughput is outside the active AP session')
    ping=[]
    for epoch,line,_ in stamped(folder/'ping_A.txt'):
        m=re.search(r'([=<])\s*([\d.]+)\s*ms\b',line,re.I) if 'ttl' in line.lower() else None
        if m and start<=epoch+qa['client_to_ap_offset_s']<=end:
            # Native Windows '<1 ms' is approximated as 0.5 ms, not an exact sample.
            ping.append(.5 if m[1]=='<' and float(m[2])==1 else float(m[2]))
    if not ping: raise ValueError('No loaded RTT samples in the concurrent throughput window')
    _,http=analyze_a2(folder,output/'http',item='X-1')
    # A-2 style HTTP measurements follow the iperf phase; do not mix workloads.
    for role in ('A','B'):
        req=access_requests(read(folder/'http_server.log'),meta[f'client_{role}_ip'],meta['utc_offset'])
        if req[0][2]+1<max(a[-1]['end'],b[-1]['end']):
            raise ValueError('HTTP phase overlaps the iperf phase')
    result=dict(folder=str(folder),placement=meta['placement'],ctrl=meta['ctrl'],qdisc=meta['qdisc'],rep=int(meta['rep']),
                aggregate_mbps=rate(a,start,end)+rate(b,start,end),loaded_rtt_ms=st.mean(ping),
                http_A_p95_ms=http[0]['p95'],http_B_p95_ms=http[1]['p95'],
                concurrent_s=end-start,loaded_ping_samples=len(ping))
    write_json(output/'x1_timing.json',dict(A=qa,B=qb,window_start=start,window_end=end))
    table(output/'x1_run.csv',[result])
    return result


# Four X-1 conditions (ctrl, qdisc, placement), following the instructor's X-1 note.
# With HTB on, compare fq_codel leaves with the default pfifo leaves. Old IFB
# "above" runs remain readable individually, but are not part of this comparison.
X1_CONDITIONS=(('ctrl_off','off','none'),('ctrl_on','off','none'),
               ('ctrl_off','fq_codel','none'),('ctrl_on','fq_codel','under'))


def analyze_x1(path,output,plot=False):
    """Analyze one run or all 4 conditions (X1_CONDITIONS), with >=3 runs per condition."""
    path=Path(path); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    if (path/'session.txt').exists():
        result=x1_session(path,output); print(result); return result
    # A later run replaces the same condition/rep; failed latest runs are not skipped.
    latest={}; formats=set()
    for p in sorted(path.iterdir()):
        if p.is_dir() and '_X-1_' in p.name and (p/'session.txt').exists():
            m=x1_fields(fields(p/'session.txt'))
            if (m['ctrl'],m['qdisc'],m['placement']) not in X1_CONDITIONS:
                continue  # Historical IFB runs are additional measurements, not HTB leaves.
            formats.add('shell' if 'fq' in m else m.get('topology','legacy'))
            latest[(m['ctrl'],m['qdisc'],m['placement'],int(m['rep']))]=p
    if len(formats)>1: raise ValueError('Analyze X-1 formats separately: their traffic/timing methods differ')
    runs=[x1_session(p,output/p.name) for p in latest.values()]
    groups={}; summary=[]; interactions=[]; placement_diff=[]
    for ctrl,qdisc,placement in X1_CONDITIONS:
        rows=[r for r in runs if (r['ctrl'],r['qdisc'],r['placement'])==(ctrl,qdisc,placement)]
        if len(rows)<3: raise ValueError(f'Need three valid runs: {ctrl}, {qdisc}, {placement}')
        for metric in METRICS:
            s=mv([r[metric] for r in rows]); groups[(ctrl,qdisc,placement,metric)]=s['mean']
            summary.append(dict(ctrl=ctrl,qdisc=qdisc,placement=placement,metric=metric,**s))
    for placement in ('under',):
        for metric in METRICS:
            y00=groups[('ctrl_off','off','none',metric)]
            y10=groups[('ctrl_on','off','none',metric)]
            y01=groups[('ctrl_off','fq_codel','none',metric)]
            y11=groups[('ctrl_on','fq_codel',placement,metric)]
            # Interaction = joint change - controller-only change - fq-only change.
            # Zero means additive effects; interpret the sign in the metric's own units.
            interactions.append(dict(placement=placement,metric=metric,controller_effect=y10-y00,
                                     fq_effect=y01-y00,joint_effect=y11-y00,interaction=y11-y10-y01+y00))
    # The instructor clarified the old under/above label as fq_codel leaves vs
    # default pfifo leaves, with the controller ON in both conditions.
    # Pair repetitions before taking the sample variance of the differences.
    paired=lambda ctrl,qdisc,placement,metric:{r['rep']:r[metric] for r in runs if (r['ctrl'],r['qdisc'],r['placement'])==(ctrl,qdisc,placement)}
    for metric in METRICS:
        fq=paired('ctrl_on','fq_codel','under',metric); pfifo=paired('ctrl_on','off','none',metric)
        if fq.keys()!=pfifo.keys(): raise ValueError('fq_codel/pfifo leaf repetitions do not match')
        differences=[fq[rep]-pfifo[rep] for rep in sorted(fq)]
        placement_diff.append(dict(metric=metric,fq_codel_leaf=groups[('ctrl_on','fq_codel','under',metric)],
                                   pfifo_leaf=groups[('ctrl_on','off','none',metric)],
                                   fq_codel_minus_pfifo=st.mean(differences),
                                   n=len(differences),variance=st.variance(differences)))
    # Like N-2, average the per-repetition ratios and report their sample variance.
    ratios=[]; baseline=paired('ctrl_off','off','none','aggregate_mbps')
    for placement in ('under',):
        joint=paired('ctrl_on','fq_codel',placement,'aggregate_mbps')
        if joint.keys()!=baseline.keys() or any(v<=0 for v in baseline.values()):
            raise ValueError('Need matching positive X-1 baseline repetitions')
        ratios.append(dict(placement=placement,metric='aggregate / baseline (%)',
                           **mv([100*joint[rep]/baseline[rep] for rep in sorted(baseline)])))
    table(output/'x1_runs.csv',runs); table(output/'x1_summary.csv',summary); table(output/'x1_interactions.csv',interactions)
    table(output/'x1_placement.csv',placement_diff)
    table(output/'x1_ratios.csv',ratios)
    notes=sorted({r['quality_note'] for r in runs if r.get('quality_note')})
    write_json(output/'x1_results.json',dict(summary=summary,interactions=interactions,placement_diff=placement_diff,ratios=ratios,notes=notes))
    for note in notes: print('X-1 note: '+note)
    rtt=next(d for d in placement_diff if d['metric']=='loaded_rtt_ms')
    print(f'X-1 loaded RTT, controller ON: fq_codel leaves {rtt["fq_codel_leaf"]:.2f} ms, '
          f'pfifo leaves {rtt["pfifo_leaf"]:.2f} ms, '
          f'fq_codel - pfifo = {rtt["fq_codel_minus_pfifo"]:.2f} ms')
    if plot:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,axes=plt.subplots(2,2,figsize=(12,7))
        for ax,metric in zip(axes.flat,METRICS):
            rows=[r for r in summary if r['metric']==metric]
            ax.bar(range(len(rows)),[r['mean'] for r in rows])
            ax.set_xticks(range(len(rows)),[f'{r["ctrl"]}\n{r["qdisc"]}\n{r["placement"]}' for r in rows],fontsize=6)
            ax.set_title(metric)
        fig.tight_layout(); fig.savefig(output/'x1.png',dpi=160); plt.close(fig)
    print(f'X-1 full comparison: {output}'); return dict(summary=summary,interactions=interactions)


def blocks(path,utc_offset='+0000'):
    """Parse epoch/ISO snapshot headers and retain raw-log line references."""
    result=[]; current=None
    for n,line in enumerate(read(path).splitlines(),1):
        if line.startswith('=== EPOCH '):
            current=dict(epoch=float(line.split()[2]),lines=[],source=f'{Path(path).name}:{n}'); result.append(current)
        elif line.startswith('=== '):
            stamp=line.removeprefix('=== ').removeprefix('TIMESTAMP ').removesuffix(' ===')
            date=datetime.fromisoformat(stamp)
            if date.tzinfo is None: date=date.replace(tzinfo=datetime.strptime(utc_offset,'%z').tzinfo)
            current=dict(epoch=date.timestamp(),lines=[],source=f'{Path(path).name}:{n}'); result.append(current)
        elif current is not None: current['lines'].append(line)
    return result


def station_points(folder,meta):
    """Per-MAC signal (dBm), bitrate (Mbit/s), retry/failure counts on the AP clock."""
    result=[]; point=None; mac=None
    for n,line in enumerate(read(Path(folder)/'station_dump.txt').splitlines(),1):
        if line.startswith('=== TIMESTAMP '):
            stamp=line.removeprefix('=== TIMESTAMP ').removesuffix(' ===')
            date=datetime.fromisoformat(stamp)
            if date.tzinfo is None: date=date.replace(tzinfo=datetime.strptime(meta['utc_offset'],'%z').tzinfo)
            point=dict(epoch=date.timestamp(),stations={},source=f'station_dump.txt:{n}'); result.append(point); mac=None
        elif line.startswith('Station ') and point is not None:
            mac=line.split()[1].lower(); point['stations'][mac]={}
        elif point is not None and mac and ':' in line:
            key,value=line.strip().split(':',1)
            if key in ('signal','tx bitrate','tx retries','tx failed'):
                number=re.search(r'-?[\d.]+',value)
                if number: point['stations'][mac][key]=float(number[0])
    return result


def coverage(points,start,end):
    """Require evidence across the window, allowing a 2 s tail and <=3 s sample gaps."""
    if not points or points[0]['epoch']>start or points[-1]['epoch']<end-2:
        raise ValueError('Raw AP evidence does not cover the measurement window')
    if any(b['epoch']-a['epoch']>3 for a,b in zip(points,points[1:]) if a['epoch']<end and b['epoch']>start):
        raise ValueError('Raw AP evidence has a gap longer than three seconds')


def snmp(lines):
    """Pair /proc/net/snmp header/value lines into cumulative IP/TCP counters."""
    result={}
    for a,b in zip(lines,lines[1:]):
        keys=a.split(); values=b.split()
        if keys and values and keys[0]==values[0] and len(keys)==len(values) and all(x.isdigit() for x in values[1:]):
            result.update({keys[0].rstrip(':')+'.'+k:int(v) for k,v in zip(keys[1:],values[1:])})
    return result


def tcp_sockets(point):
    """TCP data per connection from ss -ti; do not compare unrelated socket counters."""
    result={}; key=None
    for line in point['lines']:
        parts=line.split()
        if len(parts)>=4 and parts[0].isdigit() and parts[1].isdigit():
            key=(parts[2],parts[3]); result[key]={}
        elif key and 'cwnd:' in line:
            for name in ('cwnd','rtt','bytes_retrans'):
                match=re.search(r'\b'+name+r':([\d.]+)',line)
                if match: result[key][name]=float(match[1])
            match=re.search(r'\bretrans:\d+/(\d+)',line)
            if match: result[key]['retrans']=int(match[1])
    return result


def evidence(start,end,stations,network,queues,tcp,baseline_phy):
    """Return candidate layers and raw references near a dip; correlations are not proof."""
    layers=set(); refs=set()
    sp=[p for p in stations if start-2<=p['epoch']<=end+2]
    for p in sp:
        refs.add(p['source'])
        for mac,v in p['stations'].items():
            if baseline_phy.get(mac) and v.get('tx bitrate',float('inf'))<.8*baseline_phy[mac]: layers.add('physical: reduced bitrate')
    for a,b in zip(sp,sp[1:]):
        for mac,v in b['stations'].items():
            old=a['stations'].get(mac,{})
            if any(k in v and k in old and v[k]>old[k] for k in ('tx retries','tx failed')): layers.add('link: retries/failures increased')
    # These IP/TCP counters cover the whole AP, so inspect socket/raw logs for attribution.
    np=[p for p in network if start-2<=p['epoch']<=end+2]
    if len(np)>1:
        a=snmp(np[0]['lines']); b=snmp(np[-1]['lines']); refs.update(p['source'] for p in np)
        if any(b.get(k,0)>a.get(k,0) for k in ('Ip.InDiscards','Ip.OutDiscards','Ip.OutNoRoutes')): layers.add('network: IP discard/no-route counter increased')
        if b.get('Tcp.RetransSegs',0)>a.get('Tcp.RetransSegs',0): layers.add('transport: TCP retransmissions increased')
    qp=[p for p in queues if start-2<=p['epoch']<=end+2]
    if len(qp)>1:
        drops=lambda p:sum(map(int,re.findall(r'\bdropped (\d+)', '\n'.join(p['lines']))))
        if drops(qp[-1])>drops(qp[0]): layers.add('queue: qdisc drops increased')
        refs.update(p['source'] for p in qp)
    tp=[p for p in tcp if start-2<=p['epoch']<=end+2]
    refs.update(p['source'] for p in tp)
    for a,b in zip(tp,tp[1:]):
        before=tcp_sockets(a); after=tcp_sockets(b)
        for key,cur in after.items():
            old=before.get(key,{})
            if any(k in cur and k in old and cur[k]>old[k] for k in ('bytes_retrans','retrans')):
                layers.add('transport: socket retransmissions increased')
            if 'cwnd' in old and 'cwnd' in cur and cur['cwnd']<old['cwnd']:
                layers.add('transport: cwnd decreased')
    return '; '.join(sorted(layers)) or 'unresolved; inspect raw evidence','; '.join(sorted(refs))


def x2_fields(folder):
    """Normalize current session labels and get client identities from their raw logs."""
    folder=Path(folder); meta=metadata(folder,'X-2')
    if 'mode' in meta:
        meta['condition']=meta['mode']
        if meta['mode']=='baseline': meta['position']=meta['positions']
    for role in ('A','B'):
        match=re.search(r'\blocal (\S+) port (\d+) connected to',read(folder/f'iperf3_{role}.txt'))
        if not match: raise ValueError(f'{role}: missing client connection identity')
        key=f'client_{role}_ip'
        if key in meta and meta[key]!=match[1]: raise ValueError(f'{role}: client IP differs from session metadata')
        meta[key]=match[1]; meta[f'client_{role}_port']=match[2]
    return meta


def framed_flow(folder,role):
    """Intervals on the client's launch clock; retain setup-time uncertainty explicitly."""
    path=Path(folder)/f'iperf3_{role}.txt'; raw=read(path)
    begin=re.findall(r'^# started_epoch=([\d.]+)$',raw,re.M)
    finish=re.findall(r'^# ended_epoch=([\d.]+)$',raw,re.M)
    if len(begin)!=1 or len(finish)!=1 or not raw.strip().endswith('# COMPLETE') or '# ERROR' in raw:
        raise ValueError(f'{path}: incomplete start/end framing')
    origin=float(begin[0]); end=float(finish[0]); _,duration,_=receiver_summary(path)
    excess=end-origin-duration
    if not all(math.isfinite(v) for v in (origin,end)) or excess<-.1 or excess>5:
        raise ValueError(f'{path}: inconsistent command timestamps/test duration')
    rows=[]
    for n,line in enumerate(raw.splitlines(),1):
        if re.search(r'\b(sender|receiver)\b',line): continue
        match=INTERVAL.search(line)
        if not match: continue
        a,b,value,unit=match.groups(); a=float(a); b=float(b)
        if not 0<b-a<=2.1: raise ValueError(f'{path}:{n}: interval is not a one-second sample')
        if rows and origin+a<rows[-1]['end']-.025: raise ValueError(f'{path}:{n}: overlapping/reordered intervals')
        rows.append(dict(start=origin+a,end=origin+b,mbps=float(value)*RATE_SCALE[unit]))
    if not rows or abs(rows[-1]['end']-origin-duration)>.1: raise ValueError(f'{path}: interval series/summary mismatch')
    quality=dict(role=role,client_launch_epoch=origin,launch_to_exit_excess_s=excess,
                 method='Client launch epoch + iperf relative time; clock offset and connection setup are not removed')
    return rows,quality


def window_rates(folder,condition):
    """Return metadata, start epoch, 60/1800 one-second rows and timing diagnostics."""
    folder=Path(folder); meta=x2_fields(folder)
    if meta['condition']!=condition: raise ValueError(f'{folder}: wrong X-2 condition')
    framed='mode' in meta
    a,qa=framed_flow(folder,'A') if framed else flow(folder,'A')
    b,qb=framed_flow(folder,'B') if framed else flow(folder,'B')
    if (folder/'window.txt').exists():
        w=fields(folder/'window.txt'); start=float(w['start_epoch']); seconds=int(w['duration_s'])
    elif framed:
        # Use a common, whole-second window after both launches. The extra 2 s avoid
        # connection startup; no missing interval is invented or replaced with zero.
        start=math.ceil(max(a[0]['start'],b[0]['start'],float(meta['started_epoch'])))+2
        seconds=60 if condition=='baseline' else 1800
    else:
        raise ValueError('Missing X-2 window.txt')
    if seconds!=(60 if condition=='baseline' else 1800): raise ValueError('Wrong X-2 window duration')
    if start<float(meta['started_epoch']) or start+seconds>float(meta['ended_epoch']): raise ValueError('X-2 window is outside AP session')
    if framed:
        # AP ss snapshots provide a coarse independent clock check. They cannot
        # establish sub-second clock synchronization or the exact first data byte.
        snapshots=blocks(folder/'tcp_ss.txt',meta['utc_offset'])
        for role,q in (('A',qa),('B',qb)):
            peer=meta[f'client_{role}_ip']; port=meta[f'client_{role}_port']
            first=next((p['epoch'] for p in snapshots if any(peer in k[1] and k[1].endswith(':'+port) for k in tcp_sockets(p))),None)
            if first is None or abs(first-q['client_launch_epoch'])>5:
                raise ValueError(f'{role}: client launch/AP socket times differ by >5 s or socket evidence is missing')
            q['first_AP_socket_epoch']=first
            q['AP_socket_minus_launch_s']=first-q['client_launch_epoch']
    return meta,start,bins(a,b,start,seconds),dict(A=qa,B=qb)


def baseline_entries(path,baselines,positions):
    """Use an explicit map, or latest same-date baseline runs per position/repetition."""
    if baselines:
        source=Path(baselines)
        with source.open(encoding='utf-8-sig',newline='') as f:
            return [(r['position'],(source.parent/r['folder']).resolve()) for r in csv.DictReader(f) if r['position'] in positions]
    latest={}
    for folder in sorted(path.parent.iterdir()):
        if not folder.is_dir() or '_X-2_baseline_' not in folder.name or folder.name[:10]!=path.name[:10]: continue
        meta=fields(folder/'session.txt'); position=meta.get('position',meta.get('positions'))
        if position in positions: latest[(position,int(meta['rep']))]=folder
    return [(p,f) for (p,_),f in latest.items()]


def analyze_x2(path,baselines,output,plot=False):
    """Compare all 1800 seconds with same-position baselines; save dips and evidence."""
    path=Path(path); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta,start,rows,timing=window_rates(path,'longrun'); end=start+1800
    positions=meta['positions'].split(',') if 'mode' in meta else [s.strip() for s in read(path/'positions.txt').splitlines() if s.strip()]
    # Repeated visits share the same position's three separate baseline runs.
    if len(positions)!=6: raise ValueError('Need six position entries in visit order')
    # Dictionaries group repeated P1/P2 visits by physical position, not visit number.
    groups={p:[] for p in positions}; phy={p:{} for p in positions}; seen=set(); baseline_runs=[]
    for position,folder in baseline_entries(path,baselines,groups):
        if folder in seen: raise ValueError('Duplicate baseline folder')
        seen.add(folder); bm,bs,br,bq=window_rates(folder,'baseline')
        if bm['position']!=position or any(bm[k]!=meta[k] for k in ('client_A_ip','client_B_ip')):
            raise ValueError('Baseline position/client settings do not match')
        # First average each separate 60 s run, then average the runs per position.
        groups[position].append(st.mean(r['aggregate_mbps'] for r in br))
        baseline_runs.append(dict(position=position,folder=str(folder),start_epoch=bs,mean_mbps=groups[position][-1],timing=bq))
        for p in station_points(folder,bm):
            if bs<=p['epoch']<=bs+60:
                for mac,v in p['stations'].items():
                    if v.get('tx bitrate',0)>0: phy[position].setdefault(mac,[]).append(v['tx bitrate'])
    for p,v in groups.items():
        if len(v)<3 or st.mean(v)<=0: raise ValueError(f'Need three positive, separate 60-second baselines for {p}')
    baseline_stats={p:mv(v) for p,v in groups.items()}
    moves=[(float(s.split()[0]),s.split()[1]) for s in read(path/'moves.txt').splitlines() if s.strip()]
    if [p for _,p in moves]!=positions or not moves[0][0]<=start<moves[1][0] or moves[-1][0]>=end or any(b[0]<=a[0] for a,b in zip(moves,moves[1:])):
        raise ValueError('Need initial position and five actual moves in order within the window')
    stations=station_points(path,meta)
    network=blocks(path/'network_counters.txt',meta['utc_offset']) if (path/'network_counters.txt').exists() else []
    queues=blocks(path/('tc_qdisc.txt' if 'mode' in meta else 'x_qdisc.txt'),meta['utc_offset'])
    tcp=blocks(path/('tcp_ss.txt' if 'mode' in meta else 'tcp_state.txt'),meta['utc_offset'])
    for series in (stations,queues,tcp): coverage(series,start,end)
    if network: coverage(network,start,end)
    # Select the latest actual arrival, rather than assuming moves happened exactly on time.
    times=[t for t,_ in moves]
    for r in rows:
        position=moves[max(0,bisect.bisect_right(times,r['epoch'])-1)][1]; baseline=baseline_stats[position]['mean']
        # A >=20% drop means rate <=80% of baseline. Keep and flag arrival-straddling bins.
        r.update(position=position,baseline_mbps=baseline,threshold_mbps=.8*baseline,
                 percent_of_baseline=100*r['aggregate_mbps']/baseline,low=r['aggregate_mbps']<=.8*baseline,
                 movement_bin=any(r['epoch']<t<r['epoch']+1 for t in times[1:]))
    # Merge consecutive low seconds only within one position, then attach layer evidence.
    anomalies=[]; i=0
    while i<len(rows):
        if not rows[i]['low']: i+=1; continue
        j=i+1
        while j<len(rows) and rows[j]['low'] and rows[j]['position']==rows[i]['position']: j+=1
        p=rows[i]['position']; reference={mac:st.median(v) for mac,v in phy[p].items()}
        layers,refs=evidence(start+i,start+j,stations,network,queues,tcp,reference)
        anomalies.append(dict(start_s=i,end_s=j,position=p,duration_s=j-i,
                              minimum_percent_of_baseline=min(r['percent_of_baseline'] for r in rows[i:j]),
                              candidate_layers=layers,raw_evidence=refs,movement_bin=any(r['movement_bin'] for r in rows[i:j])))
        i=j
    table(output/'x2_timeseries.csv',rows); table(output/'x2_baselines.csv',[dict(position=p,**v) for p,v in baseline_stats.items()])
    if anomalies:
        table(output/'x2_anomalies.csv',anomalies)
    else:
        (output/'x2_anomalies.csv').write_text('start_s,end_s,position,duration_s,minimum_percent_of_baseline,candidate_layers,raw_evidence,movement_bin\n',encoding='utf-8')
    result=dict(samples=len(rows),low_seconds=sum(r['low'] for r in rows),low_intervals=len(anomalies),
                start_epoch=start,end_epoch=end,baselines=baseline_stats,baseline_runs=baseline_runs,timing=timing,anomalies=anomalies,
                moves=[dict(epoch=t,position=p,schedule_error_s=t-moves[0][0]-300*i) for i,(t,p) in enumerate(moves)],
                note='Contiguous low seconds within one position count as one interval. Movement bins are retained. Layer correlations are not causal proof.',
                network_evidence='IP counters + qdisc' if network else 'qdisc only; IP counters were not collected')
    if 'mode' in meta:
        result['timing_note']='Launch-clock alignment with a coarse AP socket check; startup/clock uncertainty can shift one-second dip boundaries.'
        print('X-2 note: '+result['timing_note'])
    if not network: print('X-2 note: IP counters were not collected; use qdisc/TCP evidence without ruling out other network causes.')
    write_json(output/'x2_results.json',result)
    if plot:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots(figsize=(12,4))
        ax.plot(range(1800),[r['aggregate_mbps'] for r in rows],label='A+B received throughput')
        ax.plot(range(1800),[r['threshold_mbps'] for r in rows],'--',label='80% same-position baseline')
        for t,_ in moves[1:]: ax.axvline(t-start,color='gray',alpha=.4)
        ax.set(xlabel='Elapsed seconds',ylabel='Mbit/s',xlim=(0,1800)); ax.legend()
        fig.tight_layout(); fig.savefig(output/'x2.png',dpi=160); plt.close(fig)
    print(f'X-2: all {len(rows)} seconds, {len(anomalies)} low-throughput intervals; output: {output}')
    return rows,anomalies
