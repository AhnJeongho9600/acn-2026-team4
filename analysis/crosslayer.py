#!/usr/bin/env python3
"""X-1/X-2 analysis from ordinary shell/iperf/logger text files.

Client scripts collect data; files are copied to the AP folder as in T-3.
No crosslayer_client.py/crosslayer_server.py, upload API, or client JSON is used.
AP iperf interval-output timestamps align received client rates and ping samples.
This is output-based interval alignment, not packet-level clock synchronization.
"""
import bisect
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import re
import statistics as st

from week3 import metadata, read, table, analyze_a2, access_requests

# Inputs: session.txt, AP/client iperf logs, ping_A.txt and original AP logger files.
# X-1 also uses HTTP client/access logs and IFB counters; X-2 uses window.txt,
# moves.txt, positions.txt, per-layer snapshots and a position-to-baseline CSV.
# Outputs: per-run/comparison CSVs, timing/result JSON and optional PNG plots.
# Throughput is Mbit/s; RTT/HTTP times are ms; timestamps/durations are seconds.
INTERVAL=re.compile(r'\[\s*\d+\]\s+(\d+\.\d+)\s*-\s*(\d+\.\d+)\s+sec\s+\S+\s+\S+\s+([\d.]+)\s+([KMG]?bits/sec)')
METRICS=('aggregate_mbps','loaded_rtt_ms','http_A_p95_ms','http_B_p95_ms')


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


def x1_session(folder,output):
    """Validate one X-1 run and save aggregate rate, loaded RTT and A/B HTTP p95."""
    folder=Path(folder); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta=metadata(folder,'X-1')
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


# Five X-1 conditions (ctrl, qdisc, placement). Placement only matters when HTB and
# fq_codel are both present, so the first three are shared by both placements.
X1_CONDITIONS=(('ctrl_off','pfifo_fast','none'),('ctrl_on','pfifo_fast','none'),
               ('ctrl_off','fq_codel','none'),('ctrl_on','fq_codel','under'),('ctrl_on','fq_codel','above'))


def analyze_x1(path,output,plot=False):
    """Analyze one run or all 5 conditions (X1_CONDITIONS), with >=3 runs per condition."""
    path=Path(path); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    if (path/'session.txt').exists():
        result=x1_session(path,output); print(result); return result
    # A later run replaces the same condition/rep; failed latest runs are not skipped.
    latest={}
    for p in sorted(path.iterdir()):
        if p.is_dir() and '_X-1_' in p.name and (p/'session.txt').exists():
            m=fields(p/'session.txt')
            latest[(m['ctrl'],m['qdisc'],m['placement'],int(m['rep']))]=p
    runs=[x1_session(p,output/p.name) for p in latest.values()]
    groups={}; summary=[]; interactions=[]; placement_diff=[]
    for ctrl,qdisc,placement in X1_CONDITIONS:
        rows=[r for r in runs if (r['ctrl'],r['qdisc'],r['placement'])==(ctrl,qdisc,placement)]
        if len(rows)<3: raise ValueError(f'Need three valid runs: {ctrl}, {qdisc}, {placement}')
        for metric in METRICS:
            s=mv([r[metric] for r in rows]); groups[(ctrl,qdisc,placement,metric)]=s['mean']
            summary.append(dict(ctrl=ctrl,qdisc=qdisc,placement=placement,metric=metric,**s))
    for placement in ('under','above'):
        for metric in METRICS:
            y00=groups[('ctrl_off','pfifo_fast','none',metric)]
            y10=groups[('ctrl_on','pfifo_fast','none',metric)]
            y01=groups[('ctrl_off','fq_codel','none',metric)]
            y11=groups[('ctrl_on','fq_codel',placement,metric)]
            # Interaction = joint change - controller-only change - fq-only change.
            # Zero means additive effects; interpret the sign in the metric's own units.
            interactions.append(dict(placement=placement,metric=metric,controller_effect=y10-y00,
                                     fq_effect=y01-y00,joint_effect=y11-y00,interaction=y11-y10-y01+y00))
    # 4_results X-1 "RTT difference: fq_codel under HTB vs above HTB" = under - above (both on).
    for metric in METRICS:
        placement_diff.append(dict(metric=metric,under=groups[('ctrl_on','fq_codel','under',metric)],
                                   above=groups[('ctrl_on','fq_codel','above',metric)],
                                   under_minus_above=groups[('ctrl_on','fq_codel','under',metric)]
                                   -groups[('ctrl_on','fq_codel','above',metric)]))
    table(output/'x1_runs.csv',runs); table(output/'x1_summary.csv',summary); table(output/'x1_interactions.csv',interactions)
    table(output/'x1_placement.csv',placement_diff)
    write_json(output/'x1_results.json',dict(summary=summary,interactions=interactions,placement_diff=placement_diff))
    rtt=next(d for d in placement_diff if d['metric']=='loaded_rtt_ms')
    print(f'X-1 loaded RTT, both on: under {rtt["under"]:.2f} ms, above {rtt["above"]:.2f} ms, '
          f'under - above = {rtt["under_minus_above"]:.2f} ms')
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


def blocks(path):
    """Parse AP epoch-delimited snapshots and retain raw-log line references."""
    result=[]; current=None
    for n,line in enumerate(read(path).splitlines(),1):
        if line.startswith('=== EPOCH '):
            current=dict(epoch=float(line.split()[2]),lines=[],source=f'{Path(path).name}:{n}'); result.append(current)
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
    refs.update(p['source'] for p in tcp if start-2<=p['epoch']<=end+2)
    return '; '.join(sorted(layers)) or 'unresolved; inspect raw evidence','; '.join(sorted(refs))


def window_rates(folder,condition):
    """Return metadata, start epoch, 60/1800 one-second rows and timing diagnostics."""
    folder=Path(folder); meta=metadata(folder,'X-2')
    if meta['condition']!=condition: raise ValueError(f'{folder}: wrong X-2 condition')
    w=fields(folder/'window.txt'); start=float(w['start_epoch']); seconds=int(w['duration_s'])
    if seconds!=(60 if condition=='baseline' else 1800): raise ValueError('Wrong X-2 window duration')
    if start<float(meta['started_epoch']) or start+seconds>float(meta['ended_epoch']): raise ValueError('X-2 window is outside AP session')
    a,qa=flow(folder,'A'); b,qb=flow(folder,'B')
    return meta,start,bins(a,b,start,seconds),dict(A=qa,B=qb)


def analyze_x2(path,baselines,output,plot=False):
    """Compare all 1800 seconds with same-position baselines; save dips and evidence."""
    path=Path(path); baselines=Path(baselines); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta,start,rows,timing=window_rates(path,'longrun'); end=start+1800
    positions=[s.strip() for s in read(path/'positions.txt').splitlines() if s.strip()]
    # Repeated visits share the same position's three separate baseline runs.
    if len(positions)!=6: raise ValueError('Need six position entries in visit order')
    # Dictionaries group repeated P1/P2 visits by physical position, not visit number.
    groups={p:[] for p in positions}; phy={p:{} for p in positions}; seen=set()
    with baselines.open(encoding='utf-8-sig',newline='') as f:
        for entry in csv.DictReader(f):
            position=entry['position']; folder=(baselines.parent/entry['folder']).resolve()
            if position not in groups: continue
            if folder in seen: raise ValueError('Duplicate baseline folder')
            seen.add(folder); bm,bs,br,_=window_rates(folder,'baseline')
            if bm['position']!=position or any(bm[k]!=meta[k] for k in ('client_A_ip','client_B_ip')):
                raise ValueError('Baseline position/client settings do not match')
            # First average each separate 60 s run, then average the runs per position.
            groups[position].append(st.mean(r['aggregate_mbps'] for r in br))
            for p in station_points(folder,bm):
                if bs<=p['epoch']<=bs+60:
                    for mac,v in p['stations'].items():
                        if v.get('tx bitrate',0)>0: phy[position].setdefault(mac,[]).append(v['tx bitrate'])
    for p,v in groups.items():
        if len(v)<3 or st.mean(v)<=0: raise ValueError(f'Need three positive, separate 60-second baselines for {p}')
    baseline_stats={p:mv(v) for p,v in groups.items()}
    moves=[(float(s.split()[0]),s.split()[1]) for s in read(path/'moves.txt').splitlines() if s.strip()]
    if [p for _,p in moves]!=positions or abs(moves[0][0]-start)>.01 or moves[-1][0]>=end or any(b[0]<=a[0] for a,b in zip(moves,moves[1:])):
        raise ValueError('Need initial position and five actual moves in order within the window')
    stations=station_points(path,meta); network=blocks(path/'network_counters.txt'); queues=blocks(path/'x_qdisc.txt'); tcp=blocks(path/'tcp_state.txt')
    for series in (stations,network,queues,tcp): coverage(series,start,end)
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
    result=dict(samples=len(rows),start_epoch=start,end_epoch=end,baselines=baseline_stats,timing=timing,anomalies=anomalies,
                moves=[dict(epoch=t,position=p,schedule_error_s=t-start-300*i) for i,(t,p) in enumerate(moves)],
                note='Output-based interval alignment; AP-wide counter correlations are evidence, not causal proof. Movement bins are retained.')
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
