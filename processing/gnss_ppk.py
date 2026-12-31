"""Experimental code-aided GPS/Galileo single-frequency FLOAT PPK.
Estimate reference-relative phase arc ambiguities, never claim an integer fix.
"""
import argparse
import bisect
import csv
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve
import warnings
from scipy.sparse.linalg import MatrixRankWarning
import gnss_differential as g
import gnss_multi as multi
import gnss_motion as motion
from srl_process import Recording, clock_anchor, number, NS, GPS_EPOCH_NS

WAVELENGTH=g.C/multi.F1
MIN_ARC=10

def phase_atmosphere(nav,x,t,el,az):
    # Phase has opposite ionosphere sign from code.
    trop=multi.atmosphere(nav,x,t,el,az,0.)
    return 2*trop-multi.atmosphere(nav,x,t,el,az,multi.F1)

@dataclass(frozen=True)
class BaseValue:
    residual:float
    arc:int
    key:tuple
    boc:bool=False

def lli_ok(sys,lli):
    # RINEX 3.04 bit 2 = Galileo BOC tracking, not a cycle slip.
    return lli in ('','0') or (sys=='E' and lli=='4')

class PhaseReference:
    """RINEX 3 GPS time, matched C1C/L1C E/G observations, no extrapolation."""
    def __init__(self,path,nav,xyz=None,allow_header=False,min_el=math.radians(10)):
        self.epochs={};self.times=[];self.arc_count=0;self.rejections=Counter()
        self.coordinate_source='surveyed_antenna_ecef' if xyz is not None else 'provisional_rinex_header'
        with g.open_text(path) as f:
            h=g.header(f,'O');types={};counts={};sys=None;position=None;delta_hen=None;ts=None;applied=0
            for l in h:
                label=l[60:80].strip()
                if label=='SYS / # / OBS TYPES':
                    if l[:1].strip():sys=l[0];counts[sys]=int(l[3:6]);types[sys]=[]
                    if sys is None:raise ValueError('Bad observation type continuation')
                    types[sys].extend(l[7:60].split())
                elif label=='APPROX POSITION XYZ':position=np.array([float(x) for x in l[:60].split()])
                elif label=='ANTENNA: DELTA H/E/N':delta_hen=np.array([float(x) for x in l[:60].split()])
                elif label=='TIME OF FIRST OBS':ts=l[48:51].strip()
                elif label=='RCV CLOCK OFFS APPL':applied=int(l[:6])
            if any(len(types[k])!=counts[k] for k in types) or ts!='GPS':raise ValueError('Incomplete types or non-GPS reference time')
            self.xyz=np.asarray(xyz) if xyz is not None else position
            if xyz is None and not allow_header:raise ValueError('Explicit reference coordinates or header opt-in required')
            if xyz is None and delta_hen is not None and np.linalg.norm(delta_hen)>.001:
                raise ValueError('Nonzero reference antenna offset: supply verified antenna ECEF')
            if self.xyz is None or self.xyz.shape!=(3,) or not np.isfinite(self.xyz).all() or not 6e6<np.linalg.norm(self.xyz)<7e6:raise ValueError('Invalid reference coordinates')
            if position is not None and np.linalg.norm(position-self.xyz)>100:raise ValueError('Reference coordinate discrepancy')
            layouts={}
            for sys in 'GE':
                a=types.get(sys,[])
                if 'C1C' in a and 'L1C' in a:layouts[sys]=(a.index('C1C'),a.index('L1C'))
            if not layouts:raise ValueError('No matching GPS/Galileo phase and code types')
            prev={};last=None
            for l in f:
                if not l.startswith('>'):continue
                flag=int(l[31]);n=int(l[32:35])
                t=g.gps_seconds(l[1:31].split()[:6]) if l[1:30].strip() else None
                if flag==4:
                    prev={};last=None
                    for _ in range(n):
                        if next(f)[60:80].strip() not in ('PRN / # OF OBS','# OF SATELLITES','COMMENT'):
                            raise ValueError('Unsupported reference header change')
                    continue
                if t is None:raise ValueError('Undated reference epoch')
                if self.times and t<=self.times[-1]:raise ValueError('Nonincreasing reference epoch')
                off=float(l[41:56]) if l[41:56].strip() else 0
                if flag!=0 or (not applied and abs(off)>.0001):
                    prev={};last=None
                    for _ in range(n):next(f)
                    self.rejections['reference_event']+=1;continue
                values={};dupes=set()
                for _ in range(n):
                    line=next(f).rstrip('\r\n');sat=line[:3];sys=sat[:1]
                    if sys not in layouts:continue
                    ci,li=layouts[sys]
                    code=line[3+16*ci:17+16*ci].strip();phase=line[3+16*li:17+16*li].strip()
                    lli=line[17+16*li:18+16*li].strip()
                    if not code or not phase or not lli_ok(sys,lli):
                        self.rejections['missing_or_lli']+=1;continue
                    p,ph=g.fl(code),g.fl(phase)
                    if not 15e6<=p<=35e6 or not math.isfinite(ph) or abs(ph)<1:continue
                    sig=multi.Signal(sat,'C1C',multi.F1,p,1.,t,t-p/g.C,False)
                    o=multi.prepare([sig],nav).get((sat,'C1C'))
                    if o is None:continue
                    rho,_,el,az=g.geometry(o.pos,self.xyz)
                    if el<min_el:continue
                    residual=ph*WAVELENGTH+(o.p-p)-rho-phase_atmosphere(nav,self.xyz,t,el,az)
                    if sat in values:dupes.add(sat)
                    values[sat]=(residual,o.key,lli=='4')
                for sat in dupes:values.pop(sat,None)
                # Ref clock can change in common mode: detect satellite-specific jumps.
                continuous={}
                if last is not None and 0<t-last<=5.1:
                    continuous={sat:res-prev[sat].residual for sat,(res,key,boc) in values.items()
                                if sat in prev and key==prev[sat].key and boc==prev[sat].boc}
                med={sys:np.median([d for sat,d in continuous.items() if sat[0]==sys])
                     for sys in 'GE' if sum(s[0]==sys for s in continuous)>=3}
                curr={}
                for sat,(res,key,boc) in values.items():
                    good=sat in continuous
                    if good and sat[0] in med and abs(continuous[sat]-med[sat[0]])>.35:
                        good=False;self.rejections['reference_phase_jump']+=1
                    if good:arc=prev[sat].arc
                    else:self.arc_count+=1;arc=self.arc_count
                    curr[sat]=BaseValue(res,arc,key,boc)
                self.epochs[t]=curr;self.times.append(t);prev=curr;last=t
        if not self.times:raise ValueError('No reference epochs')
    def at(self,sat,t,key):
        i=bisect.bisect_left(self.times,t)
        if i<len(self.times) and self.times[i]==t:
            v=self.epochs[t].get(sat)
            return (v,0.) if v and v.key==key else (None,None)
        if not 0<i<len(self.times):return None,None
        a,b=self.times[i-1:i+1]
        if b-a>5.1:return None,None
        x=self.epochs[a].get(sat);y=self.epochs[b].get(sat)
        if x is None or y is None or x.key!=key or y.key!=key or x.arc!=y.arc:return None,None
        f=(t-a)/(b-a)
        return BaseValue((1-f)*x.residual+f*y.residual,x.arc,key,x.boc),b-a

@dataclass
class Phase:
    sat:str
    arc:int
    y:float
    grad:np.ndarray
    sigma:float
    base_span:float=0.
    assumed:bool=False

def phase_data(rec,nav,reference,positions,source,systems,min_el,max_baseline):
    rows=[];prev={};previous=None;arcs=0;stats=Counter()
    groups=iter(groupby(rec.rows('gnss_measurements'),key=lambda r:int(r['epoch_id'])))
    current=next(groups,None)
    if rec.manifest.get('platform')=='ios':raise ValueError('Android raw GNSS required')
    for e in rec.rows('gnss_epochs'):
        eid=int(e['epoch_id']);raw=[]
        if current and current[0]<eid:raise ValueError('Unmatched GNSS measurement epoch')
        if current and current[0]==eid:raw=list(current[1]);current=next(groups,None)
        for q in raw:
            if q['monotonic_ns']!=e['monotonic_ns']:raise ValueError('Measurement timestamp mismatch')
        clk=clock_anchor(e);utc=clk[1] if clk else None
        p=positions.pop(eid,None)
        if p is None or int(p['monotonic_ns'])!=int(e['monotonic_ns']) or int(p['clock_discontinuity'])!=int(e['hardware_clock_discontinuity_count']) or (int(p['utc_epoch_ns']) if p['utc_epoch_ns'] else None)!=utc:
            raise ValueError('Code position file does not match recording')
        a=motion.anchor_position(p,source) if clk else None
        row=dict(id=eid,utc=utc,mono=int(e['monotonic_ns']),clock=int(e['hardware_clock_discontinuity_count']),
                 obs=[],status='clock_missing_or_invalid' if not clk else 'no_valid_code_anchor',
                 seed=None,anchor_sigma=None,baseline=None,source=source,
                 anchor_model=('multi_'+p['mode']+'_'+p['requested_systems']) if p.get('mode') and p.get('requested_systems') else 'legacy_code_unspecified')
        rows.append(row)
        if a is None:
            prev={};previous=row;continue
        row['seed'],row['anchor_sigma']=a;baseline=np.linalg.norm(a[0]-reference.xyz)/1000;row['baseline']=baseline
        if baseline>max_baseline:
            row['status']='reference_too_far';prev={};previous=row;continue
        row['status']='insufficient_phase';seed=a[0];enu=g.enu_matrix(seed);row['enu']=enu
        if int(e['leap_second'])!=nav.leap:raise ValueError('Navigation/recording leap second mismatch')
        rx=utc-GPS_EPOCH_NS+nav.leap*NS;values={};dupes=set()
        for r in raw:
            s,why=multi.phone_signal(e,r,rx)
            if s is None or s.sat[0] not in systems or s.sig!='C1C':continue
            if abs(s.t-rx/NS)>.020:
                stats['rover_phase_time_offset']+=1;continue
            adr=number(r,'adr_m');pu=number(r,'adr_uncertainty_m')
            try:valid=motion.phase_ok(int(r['adr_state']))
            except (KeyError,ValueError):valid=False
            if not valid or adr is None or pu is None or not 0<pu<=1:
                stats['rover_phase_flag_or_uncertainty']+=1;continue
            if s.sat in values:dupes.add(s.sat)
            o=multi.prepare([s],nav).get((s.sat,s.sig))
            if o is None:continue
            base,span=reference.at(s.sat,s.t,o.key)
            if base is None:stats['no_reference_phase_bracket']+=1;continue
            rho,grad,el,az=g.geometry(o.pos,seed)
            if el<min_el:continue
            y=adr+(o.p-s.p)-rho-phase_atmosphere(nav,seed,s.t,el,az)-base.residual
            sigma=max(.10,math.hypot(pu,.10 if base.boc else .06)+.005*baseline)/max(.3,math.sin(el))
            rate=number(r,'pseudorange_rate_mps');ru=number(r,'pseudorange_rate_uncertainty_mps')
            if rate is None or ru is None or not 0<ru<=2:rate=ru=None
            values[s.sat]=(s,y,enu@grad,sigma,base.arc,o.key,span,adr,rate,ru)
        for sat in dupes:values.pop(sat,None)
        # Compare phase increment to trapezoidal Doppler after removal of common
        # per-system clock difference. This screens gross unflagged discontinuities.
        continuity={};innov={}
        if motion.contiguous(previous,row):
            dt=(row['utc']-previous['utc'])/NS
            for sat,v in values.items():
                if sat not in prev:continue
                old,arc=prev[sat]
                if v[4:6]!=old[4:6] or abs((v[0].t-old[0].t)-dt)>.005:continue
                continuity[sat]=arc
                if v[8] is not None and old[8] is not None:
                    innov[sat]=(v[7]-old[7]-(v[8]+old[8])*dt/2,max(.75,4*math.hypot(v[9],old[9])*dt/2))
        med={sys:np.median([v[0] for sat,v in innov.items() if sat[0]==sys])
             for sys in systems if sum(s[0]==sys for s in innov)>=3}
        curr={}
        for sat,v in values.items():
            arc=continuity.get(sat)
            if arc is not None and sat in innov and sat[0] in med and abs(innov[sat][0]-med[sat[0]])>innov[sat][1]:
                arc=None;stats['rover_doppler_phase_jump']+=1
            if arc is None:arcs+=1;arc=arcs
            curr[sat]=(v,arc)
            row['obs'].append(Phase(sat,arc,v[1],v[2],v[3],v[6],v[0].assumed))
        stats['paired_phase_observations']+=len(row['obs'])
        prev=curr;previous=row
    if current or positions:raise ValueError('Unmatched measurement or code epochs')
    stats['rover_reference_arcs']=arcs
    return rows,stats

def geometry_good(obs):
    groups=sorted(set(o.sat[0] for o in obs))
    H=np.array([[*o.grad,*[float(o.sat[0]==k) for k in groups]] for o in obs])
    n=3+len(groups)
    return len(obs)>=n+1 and np.linalg.matrix_rank(H)==n and np.linalg.cond(H)<100

def filter_observations(rows,min_arc=MIN_ARC):
    """Prune short arcs and weak/isolated system groups until stable."""
    work={i:list(r['obs']) for i,r in enumerate(rows) if r['obs']}
    while work:
        counts=Counter(o.arc for obs in work.values() for o in obs);new={}
        for i,obs in work.items():
            a=[o for o in obs if counts[o.arc]>=min_arc]
            groups=Counter(o.sat[0] for o in a);a=[o for o in a if groups[o.sat[0]]>=2]
            if a and geometry_good(a):new[i]=a
        if sum(map(len,new.values()))==sum(map(len,work.values())):return new
        work=new
    return {}

def gauge_arcs(work):
    """A phase clock per epoch/system shares gauge with connected arc biases."""
    parent={}
    def root(a):
        parent.setdefault(a,a)
        while parent[a]!=a:
            parent[a]=parent[parent[a]];a=parent[a]
        return a
    for obs in work.values():
        groups=defaultdict(list)
        for o in obs:groups[o.sat[0]].append(o.arc)
        for a in groups.values():
            r=root(a[0])
            for b in a[1:]:parent[root(b)]=r
    groups=defaultdict(list)
    for a in parent:groups[root(a)].append(a)
    return {min(a) for a in groups.values()}

def solve_float(rows,work):
    """Sparse robust code-prior/phase batch, explicit ambiguity gauges.
    The code priors remove position/ambiguity degeneracy; no integer rounding.
    """
    if not work:return {},{},0
    gauges=gauge_arcs(work);arc0={};cols={};pos={};clocks={};n=0
    for i,obs in work.items():
        pos[i]=n;n+=3
        for sys in sorted(set(o.sat[0] for o in obs)):clocks[i,sys]=n;n+=1
        for o in obs:
            arc0.setdefault(o.arc,o.y)
            if o.arc not in gauges and o.arc not in cols:cols[o.arc]=n;n+=1
    ri=[];ci=[];val=[];rhs=[];sigma=[];prows=[]
    def add(entries,y,s):
        k=len(rhs);rhs.append(y);sigma.append(s)
        for j,v in entries:ri.append(k);ci.append(j);val.append(v)
        return k
    for i,obs in work.items():
        start=pos[i]
        for o in obs:
            entries=[(start+j,o.grad[j]) for j in range(3)]+[(clocks[i,o.sat[0]],1.)]
            if o.arc in cols:entries.append((cols[o.arc],1.))
            k=add(entries,o.y-arc0[o.arc],o.sigma);prows.append((i,o,k))
        # Raw code estimates are noisy and correlated; vertical deliberately weaker.
        s=rows[i]['anchor_sigma']
        for j in range(3):add([(start+j,1.)],0.,s*(2 if j==2 else 1))
    A=sparse.csr_matrix((val,(ri,ci)),shape=(len(rhs),n));y=np.array(rhs);sig=np.array(sigma)
    weights=1/sig**2;phase_ix=np.array([k for _,_,k in prows],dtype=int)
    sol=None
    for iteration in range(5):
        W=A.multiply(np.sqrt(weights)[:,None]).tocsr()
        normal=(W.T@W).tocsc();b=W.T@(y*np.sqrt(weights))
        with warnings.catch_warnings():
            warnings.simplefilter('error',MatrixRankWarning)
            try:sol=spsolve(normal,b)
            except (MatrixRankWarning,RuntimeError,ValueError) as e:raise ValueError('Singular float PPK system') from e
        if not np.isfinite(sol).all():raise ValueError('Nonfinite float solution')
        residual=y-A@sol
        # Robust phase residual weights only; priors retain uncalibrated model floors.
        if iteration<4:weights[phase_ix]=(1/sig[phase_ix]**2)*np.minimum(1,2.5/np.maximum(abs(residual[phase_ix]/sig[phase_ix]),1e-12))
    result={i:sol[k:k+3] for i,k in pos.items()};res=defaultdict(list)
    for i,o,k in prows:res[i].append((o,float(residual[k])))
    return result,res,len(gauges)

FIELDS=['epoch_id','monotonic_ns','utc_epoch_ns','clock_discontinuity','status','ambiguity_mode','anchor_source','anchor_model',
        'base_baseline_km','base_bracket_max_s','candidate_phase_count','used_phase_count','inlier_phase_count','systems','phase_arcs','phase_rms_m',
        'code_lat_deg','code_lon_deg','code_alt_m','code_model_sigma_m','float_lat_deg','float_lon_deg','float_alt_m','correction_e_m','correction_n_m','correction_u_m','code_type_assumed']

def run(rec,nav,reference,positions,source,output,systems='GE',min_arc=MIN_ARC,max_baseline=30.,min_el=math.radians(10)):
    if not positions or any(source+'_status' not in row for row in positions.values()):
        raise ValueError('Matching raw code position CSV required (not motion/PPK output)')
    rows,stats=phase_data(rec,nav,reference,positions.copy(),source,systems,min_el,max_baseline)
    work=filter_observations(rows,min_arc);result,res,gauges=solve_float(rows,work)
    stats['epochs']=len(rows);stats['fit_epochs']=len(work);stats['fit_phase_observations']=sum(map(len,work.values()))
    stats['fit_arcs']=len({o.arc for obs in work.values() for o in obs});stats['ambiguity_gauges']=gauges
    with open(output,'x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        for i,r in enumerate(rows):
            row=dict(epoch_id=r['id'],monotonic_ns=r['mono'],utc_epoch_ns=r['utc'],clock_discontinuity=r['clock'],status=r['status'],
                     ambiguity_mode='float_only',anchor_source=r['source'],anchor_model=r['anchor_model'],base_baseline_km=r['baseline'],
                     candidate_phase_count=len(r['obs']),code_model_sigma_m=r['anchor_sigma'],code_type_assumed=any(o.assumed for o in r['obs']))
            if r['seed'] is not None:
                lat,lon,h=g.geodetic(r['seed']);row.update(code_lat_deg=lat,code_lon_deg=lon,code_alt_m=h)
            if i in result:
                d=result[i];rr=res[i];obs=[o for o,_ in rr]
                inliers=[o for o,e in rr if abs(e)<=max(.40,4*o.sigma)]
                counts=Counter(o.sat[0] for o in inliers);inliers=[o for o in inliers if counts[o.sat[0]]>=2]
                rms=math.sqrt(np.mean([e*e for _,e in rr]))
                row.update(used_phase_count=len(obs),inlier_phase_count=len(inliers),phase_rms_m=rms,
                           systems=''.join(sorted(set(o.sat[0] for o in obs))),phase_arcs=' '.join(f'{o.sat}:{o.arc}' for o in obs),
                           base_bracket_max_s=max(o.base_span for o in obs))
                if not geometry_good(inliers) or rms>1.0 or np.linalg.norm(d)>100:
                    row['status']='float_quality_rejected'
                else:
                    x=r['seed']+r['enu'].T@d;lat,lon,h=g.geodetic(x)
                    if not -1000<h<10000:row['status']='implausible_float_height'
                    else:
                        row.update(status='float_ok',float_lat_deg=lat,float_lon_deg=lon,float_alt_m=h,
                                   correction_e_m=d[0],correction_n_m=d[1],correction_u_m=d[2])
            elif r['obs']:row['status']='short_arc_or_geometry'
            stats[row['status']]+=1;writer.writerow(row)
    return dict(stats,systems=systems,min_arc_epochs=min_arc,max_baseline_km=max_baseline,
                base_position=reference.coordinate_source,base_arcs=reference.arc_count,base_rejections=dict(reference.rejections),
                ambiguity_mode='float_only_no_integer_resolution',absolute_accuracy='not_validated')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('zip');p.add_argument('--nav',nargs='+',required=True)
    p.add_argument('--base',required=True);b=p.add_mutually_exclusive_group(required=True);b.add_argument('--base-ecef',nargs=3,type=float);b.add_argument('--use-header-position',action='store_true')
    p.add_argument('--positions',required=True,help='Matching raw code positions from gnss_multi or gnss_differential, NOT TDCP/IMU-smoothed')
    p.add_argument('--position-source',choices=['standalone','differential'],required=True)
    p.add_argument('--output',required=True);p.add_argument('--systems',choices=['G','E','GE'],default='GE')
    p.add_argument('--min-arc',type=int,default=10);p.add_argument('--max-baseline-km',type=float,default=30.);p.add_argument('--leap',type=int,default=18)
    a=p.parse_args()
    if not 5<=a.min_arc<=60 or not 0<a.max_baseline_km<=50 or not 0<=a.leap<=60:raise ValueError('Invalid thresholds')
    r=Recording(a.zip)
    try:
        nav=multi.Navigation(a.nav,a.leap)
        base=PhaseReference(a.base,nav,a.base_ecef,a.use_header_position)
        print(json.dumps(run(r,nav,base,motion.position_rows(a.positions),a.position_source,a.output,a.systems,a.min_arc,a.max_baseline_km),indent=2))
    finally:r.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,StopIteration,np.linalg.LinAlgError) as e:raise SystemExit('Error: '+str(e))
