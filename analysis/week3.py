#!/usr/bin/env python3
"""A-1/A-2 raw-log analysis, following analysis/week2.py's command-line style.

  python3 analysis/week3.py --a1 logs/<session>
  python3 analysis/week3.py --a2 logs/<session>
  python3 analysis/week3.py --logs logs --plot

Keep the latest session per condition/repetition. Reject incomplete or failed
runs; never silently replace them with earlier successes. Units: ms and ms^2.
"""
import argparse
import csv
from datetime import datetime
from pathlib import Path
import re
import statistics as st

# Inputs: session/state metadata and original logger files in each session folder.
# A-1 adds dns_client.txt and dnsmasq_queries.txt; A-2 adds http_A/B.txt and http_server.log.
# Outputs: sample/summary CSVs, DNS CDF/TTL comparison CSVs and optional CDF plots.

def stats(values):
    """For ms samples, return count, mean, median, sample variance (ms^2) and p95."""
    values = sorted(values)
    # Linear interpolation between adjacent sorted samples at zero-based index (n-1)*0.95.
    k = (len(values)-1)*.95
    lo = int(k)
    return dict(n=len(values), mean=st.mean(values), median=st.median(values),
                variance=st.variance(values) if len(values)>1 else None,
                p95=values[lo]+(k-lo)*(values[min(lo+1,len(values)-1)]-values[lo]))


def read(path):
    """Read original text logs as UTF-8, replacing undecodable characters."""
    return Path(path).read_text(encoding='utf-8', errors='replace')


def table(path, rows):
    """Write non-empty result rows as CSV with column names from the first row."""
    if not rows:
        return
    with Path(path).open('w', newline='', encoding='utf-8') as f:
        w=csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def metadata(folder, item):
    """Require a completed AP run, matching item and retained station/survey/qdisc logs."""
    folder=Path(folder)
    if read(folder/'state.txt').strip()!='COMPLETE':
        raise ValueError(f'{folder}: AP session did not complete')
    meta=dict(line.split('=',1) for line in read(folder/'session.txt').splitlines() if '=' in line)
    if meta.get('item')!=item:
        raise ValueError(f'{folder}: wrong experiment type')
    for name in ('station_dump.txt','survey_dump.txt','tc_qdisc.txt'):
        if not (folder/name).is_file() or not (folder/name).stat().st_size:
            raise ValueError(f'{folder}: missing original logger output {name}')
    return meta


def answers(raw):
    """Extract A-record owner, TTL in seconds and IPv4 address from dig output."""
    return [(owner.lower().rstrip('.'), int(ttl), addr) for owner,ttl,addr in
            re.findall(r'^([^;\s]+)\s+(\d+)\s+IN\s+A\s+([0-9.]+)\s*$',raw,re.M)]


def dns_groups(raw, client_ip):
    """Group one client's dnsmasq messages by query serial, retaining evidence lines."""
    # dnsmasq --log-queries=extra: serial, requestor IP[/port], message.
    groups={}
    for line_no,line in enumerate(raw.splitlines(),1):
        m=re.search(r'(?:^|\s)(\d+)\s+('+re.escape(client_ip)+r'(?:/\d+)?)\s+(.*)$',line)
        if not m:
            continue
        serial,_,message=m.groups()
        group=groups.setdefault(serial,{'lines':[], 'line':line_no})
        group['lines'].append(message)
        q=re.match(r'query\[A\]\s+(\S+)\s+from\s+',message)
        if q:
            group['domain']=q.group(1).lower().rstrip('.')
    return [g for g in groups.values() if 'domain' in g]


def analyze_a1(folder, output):
    """Validate 100 DNS timings and cache evidence; save distributions and optional TTL comparison."""
    folder=Path(folder); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta=metadata(folder,'A-1'); raw=read(folder/'dns_client.txt')
    header=re.search(r'^# condition=(\w+) client_ip=(\S+) server=(\S+) count=100$',raw,re.M)
    if not header or header[1]!=meta['condition'] or '# COMPLETE' not in raw or '# ERROR' in raw:
        raise ValueError(f'{folder}: incomplete/mismatched DNS client log')
    mode,client_ip,_=header.groups()
    begin=re.search(r'^# measurement_start=([\d.]+)$',raw,re.M)
    end=re.search(r'^# measurement_end=([\d.]+)$',raw,re.M)
    if not begin or not end or float(end[1])-float(begin[1])<60:
        raise ValueError('DNS measurement must cover at least 60 seconds')
    chunks=re.findall(r'^# BEGIN (\w+) domain=(\S+) epoch=([\d.]+)\n(.*?)^# END \1 status=(\d+) epoch=([\d.]+)$',raw,re.M|re.S)
    blocks={}; order=[]
    for label,domain,start,body,status,end in chunks:
        if label in blocks or status!='0' or 'status: NOERROR,' not in body or not answers(body):
            raise ValueError('Duplicate, failed or empty DNS response')
        blocks[label]=(domain.lower().rstrip('.'),body)
        if label!='authority': order.append(label)
    # Warmup fills the cache; the direct authoritative query is a separate TTL reference.
    expected=(['warmup'] if mode in ('hit','ttl') else [])+[str(i) for i in range(1,101)]
    if order!=expected:
        raise ValueError('Need all 100 DNS samples in order, with the correct warmup')
    domains=[blocks[str(i)][0] for i in range(1,101)]
    if (mode=='miss' and len(set(domains))!=100) or (mode!='miss' and len(set(domains))!=1):
        raise ValueError('Wrong domain sequence for this DNS condition')
    # Verify what the AP actually did, rather than trusting the requested condition name.
    groups=[g for g in dns_groups(read(folder/'dnsmasq_queries.txt'),client_ip)
            if g['domain'] in set(domains)]
    if len(groups)!=len(order) or [g['domain'] for g in groups]!=[blocks[k][0] for k in order]:
        raise ValueError('AP query log does not match client queries; inspect background traffic/missing logs')
    measured=groups[1:] if mode in ('hit','ttl') else groups
    rows=[]
    for i,g in enumerate(measured,1):
        forwarded=any(x.startswith('forwarded ') for x in g['lines'])
        cached=any(x.startswith('cached ') for x in g['lines'])
        if (mode in ('hit','ttl') and (not cached or forwarded)) or (mode in ('miss','disabled') and not forwarded):
            raise ValueError(f'sample {i}: AP log does not prove the requested cache condition')
        match=re.search(r'Query time:\s*(\d+)\s*msec',blocks[str(i)][1])
        if not match:
            raise ValueError(f'sample {i}: missing Query time')
        rows.append(dict(sample=i,domain=domains[i-1],query_ms=int(match[1]),
                         evidence=f'dnsmasq_queries.txt:{g["line"]}'))
    table(output/'dns_samples.csv',rows)
    # Empirical CDF: the i-th sorted response time has cumulative probability i/100.
    table(output/'dns_cdf.csv',[dict(query_ms=v,cumulative_probability=(i+1)/100)
                               for i,v in enumerate(sorted(r['query_ms'] for r in rows))])
    result=stats([r['query_ms'] for r in rows])
    ttl_rows=[]
    if mode=='ttl':
        if 'authority' not in blocks or not re.search(r'flags:[^;]*\baa\b',blocks['authority'][1]):
            raise ValueError('TTL comparison needs the actual authoritative aa answer')
        # TTL belongs to the RRset (owner name + type A), not to one address: geo-DNS
        # names (e.g. google.com) return different addresses to the AP's upstream and to B.
        # TTL difference = AP reply - authoritative reply.
        reference={name:ttl for name,ttl,_ in answers(blocks['authority'][1])}
        for label in expected:
            for name,ttl,addr in answers(blocks[label][1]):
                if name in reference:
                    ttl_rows.append(dict(sample=label,name=name,address=addr,
                                         authoritative_ttl_s=reference[name],ap_ttl_s=ttl,
                                         difference_s=ttl-reference[name],min_cache_ttl_s=int(meta['min_ttl'])))
        if {r['sample'] for r in ttl_rows}!=set(expected):
            raise ValueError('Authoritative/AP answers have no matching A record name in some samples')
        table(output/'ttl_comparison.csv',ttl_rows)
    table(output/'dns_summary.csv',[dict(condition=mode,**result)])
    print(f'A-1 {mode}: {result}; output: {output}')
    return meta,result,rows


def http_values(path):
    """Return 100 curl completion times in ms; reject incomplete or wrong-size downloads."""
    raw=read(path)
    if '# COMPLETE' not in raw or '# ERROR' in raw:
        raise ValueError(f'{path}: incomplete HTTP download')
    samples=re.findall(r'^# curl (\d+) (\d+) (\d+) ([\d.]+)$',raw,re.M)
    if [int(s[0]) for s in samples]!=list(range(1,101)):
        raise ValueError(f'{path}: need 100 unique, ordered raw curl results')
    values=[]
    for number,status,size,seconds in samples:
        if status!='200' or int(size)!=2097152 or float(seconds)<=0:
            raise ValueError(f'{path}: failed/partial HTTP segment {number}')
        values.append(float(seconds)*1000)
    return values


def access_requests(raw,ip,offset):
    """For one client, return (segment, HTTP status, AP epoch) from server access logs."""
    result=[]
    pattern=r'^'+re.escape(ip)+r'\s+-\s+-\s+\[([^]]+)\]\s+"GET /segments/seg_(\d+)\.bin HTTP/[^" ]+"\s+(\d+)'
    for line in raw.splitlines():
        m=re.search(pattern,line)
        if m:
            stamp,seg,status=m.groups()
            ts=datetime.strptime(stamp+' '+offset,'%d/%b/%Y %H:%M:%S %z').timestamp()
            result.append((int(seg),int(status),ts))
    return result


def analyze_a2(folder,output,item='A-2'):
    """Check concurrent A/B HTTP runs and save each client's p95; also used by X-1."""
    folder=Path(folder); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    meta=metadata(folder,item); access=read(folder/'http_server.log')
    rows=[]; starts=[]
    for role in ('A','B'):
        values=http_values(folder/f'http_{role}.txt')
        req=access_requests(access,meta[f'client_{role}_ip'],meta['utc_offset'])
        if [s[0] for s in req]!=list(range(1,101)) or any(s[1]!=200 for s in req):
            raise ValueError(f'{role}: AP access log must contain all 100 successful requests in order')
        starts.append(req[0][2])
        # Access log timestamps have one-second resolution and mark the response
        # headers, not download completion. Add duration and a rounding margin.
        if req[0][2]+1<float(meta['started_epoch']) or any(t+values[i]/1000+1>float(meta['ended_epoch']) for i,(_,_,t) in enumerate(req)):
            raise ValueError(f'{role}: cannot confirm downloads finished while the AP condition was active; use a longer session')
        rows.append(dict(client=role,**stats(values)))
        table(output/f'http_{role}_samples.csv',[dict(segment=i+1,completion_ms=v) for i,v in enumerate(values)])
    # AP log timestamps have second resolution; allow at most two seconds between starts.
    if abs(starts[0]-starts[1])>2:
        raise ValueError('Clients did not start together: AP access-log start difference exceeds 2 seconds')
    table(output/'http_summary.csv',rows)
    print(f'{item} {meta["condition"]}: {rows}; AP start difference={abs(starts[0]-starts[1])} s; output: {output}')
    return meta,rows


def analyze_all(logs,output,plot=False):
    """Keep the latest run per condition/rep and summarize >=3 valid repetitions."""
    logs=Path(logs); output=Path(output); latest={}
    for folder in sorted(logs.iterdir()):
        m=re.search(r'_(A-[12])_(hit|miss|disabled|ttl|ctrl_off|ctrl_on)_r(\d+)$',folder.name)
        if folder.is_dir() and m:
            latest[m.groups()]=folder
    groups={}; cdfs={}
    for (item,condition,rep),folder in latest.items():
        dest=output/folder.name
        if item=='A-1':
            _,s,rows=analyze_a1(folder,dest)
            groups.setdefault((item,condition,'DNS mean'),[]).append(s['mean'])
            # 4_results.xlsx asks for DNS median; retain the mean as an extra summary.
            groups.setdefault((item,condition,'DNS median'),[]).append(s['median'])
            cdfs.setdefault(condition,[]).extend(r['query_ms'] for r in rows)
        else:
            _,rows=analyze_a2(folder,dest)
            for r in rows:
                groups.setdefault((item,condition,f'{r["client"]} HTTP p95'),[]).append(r['p95'])
    required=[('A-1',c,'DNS median') for c in ('hit','miss','disabled','ttl')]
    required += [('A-2',c,f'{r} HTTP p95') for c in ('ctrl_off','ctrl_on') for r in ('A','B')]
    missing=[str(k) for k in required if len(groups.get(k,[]))<3]
    if missing:
        raise ValueError('Need three valid repetitions for: '+', '.join(missing))
    # Repeat-level statistics use each run's DNS mean/median or HTTP p95, not pooled samples.
    summary=[dict(item=k[0],condition=k[1],metric=k[2],repetitions=len(v),
                  mean_ms=st.mean(v),variance_ms2=st.variance(v)) for k,v in groups.items()]
    output.mkdir(parents=True,exist_ok=True); table(output/'week3_summary.csv',summary)
    if plot:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,ax=plt.subplots()
        for mode,values in cdfs.items():
            if mode!='ttl':
                ax.step(sorted(values),[(i+1)/len(values) for i in range(len(values))],where='post',label=mode)
        ax.set(xlabel='DNS Query time (ms)',ylabel='Cumulative probability'); ax.legend()
        fig.tight_layout(); fig.savefig(output/'a1_cdf.png',dpi=160); plt.close(fig)
    print(f'Week-3 repeated-run mean/sample variance: {output / "week3_summary.csv"}')


def main():
    """Dispatch one A-1/A-2 session or the combined repeated-run summary."""
    p=argparse.ArgumentParser(description=__doc__)
    choice=p.add_mutually_exclusive_group()
    choice.add_argument('--a1',metavar='DIR'); choice.add_argument('--a2',metavar='DIR')
    p.add_argument('--logs',default='logs'); p.add_argument('--output',default='analysis/out/week3')
    p.add_argument('--plot',action='store_true')
    a=p.parse_args()
    try:
        if a.a1: analyze_a1(a.a1,a.output)
        elif a.a2: analyze_a2(a.a2,a.output)
        else: analyze_all(a.logs,a.output,a.plot)
    except (ValueError,OSError,KeyError) as exc:
        p.error(str(exc))


if __name__=='__main__':
    main()
