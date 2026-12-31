"""Experimental GPS L1 TDCP, Doppler and offline horizontal trajectory smoothing.
All derived quantities are distinct from source observations. No PPK or IMU fusion.
"""
import argparse
import bisect
import csv
import json
import math
from collections import Counter
from dataclasses import dataclass
from itertools import groupby
import numpy as np
import gnss_differential as g
from srl_process import Recording, clock_anchor, number, NS, GPS_EPOCH_NS

@dataclass
class Observation:
    code: g.Code
    pos: np.ndarray
    clock_m: float
    key: tuple
    phase: float | None
    phase_sigma: float | None
    rate: float | None
    rate_sigma: float | None

@dataclass
class Estimate:
    velocity: np.ndarray
    sigma: float  # conservative per-horizontal-axis model sigma
    count: int
    rms: float
    satellites: tuple

def phase_ok(state):
    # Conservative: require resolved half cycle and neither reset nor slip at both ends.
    return bool(state & 1 and state & 8 and not state & 6)

def observations(epoch, raw, rx, nav):
    result={}; duplicates=set()
    for r in raw:
        c,_=g.phone_code(epoch,r,rx)
        if c is None:continue
        sat=g.satellite(c,nav)
        if sat is None:continue
        pos,p,key=sat
        if c.sat in result:duplicates.add(c.sat)
        phase=number(r,'adr_m');pu=number(r,'adr_uncertainty_m')
        try:valid=phase_ok(int(r.get('adr_state','')))
        except ValueError:valid=False
        if not valid or phase is None or pu is None or not 0<pu<=1:
            phase=pu=None
        rate=number(r,'pseudorange_rate_mps');ru=number(r,'pseudorange_rate_uncertainty_mps')
        if rate is None or ru is None or not 0<ru<=2 or abs(rate)>5000:rate=ru=None
        result[c.sat]=Observation(c,pos,p-c.p,key,phase,pu,rate,ru)
    for s in duplicates:result.pop(s,None)
    return result

def velocity_fit(rows, floor, residual_limit):
    """Fit ENU velocity plus common clock rate. Reject geometry and outliers."""
    work=list(rows)
    for attempt in range(3):
        if len(work)<5:return None,'insufficient_satellites'
        h=np.array([r[1] for r in work]);y=np.array([r[2] for r in work]);sig=np.array([r[3] for r in work])
        mat=h/sig[:,None]
        if not np.isfinite(mat).all() or not np.isfinite(y).all():return None,'invalid_observation'
        sol,_,rank,_=np.linalg.lstsq(mat,y/sig,rcond=None)
        if rank<4 or np.linalg.cond(mat)>100:return None,'poor_geometry'
        res=y-h@sol;score=np.maximum(abs(res)/residual_limit,abs(res/sig)/4)
        worst=int(np.argmax(score))
        if score[worst]>1:
            if attempt==2 or len(work)==5:return None,'inconsistent_residuals'
            del work[worst];continue
        if np.linalg.norm(sol[:3])>40:return None,'implausible_velocity'
        cov=np.linalg.inv(mat.T@mat)*max(1,float(np.sum((res/sig)**2))/(len(y)-4))
        sigma=max(floor,math.sqrt(max(cov[0,0],cov[1,1])))
        return Estimate(sol[:3],sigma,len(work),float(np.sqrt(np.mean(res*res))),tuple(r[0] for r in work)),None
    return None,'inconsistent_residuals'

def tdcp(previous,current,seed,enu,seconds,min_el):
    """Interval-average velocity; unknown integer phase cancels only within an arc."""
    rows=[]
    for sat in sorted(previous.keys()&current.keys()):
        a,b=previous[sat],current[sat]
        if a.phase is None or b.phase is None or a.key!=b.key:continue
        # Reject changes in satellite-specific measurement time relative to epoch interval.
        if abs((b.code.t-a.code.t)-seconds)>0.005:continue
        r0,_,el0,_=g.geometry(a.pos,seed)
        r1,grad,el1,_=g.geometry(b.pos,seed)
        if min(el0,el1)<min_el:continue
        # Atmospheric *change* over the short interval is neglected, not absolute delay.
        y=(b.phase-a.phase+b.clock_m-a.clock_m-(r1-r0))/seconds
        s=max(.08,math.hypot(a.phase_sigma,b.phase_sigma))/seconds/max(.3,math.sin(el1))
        rows.append((sat,[*(enu@grad),1.],y,s))
    return velocity_fit(rows,.05,1./seconds)

def modeled_range_rate(obs,nav,seed):
    """Finite difference of satellite-vs-fixed-receiver range and clock.
    Broadcast orbit at transmit time; Earth rotation handled by geometry.
    Neglect sub-mm/s to mm/s light-time derivative and short atmospheric changes.
    """
    eph=nav.select(obs.code.sat,obs.code.tx)
    if eph is None or eph.key!=obs.key:return None
    _,cl=eph.state(obs.code.tx)
    center=obs.code.tx-cl
    try:
        p0,c0=eph.state(center-.25);p1,c1=eph.state(center+.25)
    except ValueError:return None
    return (g.geometry(p1,seed)[0]-g.geometry(p0,seed)[0]-g.C*(c1-c0))/.5

def doppler(current,nav,seed,enu,min_el):
    rows=[]
    for sat,o in sorted(current.items()):
        if o.rate is None:continue
        _,grad,el,_=g.geometry(o.pos,seed)
        if el<min_el:continue
        predicted=modeled_range_rate(o,nav,seed)
        if predicted is None:continue
        rows.append((sat,[*(enu@grad),1.],o.rate-predicted,max(.10,o.rate_sigma)/max(.3,math.sin(el))))
    return velocity_fit(rows,.15,1.5)

def contiguous(a,b):
    if a is None or b is None:return False
    if a['utc'] is None or b['utc'] is None or a['clock']!=b['clock']:return False
    dt=(b['utc']-a['utc'])/NS; dm=(b['mono']-a['mono'])/NS
    return b['id']==a['id']+1 and .5<=dt<=1.5 and abs(dt-dm)<=.020

def position_rows(path):
    with open(path,newline='',encoding='utf-8') as f:
        rows={}
        for r in csv.DictReader(f):
            i=int(r['epoch_id'])
            if i in rows:raise ValueError('Duplicate position epoch')
            rows[i]=r
    return rows

def anchor_position(row,source):
    if row.get(source+'_status')!='ok':return None
    lat,lon,alt=(number(row,source+'_'+k) for k in ('lat_deg','lon_deg','alt_m'))
    u=number(row,source+'_formal_horizontal_sigma_m')
    if None in (lat,lon,alt,u) or not -90<=lat<=90 or not -180<=lon<=180 or not 0<u<=100:return None
    return g.ecef(lat,lon,alt),max(5.,u/math.sqrt(2))

def build_epochs(rec,nav,positions,source,min_el):
    if rec.manifest.get('platform')=='ios':raise ValueError('Android raw GNSS required')
    # Fixed local ENU frame, first accepted code fix. Geometry uses the most recent fix.
    reference=next((x for r in positions.values() if (x:=anchor_position(r,source)) is not None),None)
    if reference is None:raise ValueError('No valid absolute anchor for selected source')
    origin=reference[0];enu=g.enu_matrix(origin);seed=origin
    groups=iter(groupby(rec.rows('gnss_measurements'),key=lambda q:int(q['epoch_id'])))
    current=next(groups,None);previous=None;prev_obs={};result=[]
    for e in rec.rows('gnss_epochs'):
        eid=int(e['epoch_id']);raw=[]
        if current and current[0]<eid:raise ValueError('Unmatched raw epoch')
        if current and current[0]==eid:raw=list(current[1]);current=next(groups,None)
        for q in raw:
            if q['monotonic_ns']!=e['monotonic_ns']:raise ValueError('Measurement timestamp mismatch')
        clock=clock_anchor(e);p=positions.pop(eid,None)
        if p is None or int(p['monotonic_ns'])!=int(e['monotonic_ns']) or int(p['clock_discontinuity'])!=int(e['hardware_clock_discontinuity_count']):
            raise ValueError('Position comparison file does not match recording')
        utc=clock[1] if clock else None
        if (p['utc_epoch_ns'] and int(p['utc_epoch_ns'])!=utc) or (not p['utc_epoch_ns'] and utc is not None):raise ValueError('Position UTC mismatch')
        a=anchor_position(p,source) if clock else None
        if a is not None:
            seed=a[0]
            if np.linalg.norm(seed-origin)>50000:raise ValueError('Local frame exceeded 50km: split recording')
        row=dict(id=eid,utc=utc,mono=int(e['monotonic_ns']),clock=int(e['hardware_clock_discontinuity_count']),
                 anchor=(enu@(a[0]-origin))[:2] if a else None,anchor_sigma=a[1] if a else None,
                 anchor_model=('multi_'+p['mode']+'_'+p['requested_systems']) if p.get('mode') and p.get('requested_systems') else 'legacy_code_unspecified',
                 anchor_systems=p.get(source+'_systems') if a else None,
                 tdcp=None,doppler=None,edge=None,edge_sigma=None,edge_source='none',
                 tdcp_status='clock_or_gap',doppler_status='invalid_clock',dt=None,code_type_assumed=False)
        obs={}
        if clock:
            rx=utc-GPS_EPOCH_NS+int(e['leap_second'])*NS
            obs=observations(e,raw,rx,nav)
            row['code_type_assumed']=any(o.code.assumed for o in obs.values())
            row['doppler'],why=doppler(obs,nav,seed,enu,min_el)
            row['doppler_status']=why or 'ok'
        if contiguous(previous,row):
            seconds=(utc-previous['utc'])/NS;row['dt']=seconds
            row['tdcp'],why=tdcp(prev_obs,obs,seed,enu,seconds,min_el)
            row['tdcp_status']=why or 'ok'
            if row['tdcp'] is not None:
                est=row['tdcp'];row.update(edge=est.velocity[:2]*seconds,edge_sigma=max(.05,est.sigma*seconds),edge_source='tdcp')
            elif previous['doppler'] is not None and row['doppler'] is not None:
                d0,d1=previous['doppler'],row['doppler']
                # Conservative error floor for trapezoidal integration during turns.
                row.update(edge=(d0.velocity[:2]+d1.velocity[:2])*seconds/2,
                           edge_sigma=max(.30,seconds*max(d0.sigma,d1.sigma)),edge_source='doppler_trapezoid')
        result.append(row);previous=row;prev_obs=obs
    if current or positions:raise ValueError('Unmatched measurement or position epochs')
    return result,origin,enu

def tridiagonal(diag,off,rhs):
    """SPD tridiagonal solve plus diagonal of inverse; O(n) per trajectory."""
    d=np.array(diag,dtype=float);b=np.array(rhs,dtype=float);o=np.array(off,dtype=float)
    for i in range(1,len(d)):
        q=o[i-1]/d[i-1];d[i]-=q*o[i-1];b[i]-=q*b[i-1]
    if np.any(d<=0) or not np.isfinite(d).all():raise ValueError('Singular trajectory')
    x=np.empty_like(b);v=np.empty_like(d);x[-1]=b[-1]/d[-1];v[-1]=1/d[-1]
    for i in range(len(d)-2,-1,-1):
        x[i]=(b[i]-o[i]*x[i+1])/d[i];v[i]=1/d[i]+(o[i]/d[i])**2*v[i+1]
    return x,v

def smooth_piece(rows,anchor_interval=10.,max_anchor_age=60.):
    """Position-only factor graph: absolute code fixes + displacement edges.
    Thin correlated code fixes; robustly downweight large anchor residuals.
    No unanchored output, no connectivity across missing motion.
    """
    n=len(rows);anchors=[];last=None
    for i,r in enumerate(rows):
        if r['anchor'] is not None and (last is None or (r['utc']-last)/NS>=anchor_interval):
            anchors.append(i);last=r['utc']
    if not anchors:return [None]*n
    # Ensure a final anchor if long interval since last selected.
    last_available=next((i for i in range(n-1,-1,-1) if rows[i]['anchor'] is not None),None)
    if last_available is not None and last_available>anchors[-1] and (rows[last_available]['utc']-rows[anchors[-1]]['utc'])/NS>=anchor_interval/2:
        anchors.append(last_available)
    weights=np.array([1/rows[i]['anchor_sigma']**2 for i in anchors])
    nominal=weights.copy()
    for it in range(4):
        diag=np.zeros(n);off=np.zeros(n-1);rhs=np.zeros((n,2))
        for i in range(1,n):
            w=1/rows[i]['edge_sigma']**2;delta=rows[i]['edge']
            diag[i-1]+=w;diag[i]+=w;off[i-1]=-w
            rhs[i-1]-=w*delta;rhs[i]+=w*delta
        for i,w in zip(anchors,weights):
            diag[i]+=w;rhs[i]+=w*rows[i]['anchor']
        x,var=tridiagonal(diag,off,rhs)
        residual=np.array([np.linalg.norm(x[i]-rows[i]['anchor'])/rows[i]['anchor_sigma'] for i in anchors])
        weights=nominal*np.minimum(1,2.5/np.maximum(residual,1e-12))
    out=[];times=[rows[j]['utc'] for j in anchors]
    for i,r in enumerate(rows):
        j=bisect.bisect_left(times,r['utc'])
        age=min(abs(r['utc']-times[k])/NS for k in (j-1,j) if 0<=k<len(times))
        if age>max_anchor_age:out.append(None)
        else:out.append((x[i],math.sqrt(2*var[i]),age,len(anchors),i in anchors))
    return out

def smooth(rows,anchor_interval=10.,max_anchor_age=60.):
    out=[None]*len(rows);pieces=[None]*len(rows);piece=0;i=0
    while i<len(rows):
        if rows[i]['utc'] is None:i+=1;continue
        j=i+1
        while j<len(rows) and rows[j]['edge'] is not None and contiguous(rows[j-1],rows[j]):j+=1
        piece+=1;out[i:j]=smooth_piece(rows[i:j],anchor_interval,max_anchor_age);pieces[i:j]=[piece]*(j-i);i=j
    return out,pieces

FIELDS=['epoch_id','monotonic_ns','utc_epoch_ns','clock_discontinuity','code_type_assumed','tdcp_interval_s','tdcp_status','doppler_status',
        'edge_source','edge_mid_utc_ns','edge_e_m','edge_n_m','edge_sigma_m','edge_speed_mps','edge_cog_true_deg',
        'anchor_source','anchor_model','anchor_systems','anchor_available','anchor_used','anchor_sigma_m','piece_id','fused_status','fused_lat_deg',
        'fused_lon_deg','fused_model_horizontal_sigma_m','nearest_anchor_age_s','piece_anchor_count']
for prefix in ('tdcp','doppler'):
    FIELDS += [prefix+'_'+k for k in ('ve_mps','vn_mps','vu_mps','speed_mps','sigma_mps','satellite_count','rms_mps','satellites')]

def run(rec,nav,positions,source,output,min_el=math.radians(10),anchor_interval=10.,max_anchor_age=60.):
    rows,origin,enu=build_epochs(rec,nav,positions.copy(),source,min_el)
    estimates,pieces=smooth(rows,anchor_interval,max_anchor_age);stats=Counter();piece_lengths=Counter(pieces)
    with open(output,'x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        for row,est,piece in zip(rows,estimates,pieces):
            r=dict(epoch_id=row['id'],monotonic_ns=row['mono'],utc_epoch_ns=row['utc'],clock_discontinuity=row['clock'],
                   code_type_assumed=row['code_type_assumed'],tdcp_interval_s=row['dt'],tdcp_status=row['tdcp_status'],doppler_status=row['doppler_status'],
                   edge_source=row['edge_source'],anchor_source=source,anchor_model=row['anchor_model'],anchor_systems=row['anchor_systems'],anchor_available=row['anchor'] is not None,
                   anchor_sigma_m=row['anchor_sigma'],piece_id=piece,fused_status='unavailable')
            stats['epochs']+=1
            for prefix in ('tdcp','doppler'):
                v=row[prefix]
                if v is None:continue
                stats[prefix+'_ok']+=1
                r.update({prefix+'_'+k:value for k,value in zip(('ve_mps','vn_mps','vu_mps','speed_mps','sigma_mps','satellite_count','rms_mps','satellites'),
                    (*v.velocity,float(np.linalg.norm(v.velocity[:2])),v.sigma,v.count,v.rms,' '.join(v.satellites)))})
            if row['edge'] is not None:
                v=row['edge']/row['dt'];speed=float(np.linalg.norm(v))
                r.update(edge_mid_utc_ns=row['utc']-round(row['dt']*NS/2),edge_e_m=row['edge'][0],edge_n_m=row['edge'][1],
                         edge_sigma_m=row['edge_sigma'],edge_speed_mps=speed,
                         edge_cog_true_deg=math.degrees(math.atan2(v[0],v[1]))%360 if speed>=.3 else None)
                stats[row['edge_source']+'_edge']+=1
            if est is not None:
                xy,sigma,age,count,used=est;lat,lon,_=g.geodetic(origin+enu.T@np.array([*xy,0.]))
                r.update(fused_status='anchor_only' if piece_lengths[piece]==1 else 'smoothed',fused_lat_deg=lat,fused_lon_deg=lon,fused_model_horizontal_sigma_m=sigma,
                         nearest_anchor_age_s=age,piece_anchor_count=count,anchor_used=used)
                stats['fused_ok']+=1
                stats[r['fused_status']]+=1
            writer.writerow(r)
    return dict(stats,position_source=source,absolute_accuracy='not_validated',motion_source='GPS_L1_TDCP_or_Doppler',
                no_imu=True,anchor_interval_s=anchor_interval,max_anchor_age_s=max_anchor_age)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('zip');p.add_argument('--nav',nargs='+',required=True)
    p.add_argument('--positions',required=True,help='Matching gnss_differential.py comparison CSV')
    p.add_argument('--position-source',choices=['standalone','differential'],required=True)
    p.add_argument('--output',required=True);p.add_argument('--anchor-interval',type=float,default=10.)
    p.add_argument('--max-anchor-age',type=float,default=60.)
    args=p.parse_args()
    if not 1<=args.anchor_interval<=60 or not 1<=args.max_anchor_age<=120:raise ValueError('Invalid anchor timing')
    rec=Recording(args.zip)
    try:print(json.dumps(run(rec,g.Navigation(args.nav),position_rows(args.positions),args.position_source,args.output,
                             anchor_interval=args.anchor_interval,max_anchor_age=args.max_anchor_age),indent=2))
    finally:rec.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,StopIteration,np.linalg.LinAlgError) as e:raise SystemExit('Error: '+str(e))
