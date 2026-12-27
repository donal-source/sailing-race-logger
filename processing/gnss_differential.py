"""Experimental GPS L1 code positioning, with optional surveyed-base differential corrections.
No carrier phase, IMU fusion, extrapolation or silent fallback. RINEX 3 only.
"""
import argparse
import bisect
import csv
import datetime as dt
import gzip
import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
import numpy as np
from srl_process import Recording, clock_anchor, NS, GPS_EPOCH_NS

C = 299792458.0
WEEK = 604800
WEEK_NS = WEEK * NS
MU = 3.986005e14
OMEGA_E = 7.2921151467e-5
F_REL = -4.442807633e-10
A = 6378137.0
E2 = 6.6943799901413165e-3
GPS_START = dt.datetime(1980,1,6)
MIN_SATS = 5

def gps_seconds(parts):
    y,m,d,h,mi = map(int,parts[:5])
    return (dt.datetime(y,m,d,h,mi)-GPS_START).total_seconds()+float(parts[5])

def ecef(lat,lon,h):
    p,l = np.radians([lat,lon])
    n=A/math.sqrt(1-E2*math.sin(p)**2)
    return np.array([(n+h)*math.cos(p)*math.cos(l),(n+h)*math.cos(p)*math.sin(l),(n*(1-E2)+h)*math.sin(p)])

def geodetic(x):
    X,Y,Z=x; r=math.hypot(X,Y); lon=math.atan2(Y,X)
    p=math.atan2(Z,r*(1-E2))
    for _ in range(10):
        n=A/math.sqrt(1-E2*math.sin(p)**2)
        p=math.atan2(Z+E2*n*math.sin(p),r)
    n=A/math.sqrt(1-E2*math.sin(p)**2)
    h=r*math.cos(p)+Z*math.sin(p)-n*(1-E2*math.sin(p)**2)
    return math.degrees(p),math.degrees(lon),h

def enu_matrix(x):
    p,l=np.radians(geodetic(x)[:2])
    return np.array([[-math.sin(l),math.cos(l),0],[-math.sin(p)*math.cos(l),-math.sin(p)*math.sin(l),math.cos(p)],[math.cos(p)*math.cos(l),math.cos(p)*math.sin(l),math.sin(p)]])

def wrap_week(t):
    return (t+WEEK/2)%WEEK-WEEK/2

def open_text(path):
    path=Path(path)
    if path.suffix=='.gz':return gzip.open(path,'rt',encoding='ascii',errors='strict')
    return path.open(encoding='ascii',errors='strict')

def header(f,kind):
    first=f.readline()
    try: version=float(first[:9])
    except ValueError:raise ValueError("Not plain RINEX (decompress Hatanaka .crx or ZIP first)")
    if not 3<=version<4 or first[20:21]!=kind:raise ValueError("Expected RINEX 3 "+kind+" file; no RINEX 2/4 or CRINEX support")
    lines=[]
    for line in f:
        lines.append(line.rstrip('\r\n'))
        if line[60:80].strip()=='END OF HEADER':return lines
    raise ValueError("Missing END OF HEADER")

def fl(x):return float(x.replace('D','E').replace('d','e'))

@dataclass(frozen=True)
class Eph:
    sat:str
    toc:float
    af0:float;af1:float;af2:float
    iode:float;crs:float;dn:float;m0:float
    cuc:float;e:float;cus:float;sqrt_a:float
    toe:float;cic:float;omega0:float;cis:float
    i0:float;crc:float;w:float;omega_dot:float
    idot:float;week:int;health:float;tgd:float
    @property
    def absolute_toe(self):return self.week*WEEK+self.toe
    @property
    def key(self):return (self.sat,self.toc,self.absolute_toe,self.iode)

    def state(self,t):
        """IS-GPS-200 broadcast Kepler orbit, satellite clock for GPS L1 code."""
        tk=t-self.absolute_toe
        if abs(tk)>7200 or abs(t-self.toc)>14400:raise ValueError("stale ephemeris")
        a=self.sqrt_a**2
        M=self.m0+(math.sqrt(MU/a**3)+self.dn)*tk
        E=M
        for _ in range(15):
            step=(E-self.e*math.sin(E)-M)/(1-self.e*math.cos(E))
            E-=step
            if abs(step)<1e-13:break
        nu=math.atan2(math.sqrt(1-self.e*self.e)*math.sin(E),math.cos(E)-self.e)
        phi=nu+self.w
        s,q=math.sin(2*phi),math.cos(2*phi)
        u=phi+self.cus*s+self.cuc*q
        r=a*(1-self.e*math.cos(E))+self.crs*s+self.crc*q
        i=self.i0+self.idot*tk+self.cis*s+self.cic*q
        lam=self.omega0+(self.omega_dot-OMEGA_E)*tk-OMEGA_E*self.toe
        x,y=r*math.cos(u),r*math.sin(u)
        pos=np.array([x*math.cos(lam)-y*math.cos(i)*math.sin(lam),x*math.sin(lam)+y*math.cos(i)*math.cos(lam),y*math.sin(i)])
        dc=t-self.toc
        clock=self.af0+self.af1*dc+self.af2*dc*dc+F_REL*self.e*self.sqrt_a*math.sin(E)-self.tgd
        return pos,clock

class Navigation:
    def __init__(self,paths):
        self.by_sat=defaultdict(list)
        self.alpha=self.beta=None
        for path in paths:
            with open_text(path) as f:
                h=header(f,'N')
                for line in h:
                    if line[60:80].strip()=='IONOSPHERIC CORR':
                        if line[:4] in ('GPSA','GPSB'):
                            nums=[fl(line[5+i*12:17+i*12]) for i in range(4)]
                            setattr(self,'alpha' if line[:4]=='GPSA' else 'beta',nums)
                # Record boundaries work for mixed GPS/GLONASS/Galileo with different lengths.
                block=[]
                for line in f:
                    if line[0:1].isalpha() and line[1:3].isdigit() and line[3:4]==' ':
                        if block:self.add(block)
                        block=[line.rstrip('\r\n')]
                    elif block:block.append(line.rstrip('\r\n'))
                if block:self.add(block)
        if not self.by_sat:raise ValueError("No healthy GPS broadcast ephemerides")
    def add(self,b):
        if not b[0].startswith('G'):return
        if len(b)!=8:raise ValueError("Incomplete GPS navigation record")
        sat=b[0][:3]
        toc=gps_seconds(b[0][4:23].split())
        cc=[fl(b[0][23+i*19:42+i*19]) for i in range(3)]
        rows=[[fl(line[4+i*19:23+i*19]) if line[4+i*19:23+i*19].strip() else None for i in range(4)] for line in b[1:]]
        iode,crs,dn,m0=rows[0];cuc,e,cus,sqrt_a=rows[1];toe,cic,omega0,cis=rows[2];i0,crc,w,od=rows[3];idot,_,week,_=rows[4];_,health,tgd,_=rows[5]
        if None in [iode,crs,dn,m0,cuc,e,cus,sqrt_a,toe,cic,omega0,cis,i0,crc,w,od,idot,week,health,tgd]:return
        if health!=0 or not 0<=e<0.1 or not 5000<sqrt_a<5300 or not 0<=toe<WEEK:return
        # Resolve 1024-week rollover against the record's GPST epoch.
        week=int(week);week+=1024*round((toc/WEEK-week)/1024)
        if abs(week*WEEK+toe-toc)>14400:return
        self.by_sat[sat].append(Eph(sat,toc,*cc,iode,crs,dn,m0,cuc,e,cus,sqrt_a,toe,cic,omega0,cis,i0,crc,w,od,idot,week,health,tgd))
    def select(self,sat,t):
        choices=[e for e in self.by_sat.get(sat,[]) if abs(t-e.absolute_toe)<=7199 and abs(t-e.toc)<=14399]
        return min(choices,key=lambda e:(abs(t-e.absolute_toe),abs(t-e.toc))) if choices else None

@dataclass(frozen=True)
class Code:
    sat:str
    p:float
    sigma:float
    cn0:float
    t:float # receiver GPST seconds
    tx:float # satellite-clock transmit GPST seconds
    assumed:bool=False

def phone_code(epoch,r,rx_ns):
    """Integer subtraction before conversion to float (full GPS epoch ~1e18 ns)."""
    if r['constellation']!='1':return None,'not_gps'
    try:
        if abs(float(r['carrier_frequency_hz'])-1575420000)>1e5:return None,'not_l1'
        state=int(r['state'])
        if not state&1 or not state&(8|16384) or state&16:return None,'unresolved_code_time'
        code=r.get('code_type','').strip()
        if code and code!='C':return None,'not_c1c'
        cn0=float(r['cn0_dbhz']);unc=float(r['received_sv_time_uncertainty_ns'])
        if not math.isfinite(cn0) or cn0<20 or not 0<=unc<=100:return None,'weak_or_uncertain'
        if r.get('multipath')=='1':return None,'multipath_flag'
        sv=int(r['received_sv_time_ns']);offset=float(r['time_offset_ns']);bias=float(epoch['bias_nanos'])
        if not 0<=sv<WEEK_NS or not math.isfinite(offset) or abs(offset)>NS:return None,'invalid_transmit_time'
        # rx_ns already contains rounded bias. Retain the fractional correction.
        fraction=round(bias)-bias+offset
        tau=((rx_ns%WEEK_NS-sv)%WEEK_NS+fraction)/NS
        p=tau*C
        if not 15e6<=p<=35e6:return None,'implausible_range'
        t=rx_ns/NS+fraction/NS
        tx=(rx_ns-rx_ns%WEEK_NS+sv)/NS
        if tx>t:tx-=WEEK
        sat=f"G{int(r['svid']):02d}"
        return Code(sat,p,max(2.0,unc*C/NS)*max(1.0,10**((35-cn0)/20)),cn0,t,tx,not bool(code)),None
    except (ValueError,TypeError,KeyError,OverflowError):return None,'invalid_field'

def phone_epochs(rec):
    if rec.manifest.get('platform')=='ios':raise ValueError("iOS does not expose raw GNSS")
    groups=iter(groupby(rec.rows('gnss_measurements'),key=lambda r:int(r['epoch_id'])))
    current=next(groups,None)
    for e in rec.rows('gnss_epochs'):
        eid=int(e['epoch_id']);reasons=Counter();codes={}
        while current and current[0]<eid:raise ValueError("Measurement epoch without corresponding clock")
        rr=[]
        if current and current[0]==eid:
            rr=list(current[1]);current=next(groups,None)
        anchor=clock_anchor(e)
        if anchor is None:
            reasons['clock_missing_or_invalid']+=len(rr)
            yield e,None,[],reasons
            continue
        rx=int(e['time_nanos'])-int(e['full_bias_nanos'])-round(float(e['bias_nanos']))
        duplicates=set()
        for r in rr:
            if r['monotonic_ns']!=e['monotonic_ns']:raise ValueError("Epoch timestamp mismatch")
            c,why=phone_code(e,r,rx)
            if c is None:reasons[why]+=1;continue
            if c.sat in codes:
                duplicates.add(c.sat);reasons['duplicate_satellite']+=1
            else:codes[c.sat]=c
        for sat in duplicates:codes.pop(sat,None)
        yield e,rx,list(codes.values()),reasons
    if current:raise ValueError("Trailing measurements without clock")

class Reference:
    def __init__(self,paths,xyz=None,allow_header=False):
        self.epochs={};self.xyz=None;self.breaks=[];self.coordinate_source="surveyed_antenna_ecef" if xyz is not None else "provisional_rinex_header"
        for path in paths:
            with open_text(path) as f:
                h=header(f,'O')
                types=[];expected=None;position=None;time_sys=None;clock_applied=0
                for l in h:
                    label=l[60:80].strip()
                    if label=='SYS / # / OBS TYPES' and l[:1]=='G':
                        if l[3:6].strip():expected=int(l[3:6])
                        types.extend(l[7:60].split())
                    elif label=='SYS / # / OBS TYPES' and l[:6].strip()=='' and expected is not None and len(types)<expected:types.extend(l[7:60].split())
                    elif label=='APPROX POSITION XYZ':position=np.array([float(x) for x in l[:60].split()])
                    elif label=='TIME OF FIRST OBS':time_sys=l[48:51].strip()
                    elif label=='RCV CLOCK OFFS APPL':clock_applied=int(l[:6])
                if time_sys not in ('GPS',):raise ValueError("Base RINEX must explicitly declare GPS observation time")
                if expected!=len(types) or 'C1C' not in types:raise ValueError("Base has no complete GPS C1C observation declaration")
                if xyz is None:
                    if not allow_header or position is None:raise ValueError("Supply verified --base-ecef X Y Z (metres), or explicitly --use-header-position")
                    candidate=position
                else:candidate=np.array(xyz)
                if candidate.shape!=(3,) or not np.isfinite(candidate).all() or not 6e6<np.linalg.norm(candidate)<7e6:raise ValueError("Invalid reference ECEF")
                if position is not None and np.linalg.norm(candidate-position)>100:raise ValueError("Base coordinates disagree with header by >100m")
                if self.xyz is not None and np.linalg.norm(self.xyz-candidate)>0.01:raise ValueError("Different base locations")
                self.xyz=candidate
                index=types.index('C1C')
                for line in f:
                    if not line.startswith('>'):continue
                    # RINEX special records may omit epoch time and concatenate flag/count.
                    if line[1:30].strip()=='':
                        flag=int(line[31]);n=int(line[32:35])
                        if flag!=4:raise ValueError("Unsupported undated RINEX event")
                        for _ in range(n):
                            if next(f)[60:80].strip() not in ('PRN / # OF OBS','# OF SATELLITES','COMMENT'):
                                raise ValueError("Unsupported RINEX header change")
                        continue
                    parts=line[1:31].split()
                    t=gps_seconds(parts[:6]);flag=int(line[31]);n=int(line[32:35])
                    off=float(line[41:56]) if line[41:56].strip() else 0
                    if flag==4:
                        self.breaks.append(t)
                        for _ in range(n):
                            if next(f)[60:80].strip() not in ('PRN / # OF OBS','# OF SATELLITES','COMMENT'):
                                raise ValueError("Unsupported RINEX header change")
                        continue
                    if flag!=0 or (not clock_applied and abs(off)>.005):
                        self.breaks.append(t)
                        for _ in range(n):next(f)
                        continue
                    codes={}
                    for _ in range(n):
                        line=next(f).rstrip('\r\n')
                        if not line.startswith('G'):continue
                        value=line[3+16*index:3+16*index+14].strip()
                        if not value:continue
                        p=fl(value)
                        if 15e6<=p<=35e6:
                            sat=line[:3];codes[sat]=Code(sat,p,1.0,45,t,t-p/C)
                    if codes:
                        if t in self.epochs and self.epochs[t]!=codes:raise ValueError("Conflicting base epochs")
                        self.epochs[t]=codes
        self.times=sorted(self.epochs);self.breaks.sort()
        if not self.times:raise ValueError("No usable base observations")
    def nearest(self,t,max_age):
        i=bisect.bisect_left(self.times,t)
        c=[self.times[k] for k in (i-1,i) if 0<=k<len(self.times)]
        if not c:return None
        a=min(c,key=lambda x:abs(x-t))
        return (a,self.epochs[a]) if abs(a-t)<=max_age else None

def interpolate_corrections(base,nav,t,min_el,max_span):
    i=bisect.bisect_left(base.times,t)
    if i<len(base.times) and base.times[i]==t:
        return base_corrections(prepare(base.epochs[t].values(),nav),nav,base.xyz,min_el),0.
    if not 0<i<len(base.times):return {},None
    a,b=base.times[i-1:i+1]
    if b-a>max_span+1e-6 or bisect.bisect_right(base.breaks,a)!=bisect.bisect_right(base.breaks,b):return {},None
    ca=base_corrections(prepare(base.epochs[a].values(),nav),nav,base.xyz,min_el)
    cb=base_corrections(prepare(base.epochs[b].values(),nav),nav,base.xyz,min_el)
    f=(t-a)/(b-a)
    return {sat:((1-f)*value+f*cb[sat][0],key) for sat,(value,key) in ca.items()
            if sat in cb and cb[sat][1]==key},b-a

def satellite(code,nav):
    eph=nav.select(code.sat,code.tx)
    if eph is None:return None
    _,cl=eph.state(code.tx)
    pos,cl=eph.state(code.tx-cl)
    return pos,code.p+C*cl,eph.key

def geometry(pos,x):
    # Earth rotates during signal flight. Rotate transmit ECEF into receive ECEF.
    tau=np.linalg.norm(pos-x)/C
    a=OMEGA_E*tau
    rot=np.array([math.cos(a)*pos[0]+math.sin(a)*pos[1],-math.sin(a)*pos[0]+math.cos(a)*pos[1],pos[2]])
    d=rot-x;rho=np.linalg.norm(d)
    e,n,u=enu_matrix(x)@(d/rho)
    el=math.asin(float(np.clip(u,-1,1)))
    az=math.atan2(e,n)%(2*math.pi)
    return rho,-d/rho,el,az

def atmosphere(nav,x,t,el,az):
    """Klobuchar broadcast ionosphere (if supplied), simple Saastamoinen dry+wet model."""
    lat,lon,h=geodetic(x)
    h=max(-100,min(h,5000));p=1013.25*(1-2.2557e-5*h)**5.2568
    temp=288.15-.0065*h;vap=0.5*6.108*math.exp(17.15*(temp-273.15)/(234.7+temp-273.15))
    trop=.002277*(p+(1255/temp+.05)*vap)/max(.1,math.sin(el))
    iono=0.
    if nav.alpha is not None and nav.beta is not None:
        E=el/math.pi;phi=lat/180;lam=lon/180
        psi=.0137/(E+.11)-.022
        pi=float(np.clip(phi+psi*math.cos(az),-.416,.416))
        li=lam+psi*math.sin(az)/math.cos(pi*math.pi)
        pm=pi+.064*math.cos((li-1.617)*math.pi)
        tt=(43200*li+t)%86400
        amp=max(0,sum(a*pm**j for j,a in enumerate(nav.alpha)))
        per=max(72000,sum(b*pm**j for j,b in enumerate(nav.beta)))
        v=2*math.pi*(tt-50400)/per
        iono=C*(1+16*(.53-E)**3)*(5e-9+(amp*(1-v*v/2+v**4/24) if abs(v)<1.57 else 0))
    return trop+iono

def prepare(codes,nav):
    out=[]
    for c in codes:
        sat=satellite(c,nav)
        if sat is not None:out.append((c,*sat))
    return out

def base_corrections(prepared,nav,base_xyz,min_el):
    """Per-satellite code residual at surveyed base, remove common base receiver clock."""
    residual={}
    for c,pos,p,key in prepared:
        rho,_,el,az=geometry(pos,base_xyz)
        if el<min_el:continue
        residual[c.sat]=(p-rho-atmosphere(nav,base_xyz,c.t,el,az),key)
    if len(residual)<MIN_SATS:return {}
    bias=statistics.median(v[0] for v in residual.values())
    return {s:(v-bias,key) for s,(v,key) in residual.items()}

def solve(prepared,nav,seed,min_el,corrections=None,excluded=()):
    """Independent epoch weighted least squares; no time smoothing."""
    use=[(c,pos,p-(corrections[c.sat][0] if corrections is not None else 0),key) for c,pos,p,key in prepared
         if c.sat not in excluded and (corrections is None or c.sat in corrections and corrections[c.sat][1]==key)]
    x=np.array(seed,dtype=float);clock=0.;last=None
    for _ in range(12):
        H=[];v=[];sig=[];sats=[]
        for c,pos,p,key in use:
            rho,gradient,el,az=geometry(pos,x)
            if el<min_el:continue
            H.append([*gradient,1])
            v.append(p-rho-clock-atmosphere(nav,x,c.t,el,az))
            sig.append(math.hypot(c.sigma,1.5 if corrections is not None else 3.)/max(.2,math.sin(el)))
            sats.append(c.sat)
        if len(H)<MIN_SATS:return None,'insufficient_satellites'
        H=np.asarray(H);v=np.asarray(v);sig=np.asarray(sig);w=1/sig
        mat=H*w[:,None]
        step,_,rank,_=np.linalg.lstsq(mat,v*w,rcond=None)
        if rank<4 or not np.isfinite(step).all() or np.linalg.cond(mat)>1e4:return None,'poor_geometry'
        x+=step[:3];clock+=step[3]
        last=(H,v,sig,sats)
        if np.linalg.norm(step)<.001:break
    else:return None,'nonconvergent'
    H,v,sig,sats=last
    # Residuals after final sub-mm update.
    v=v-H@step
    if not 6.2e6<np.linalg.norm(x)<6.5e6:return None,'implausible_position'
    lat,lon,h=geodetic(x)
    if not -1000<h<10000:return None,'implausible_height'
    covariance=np.linalg.inv((H/sig[:,None]).T@(H/sig[:,None]))
    scale=max(1,float(np.sum((v/sig)**2))/(len(v)-4))
    enu=enu_matrix(x)
    hdop=math.sqrt(np.trace((enu@np.linalg.inv(H.T@H)[:3,:3]@enu.T)[:2,:2]))
    if hdop>10:return None,'poor_hdop'
    # Catch gross inconsistent observations. Do not mask with cosmetic smoothing.
    worst=int(np.argmax(np.abs(v/sig)))
    if abs(v[worst]/sig[worst])>4 and len(v)>MIN_SATS and len(excluded)<2:
        return solve(prepared,nav,seed,min_el,corrections,(*excluded,sats[worst]))
    rms=float(np.sqrt(np.mean(v*v)))
    if abs(v[worst]/sig[worst])>4 or rms>30:return None,'inconsistent_residuals'
    horizontal_sigma=math.sqrt(np.trace((enu@covariance[:3,:3]@enu.T)[:2,:2])*scale)
    return dict(x=x,lat_deg=lat,lon_deg=lon,alt_m=h,n=len(v),rms_m=rms,hdop=hdop,formal_horizontal_sigma_m=horizontal_sigma,excluded=len(excluded),sats=sats),None

def audit(rec):
    n=0;good=0;counts=[];reasons=Counter();assumed=0
    for e,rx,codes,why in phone_epochs(rec):
        n+=1;good+=rx is not None;counts.append(len(codes));reasons.update(why);assumed+=sum(x.assumed for x in codes)
    return dict(epochs=n,clock_valid=good,epochs_at_least_5_codes=sum(x>=MIN_SATS for x in counts),median_codes=statistics.median(counts) if counts else 0,code_candidates=sum(counts),legacy_code_assumed=assumed,rejected=dict(reasons))

FIELDS=['epoch_id','gps_week','gps_tow_s','utc_epoch_ns','monotonic_ns','clock_discontinuity','gps_l1_candidates','code_type_assumed','base_age_s','base_bracket_span_s','base_baseline_km','standalone_status','differential_status','same_satellite_standalone_status','native_age_s','native_lat_deg','native_lon_deg','native_reported_hacc_m']
METRICS=['lat_deg','lon_deg','alt_m','n','rms_m','hdop','formal_horizontal_sigma_m','excluded','sats']
FIELDS += [p+'_'+f for p in ['standalone','differential','same_satellite_standalone'] for f in METRICS]+['standalone_minus_native_m','differential_minus_native_m']

def run(rec,nav,base,output,min_el,max_age,max_baseline,base_interpolation_span=None):
    locations=[]
    for r in rec.rows('location'):
        if r['quality_flags'] or not r['lat_deg'] or not r['lon_deg']:continue
        locations.append((int(r['monotonic_ns']),ecef(float(r['lat_deg']),float(r['lon_deg']),float(r['altitude_m'] or 0)),r))
    if not locations:raise ValueError("No native positions for solver initialization")
    times=[x[0] for x in locations]
    seed=locations[0][1];stats=Counter()
    def nearest(t):
        j=bisect.bisect_left(times,t)
        return min([locations[k] for k in (j-1,j) if 0<=k<len(times)],key=lambda a:abs(a[0]-t))
    with open(output,'x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        for e,rx,codes,why in phone_epochs(rec):
            stats['epochs']+=1
            t=int(e['monotonic_ns']);r=dict(epoch_id=e['epoch_id'],monotonic_ns=t,clock_discontinuity=e['hardware_clock_discontinuity_count'],gps_l1_candidates=len(codes),code_type_assumed=any(c.assumed for c in codes))
            loc_t,loc,loc_r=nearest(t)
            if abs(loc_t-t)<=600_000_000:
                r.update(native_age_s=(loc_t-t)/NS,native_lat_deg=loc_r['lat_deg'],native_lon_deg=loc_r['lon_deg'],native_reported_hacc_m=loc_r['h_acc_m'])
            if rx is None:
                r.update(standalone_status='clock_missing_or_invalid',differential_status='clock_missing_or_invalid' if base else 'not_requested')
                writer.writerow(r);continue
            r.update(gps_week=rx//WEEK_NS,gps_tow_s=(rx%WEEK_NS)/NS,utc_epoch_ns=rx+GPS_EPOCH_NS-int(e['leap_second'])*NS)
            if abs(loc_t-t)<=10*NS:seed=loc
            prepared=prepare(codes,nav)
            raw,reason=solve(prepared,nav,seed,min_el)
            r['standalone_status']=reason or 'ok'
            if raw is not None:seed=raw['x'];stats['standalone_ok']+=1
            diff=None;matched=None;r['differential_status']='not_requested'
            if base:
                baseline=np.linalg.norm(seed-base.xyz)/1000;r['base_baseline_km']=baseline
                pair=base.nearest(rx/NS,max_age) if base_interpolation_span is None else None
                interp,span=interpolate_corrections(base,nav,rx/NS,min_el,base_interpolation_span) if base_interpolation_span is not None else ({},None)
                if baseline>max_baseline:r['differential_status']='base_too_far'
                elif pair is None and span is None:r['differential_status']='no_matching_base_epoch'
                else:
                    if span is not None:
                        r['base_bracket_span_s']=span;corrections=interp
                    else:
                        bt,bc=pair;r['base_age_s']=bt-rx/NS
                        corrections=base_corrections(prepare(bc.values(),nav),nav,base.xyz,min_el)
                    common=[v for v in prepared if v[0].sat in corrections and corrections[v[0].sat][1]==v[3]]
                    diff,reason=solve(common,nav,seed,min_el,corrections)
                    r['differential_status']=reason or 'ok'
                    if diff is not None:
                        stats['differential_ok']+=1
                        matched,reason=solve([v for v in common if v[0].sat in diff['sats']],nav,seed,min_el)
                        r['same_satellite_standalone_status']=reason or 'ok'
                        if matched is not None and set(matched['sats'])!=set(diff['sats']):
                            matched=None;r['same_satellite_standalone_status']='different_satellite_subset'
            for prefix,sol in [('standalone',raw),('differential',diff),('same_satellite_standalone',matched)]:
                if sol is not None:
                    r.update({prefix+'_'+k:(' '.join(sol[k]) if k=='sats' else sol[k]) for k in METRICS})
                    if prefix!='same_satellite_standalone' and 'native_age_s' in r:
                        r[prefix+'_minus_native_m']=float(np.linalg.norm((enu_matrix(loc)@(sol['x']-loc))[:2]))
            writer.writerow(r)
    return dict(stats,ionosphere_model='klobuchar' if nav.alpha is not None and nav.beta is not None else 'unmodelled',absolute_accuracy='not_validated',base_position=base.coordinate_source if base else None,base_interpolation_span_s=base_interpolation_span)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    a=sub.add_parser('audit');a.add_argument('zip')
    s=sub.add_parser('solve');s.add_argument('zip');s.add_argument('--nav',nargs='+',required=True)
    s.add_argument('--base',nargs='+');pos=s.add_mutually_exclusive_group();pos.add_argument('--base-ecef',nargs=3,type=float);pos.add_argument('--use-header-position',action='store_true')
    s.add_argument('--output',required=True);s.add_argument('--min-elevation',type=float,default=10);s.add_argument('--max-base-age',type=float,default=.6);s.add_argument('--max-baseline-km',type=float,default=50)
    s.add_argument('--base-interpolation-span',type=float,help='Explicit maximum bracket interval (seconds), no extrapolation')
    args=parser.parse_args();rec=Recording(args.zip)
    try:
        if args.command=='audit':result=audit(rec)
        else:
            if not 5<=args.min_elevation<=45 or not 0<args.max_base_age<=1 or not 0<args.max_baseline_km<=100:raise ValueError("Unsupported quality thresholds")
            if not args.base and (args.base_ecef or args.use_header_position):raise ValueError("Base coordinates require --base")
            if args.base_interpolation_span is not None and (not args.base or not 0<args.base_interpolation_span<=5.1):raise ValueError('Base interpolation requires reference and span <=5.1s')
            nav=Navigation(args.nav);base=Reference(args.base,args.base_ecef,args.use_header_position) if args.base else None
            result=run(rec,nav,base,args.output,math.radians(args.min_elevation),args.max_base_age,args.max_baseline_km,args.base_interpolation_span)
        print(json.dumps(result,indent=2))
    finally:rec.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,StopIteration,np.linalg.LinAlgError) as e:
        raise SystemExit("Error: "+str(e))
