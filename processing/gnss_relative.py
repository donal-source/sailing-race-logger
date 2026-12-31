"""Experimental moving-phone relative code and FLOAT carrier positioning.
Outputs B minus A in local ENU; no fixed baseline or surveyed rover coordinates.
"""
import argparse
import bisect
import csv
import json
import math
from collections import Counter
from itertools import groupby
import numpy as np
import gnss_differential as g
import gnss_multi as multi
import gnss_motion as motion
import gnss_ppk as ppk
from srl_process import Recording, clock_anchor, number, NS, GPS_EPOCH_NS

MAX_SKEW_NS = 2_000_000
MAX_BASELINE = 1000.0

def raw_epochs(rec, nav, positions, systems):
    if rec.manifest.get('platform') not in (None, 'android'):
        raise ValueError('Android raw GNSS required')
    pending = iter(groupby(rec.rows('gnss_measurements'), key=lambda r:int(r['epoch_id'])))
    current = next(pending, None)
    last = None
    for e in rec.rows('gnss_epochs'):
        eid = int(e['epoch_id'])
        raw = []
        if current and current[0] < eid: raise ValueError('Unmatched measurement epoch')
        if current and current[0] == eid:
            raw = list(current[1]); current = next(pending, None)
        clk = clock_anchor(e); utc = clk[1] if clk else None
        p = positions.pop(eid, None)
        if p is None or 'standalone_status' not in p or int(p['monotonic_ns']) != int(e['monotonic_ns']) or int(p['clock_discontinuity']) != int(e['hardware_clock_discontinuity_count']) or (int(p['utc_epoch_ns']) if p['utc_epoch_ns'] else None) != utc:
            raise ValueError('Raw standalone code CSV does not match recording')
        a = motion.anchor_position(p, 'standalone') if clk else None
        row = dict(id=eid, utc=utc, mono=int(e['monotonic_ns']), clock=int(e['hardware_clock_discontinuity_count']), seed=a[0] if a else None, values={})
        if any(r['monotonic_ns'] != e['monotonic_ns'] for r in raw): raise ValueError('Measurement timestamp mismatch')
        if utc is None or a is None:
            yield row; continue
        if last is not None and utc <= last: raise ValueError('Nonmonotonic valid UTC')
        last = utc
        if int(e['leap_second']) != nav.leap: raise ValueError('Leap second mismatch')
        rx = utc - GPS_EPOCH_NS + nav.leap*NS
        values = {}; dupes = set()
        for r in raw:
            s, _ = multi.phone_signal(e,r,rx)
            if s is None or s.sat[0] not in systems or s.sig != 'C1C' or abs(s.t-rx/NS) > .020: continue
            if s.sat in values: dupes.add(s.sat)
            o = multi.prepare([s],nav).get((s.sat,s.sig))
            if o is None: continue
            adr = number(r,'adr_m'); pu = number(r,'adr_uncertainty_m')
            try: valid = motion.phase_ok(int(r['adr_state']))
            except (ValueError, KeyError): valid = False
            if not valid or adr is None or pu is None or not 0 < pu <= 1: adr = pu = None
            rate = number(r,'pseudorange_rate_mps'); ru = number(r,'pseudorange_rate_uncertainty_mps')
            if rate is None or ru is None or not 0 < ru <= 2: rate = ru = None
            values[s.sat] = (s,o,adr,pu,rate,ru)
        row['values'] = {k:v for k,v in values.items() if k not in dupes}
        yield row
    if current or positions: raise ValueError('Unmatched raw/code epochs')

def match_epochs(a,b,skew=MAX_SKEW_NS):
    """One-to-one mutual-nearest UTC matching, never reuse or interpolate phase."""
    av=[(r['utc'],i) for i,r in enumerate(a) if r['utc'] is not None and r['seed'] is not None]
    bv=[(r['utc'],i) for i,r in enumerate(b) if r['utc'] is not None and r['seed'] is not None]
    def nearest(t,seq):
        i=bisect.bisect_left(seq,(t,-1))
        choices=seq[max(0,i-1):i+1]
        if not choices: return None
        d=sorted((abs(t-x),j) for x,j in choices)
        return d[0][1] if d[0][0]<=skew and (len(d)==1 or d[0][0]!=d[1][0]) else None
    return {i:j for t,i in av if (j:=nearest(t,bv)) is not None and nearest(b[j]['utc'],av)==i}

def residual(v,x,nav,phase=False):
    s,o,adr,pu,rate,ru=v
    rho,grad,el,az=g.geometry(o.pos,x)
    if phase:
        value=adr+(o.p-s.p)-rho-ppk.phase_atmosphere(nav,x,s.t,el,az)
    else:
        value=o.p-rho-multi.atmosphere(nav,x,s.t,el,az,s.freq)
    return value,grad,el

def code_fit(obs):
    """Robust per-epoch common-view linear fit, one nuisance clock per system."""
    counts=Counter(o.sat[0] for o in obs)
    obs=[o for o in obs if counts[o.sat[0]]>=2]
    if not ppk.geometry_good(obs):return None
    systems=sorted({o.sat[0] for o in obs})
    H=np.array([[*o.grad,*[float(o.sat[0]==k) for k in systems]] for o in obs])
    y=np.array([o.y for o in obs]); sigma=np.array([o.sigma for o in obs])
    w=1/sigma**2
    for _ in range(5):
        d=np.linalg.lstsq(H*np.sqrt(w[:,None]),y*np.sqrt(w),rcond=None)[0]
        r=y-H@d
        w=1/sigma**2*np.minimum(1,2.5/np.maximum(abs(r/sigma),1e-12))
    inliers=[o for o,e in zip(obs,r) if abs(e)<=max(10,4*o.sigma)]
    if not ppk.geometry_good(inliers) or np.linalg.norm(d[:3])>MAX_BASELINE or np.sqrt(np.mean(r*r))>30:return None
    return d[:3],float(np.sqrt(np.mean(r*r)))

def pair_rows(a,b,nav):
    matches=match_epochs(a,b); rows=[]; previous=None; prev={}; arc=0; stats=Counter()
    for i,ra in enumerate(a):
        j=matches.get(i); rb=b[j] if j is not None else None
        row=dict(a=ra,b=rb,obs=[],status='unmatched_epoch',code=None,anchor_sigma=None)
        rows.append(row)
        if rb is None: previous=None; prev={};continue
        xa,xb=ra['seed'],rb['seed']; enu=g.enu_matrix(xa)
        if np.linalg.norm(xb-xa)>MAX_BASELINE:
            row['status']='baseline_too_long';previous=None;prev={};continue
        row['independent']=enu@(xb-xa)
        common={}
        for sat in sorted(ra['values'].keys() & rb['values'].keys()):
            va,vb=ra['values'][sat],rb['values'][sat]
            # Require equivalent transmit orbit and nearly simultaneous measurement.
            if va[1].key!=vb[1].key or abs(va[0].t-vb[0].t)>.002:continue
            ya,_,ea=residual(va,xa,nav);yb,gb,eb=residual(vb,xa,nav)
            if min(ea,eb)<math.radians(10):continue
            sig=max(2.,math.hypot(va[1].sigma,vb[1].sigma))/max(.3,math.sin(min(ea,eb)))
            common[sat]=(va,vb,ppk.Phase(sat,0,yb-ya,enu@gb,sig))
        fit=code_fit([v[2] for v in common.values()])
        if fit is None:
            row['status']='code_geometry_or_quality';previous=None;prev={};continue
        d,rms=fit;row.update(code=d,code_rms=rms,common_count=len(common),anchor_sigma=5.,status='insufficient_phase',assumed=any(v[0][0].assumed or v[1][0].assumed for v in common.values()))
        x=xa+enu.T@d
        continuous=previous is not None and motion.contiguous(previous['a'],ra) and motion.contiguous(previous['b'],rb)
        values={};innov={}
        for sat,(va,vb,_) in sorted(common.items()):
            if va[2] is None or vb[2] is None:continue
            ya,_,ea=residual(va,xa,nav,True);yb,gb,eb=residual(vb,x,nav,True)
            if min(ea,eb)<math.radians(10):continue
            sig=max(.05,math.hypot(va[3],vb[3]))/max(.3,math.sin(min(ea,eb)))
            old=prev.get(sat); k=None
            if continuous and old and va[1].key==old[0][1].key and vb[1].key==old[1][1].key:
                dt=(ra['utc']-previous['a']['utc'])/NS;dtb=(rb['utc']-previous['b']['utc'])/NS
                if abs(va[0].t-old[0][0].t-dt)<=.005 and abs(vb[0].t-old[1][0].t-dtb)<=.005:
                    k=old[2]
                    if all(v[4] is not None for v in (va,vb,old[0],old[1])):
                        da=va[2]-old[0][2]-(va[4]+old[0][4])*dt/2
                        db=vb[2]-old[1][2]-(vb[4]+old[1][4])*dtb/2
                        innov[sat]=(da,db,max(.75,2*math.hypot(va[5],old[0][5])*dt),max(.75,2*math.hypot(vb[5],old[1][5])*dtb))
            values[sat]=(va,vb,k,yb-ya,enu@gb,sig)
        med={}
        for sys in 'GE':
            vals=[v for sat,v in innov.items() if sat[0]==sys]
            if len(vals)>=3:med[sys]=np.median(np.array(vals)[:,:2],axis=0)
        curr={}
        for sat,(va,vb,k,y,grad,sig) in values.items():
            if k is not None and sat in innov and sat[0] in med:
                v=innov[sat];m=med[sat[0]]
                if abs(v[0]-m[0])>v[2] or abs(v[1]-m[1])>v[3]:k=None;stats['doppler_phase_break']+=1
            if k is None:arc+=1;k=arc
            curr[sat]=(va,vb,k);row['obs'].append(ppk.Phase(sat,k,y,grad,sig,assumed=va[0].assumed or vb[0].assumed))
        previous=row;prev=curr
    stats.update(matched_epochs=len(matches),phase_arcs=arc)
    return rows,stats

def run(a,b,nav,apos,bpos,output,systems='GE',min_arc=10):
    if a.seg==b.seg or (a.manifest.get('device_id') and a.manifest.get('device_id')==b.manifest.get('device_id')):
        raise ValueError('Two distinct devices/recording segments required')
    aa=list(raw_epochs(a,nav,apos.copy(),systems));bb=list(raw_epochs(b,nav,bpos.copy(),systems))
    rows,stats=pair_rows(aa,bb,nav);work=ppk.filter_observations(rows,min_arc)
    result,res,gauges=ppk.solve_float(rows,work)
    fields=['a_epoch_id','b_epoch_id','a_utc_ns','b_utc_ns','skew_ms','status','common_code_count','phase_count','inlier_phase_count','code_rms_m','phase_rms_m','code_type_assumed']
    for prefix in ('independent','code','float'):
        fields.extend(f'{prefix}_{k}_m' for k in ('e','n','u','horizontal'))
    def vector(q,prefix,d):
        if d is not None:
            q.update({f'{prefix}_{k}_m':v for k,v in zip(('e','n','u','horizontal'),[*d,np.linalg.norm(d[:2])])})
    with open(output,'x',newline='') as f:
        writer=csv.DictWriter(f,fields);writer.writeheader()
        for i,r in enumerate(rows):
            aa,bb=r['a'],r['b']
            q=dict(a_epoch_id=aa['id'],a_utc_ns=aa['utc'],status=r['status'],common_code_count=r.get('common_count'),phase_count=len(r['obs']),code_rms_m=r.get('code_rms'),code_type_assumed=r.get('assumed'))
            if bb:q.update(b_epoch_id=bb['id'],b_utc_ns=bb['utc'],skew_ms=(bb['utc']-aa['utc'])/1e6)
            vector(q,'independent',r.get('independent'));vector(q,'code',r['code'])
            if i in result:
                d=result[i];rr=res[i];rms=math.sqrt(np.mean([e*e for _,e in rr]))
                inliers=[o for o,e in rr if abs(e)<=max(.40,4*o.sigma)]
                counts=Counter(o.sat[0] for o in inliers);inliers=[o for o in inliers if counts[o.sat[0]]>=2]
                q.update(phase_rms_m=rms,inlier_phase_count=len(inliers))
                if ppk.geometry_good(inliers) and rms<=1 and np.linalg.norm(d)<=100 and np.linalg.norm(r['code']+d)<=MAX_BASELINE:
                    q['status']='float_ok';vector(q,'float',r['code']+d)
                else:q['status']='float_quality_rejected'
            elif r['obs']:q['status']='short_arc_or_geometry'
            stats[q['status']]+=1;writer.writerow(q)
    return dict(stats,fit_epochs=len(work),ambiguity_gauges=gauges,ambiguity_mode='float_only',accuracy='not_validated',direction='B_minus_A',systems=systems)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phone_a');parser.add_argument('phone_b')
    parser.add_argument('--positions-a',required=True);parser.add_argument('--positions-b',required=True)
    parser.add_argument('--nav',nargs='+',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--systems',choices=['G','E','GE'],default='GE');parser.add_argument('--min-arc',type=int,default=10)
    parser.add_argument('--leap',type=int,default=18);args=parser.parse_args()
    if not 5<=args.min_arc<=60 or not 0<=args.leap<=60:raise ValueError('Invalid processing limits')
    if args.phone_a==args.phone_b:raise ValueError('Two distinct recordings required')
    a=Recording(args.phone_a);b=Recording(args.phone_b)
    try:print(json.dumps(run(a,b,multi.Navigation(args.nav,args.leap),motion.position_rows(args.positions_a),motion.position_rows(args.positions_b),args.output,args.systems,args.min_arc),indent=2))
    finally:a.close();b.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,StopIteration,np.linalg.LinAlgError) as e:raise SystemExit('Error: '+str(e))
