"""Experimental multi-GNSS code positioning, with optional dual-band differential.
Independent epoch solutions; no carrier ambiguity resolution, no change to raw exports.
"""
import argparse
import bisect
import csv
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
import numpy as np
import gnss_differential as g
from srl_process import Recording, clock_anchor, NS, GPS_EPOCH_NS

F1=1575.42e6
F5=1176.45e6
F2I=1561.098e6
DAY=86400
BDT_OFFSET=14
BDT_WEEK_OFFSET=1356
IF_A=F1**2/(F1**2-F5**2)
IF_B=1-IF_A
SIGNALS={'G':('C1C','C5Q'),'E':('C1C','C5Q'),'C':('C2I',),'R':('C1C',)}

@dataclass(frozen=True)
class Signal:
    sat:str
    sig:str
    freq:float
    p:float
    sigma:float
    t:float
    tx:float
    assumed:bool

def signal_type(const,freq):
    if const in ('1','6'):
        sys='G' if const=='1' else 'E'
        if abs(freq-F1)<1e5:return sys,'C1C',F1
        if abs(freq-F5)<1e5:return sys,'C5Q',F5
    if const=='5' and abs(freq-F2I)<1e5:return 'C','C2I',F2I
    if const=='3':
        k=round((freq-1602e6)/562500)
        if -7<=k<=6 and abs(freq-(1602e6+k*562500))<1e5:return 'R','C1C',1602e6+k*562500
    return None

def phone_signal(e,r,rx):
    try:
        typ=signal_type(r['constellation'],float(r['carrier_frequency_hz']))
        if typ is None:return None,'unsupported_signal'
        sys,sig,freq=typ;state=int(r['state'])
        lock=bool(state&1 or (sys=='E' and sig=='C1C' and state&1024))
        time_known=state&(128|32768) if sys=='R' else state&(8|16384)
        if not lock or not time_known or state&16:return None,'unresolved_code_time'
        code=r.get('code_type','').strip()
        if code and code!=sig[-1]:return None,'unsupported_tracking_code'
        cn0=float(r['cn0_dbhz']);unc=float(r['received_sv_time_uncertainty_ns'])
        if not math.isfinite(cn0) or cn0<20 or not 0<=unc<=100:return None,'weak_or_uncertain'
        if r.get('multipath')=='1':return None,'multipath_flag'
        sv=int(r['received_sv_time_ns']);offset=float(r['time_offset_ns']);bias=float(e['bias_nanos'])
        if not math.isfinite(offset) or abs(offset)>NS:return None,'invalid_offset'
        # Native system week/day origin relative to GPST. GLONASS day UTC+3h.
        delta=(-BDT_OFFSET if sys=='C' else (10800-int(e['leap_second']) if sys=='R' else 0))*NS
        period=(DAY if sys=='R' else g.WEEK)*NS
        if not 0<=sv<period:return None,'invalid_transmit_time'
        native=rx+delta
        frac=round(bias)-bias+offset
        tau=((native%period-sv)%period+frac)/NS
        p=tau*g.C
        if not 15e6<=p<=35e6:return None,'implausible_range'
        t=rx/NS+frac/NS
        tx=(native-native%period+sv-delta)/NS
        if tx>t:tx-=period/NS
        sat=f"{sys}{int(r['svid']):02d}"
        return Signal(sat,sig,freq,p,max(2.,unc*g.C/NS)*max(1.,10**((35-cn0)/20)),t,tx,not bool(code)),None
    except (ValueError,TypeError,KeyError,OverflowError):return None,'invalid_field'

def phone_epochs(rec):
    if rec.manifest.get('platform')=='ios':raise ValueError('Android raw GNSS required')
    groups=iter(groupby(rec.rows('gnss_measurements'),key=lambda r:int(r['epoch_id'])))
    current=next(groups,None)
    for e in rec.rows('gnss_epochs'):
        eid=int(e['epoch_id']);reasons=Counter();codes={};duplicates=set();rr=[]
        if current and current[0]<eid:raise ValueError('Unmatched raw epoch')
        if current and current[0]==eid:rr=list(current[1]);current=next(groups,None)
        clk=clock_anchor(e)
        if clk is None:
            yield e,None,[],Counter(clock_missing_or_invalid=len(rr));continue
        rx=clk[1]-GPS_EPOCH_NS+int(e['leap_second'])*NS
        for r in rr:
            if r['monotonic_ns']!=e['monotonic_ns']:raise ValueError('Epoch timestamp mismatch')
            s,why=phone_signal(e,r,rx)
            if s is None:reasons[why]+=1;continue
            k=(s.sat,s.sig)
            if k in codes:duplicates.add(k);reasons['duplicate_signal']+=1
            else:codes[k]=s
        for k in duplicates:codes.pop(k,None)
        yield e,rx,list(codes.values()),reasons
    if current:raise ValueError('Unmatched trailing raw epoch')

@dataclass(frozen=True)
class Kepler:
    sat:str;toc:float;toe:float;toe_native:float;issue:float
    af0:float;af1:float;af2:float
    crs:float;dn:float;m0:float;cuc:float;e:float;cus:float;sqrt_a:float
    cic:float;omega0:float;cis:float;i0:float;crc:float;w:float;od:float;idot:float
    bgd:float;source:int
    @property
    def key(self):return self.sat,self.toc,self.toe,self.issue,self.source
    def state(self,t):
        mu=3.986004418e14;omega=7.2921151467e-5 if self.sat[0]=='E' else 7.2921150e-5
        tk=t-self.toe;a=self.sqrt_a**2;M=self.m0+(math.sqrt(mu/a**3)+self.dn)*tk;E=M
        for _ in range(15):
            step=(E-self.e*math.sin(E)-M)/(1-self.e*math.cos(E));E-=step
            if abs(step)<1e-13:break
        phi=math.atan2(math.sqrt(1-self.e**2)*math.sin(E),math.cos(E)-self.e)+self.w
        s,q=math.sin(2*phi),math.cos(2*phi)
        u=phi+self.cus*s+self.cuc*q;r=a*(1-self.e*math.cos(E))+self.crs*s+self.crc*q
        i=self.i0+self.idot*tk+self.cis*s+self.cic*q
        lam=self.omega0+(self.od-omega)*tk-omega*self.toe_native
        x,y=r*math.cos(u),r*math.sin(u)
        pos=np.array([x*math.cos(lam)-y*math.cos(i)*math.sin(lam),x*math.sin(lam)+y*math.cos(i)*math.cos(lam),y*math.sin(i)])
        dc=t-self.toc
        clock=self.af0+self.af1*dc+self.af2*dc*dc-2*math.sqrt(mu)/g.C**2*self.e*self.sqrt_a*math.sin(E)
        return pos,clock

@dataclass(frozen=True)
class Glo:
    sat:str;toc:float;af0:float;af1:float;channel:int;initial:tuple;acc:tuple
    @property
    def key(self):return self.sat,self.toc,self.channel
    def state(self,t):
        # RK4 in rotating PZ-90 ECEF, 30s cache + Hermite interpolation.
        seconds=t-self.toc
        k=math.floor(seconds/30);s=(seconds-30*k)/30
        a=glo_node(self,k);b=glo_node(self,k+1)
        p=(2*s**3-3*s*s+1)*a[:3]+(s**3-2*s*s+s)*30*a[3:]+(-2*s**3+3*s*s)*b[:3]+(s**3-s*s)*30*b[3:]
        return p,self.af0+self.af1*seconds

def glo_derivative(y,acc):
    x,z=y[:3],y[2];v=y[3:];r=np.linalg.norm(x)
    mu=3.9860044e14;omega=7.292115e-5;J2=1.0826257e-3;ae=6378136.
    a=-mu/r**3*x
    k=1.5*J2*mu*ae**2/r**5
    a+=k*x*(5*z*z/r**2-np.array([1.,1.,3.]))
    a+=np.array([omega**2*x[0]+2*omega*v[1],omega**2*x[1]-2*omega*v[0],0])+acc
    return np.r_[v,a]

@lru_cache(maxsize=16384)
def glo_node(e,k):
    if k==0:return np.array(e.initial)
    direction=1 if k>0 else -1
    y=glo_node(e,k-direction);h=30*direction;acc=np.array(e.acc)
    a=glo_derivative(y,acc);b=glo_derivative(y+h*a/2,acc)
    c=glo_derivative(y+h*b/2,acc);d=glo_derivative(y+h*c,acc)
    return y+h*(a+2*b+2*c+d)/6

class Navigation:
    def __init__(self,paths,leap=18):
        self.gps=None;self.by_sat=defaultdict(list);self.alpha=self.beta=None;self.leap=leap
        # Reuse tested GPS parser for files containing GPS. Other systems have explicit time/orbit models.
        gps_paths=[]
        for path in paths:
            with g.open_text(path) as f:
                h=g.header(f,'N');block=[];found=False
                for l in f:
                    if l[0:1].isalpha() and l[1:3].isdigit() and l[3:4]==' ':
                        if block:self.add(block)
                        block=[l.rstrip('\r\n')];found |= l.startswith('G')
                    elif block:block.append(l.rstrip('\r\n'))
                if block:self.add(block)
                if found:gps_paths.append(path)
        if gps_paths:
            self.gps=g.Navigation(gps_paths);self.alpha=self.gps.alpha;self.beta=self.gps.beta
        if not self.gps and not self.by_sat:raise ValueError('No supported ephemerides')
    def add(self,b):
        sys=b[0][0]
        if sys not in 'ECR':return
        if len(b)!=(4 if sys=='R' else 8):raise ValueError('Unsupported or incomplete navigation record (RINEX 3.04 GLONASS)')
        sat=b[0][:3];toc=g.gps_seconds(b[0][4:23].split())
        cc=[g.fl(b[0][23+i*19:42+i*19]) for i in range(3)]
        rows=[[g.fl(l[4+i*19:23+i*19]) if l[4+i*19:23+i*19].strip() else None for i in range(4)] for l in b[1:]]
        if sys=='R':
            if any(x is None for r in rows for x in r[:4]) or rows[0][3]!=0:return
            channel=int(rows[1][3])
            if not -7<=channel<=6:return
            pos=tuple(r[0]*1000 for r in rows);vel=tuple(r[1]*1000 for r in rows);acc=tuple(r[2]*1000 for r in rows)
            if not 2.4e7<np.linalg.norm(pos)<2.7e7:return
            self.by_sat[sat].append(Glo(sat,toc+self.leap,cc[0],cc[1],channel,pos+vel,acc));return
        issue,crs,dn,m0=rows[0];cuc,e,cus,sqrt_a=rows[1];toe,cic,omega0,cis=rows[2];i0,crc,w,od=rows[3]
        idot,source,week,_=rows[4];_,health,bgd,bgd2=rows[5]
        if None in [issue,crs,dn,m0,cuc,e,cus,sqrt_a,toe,cic,omega0,cis,i0,crc,w,od,idot,week,health,bgd]:return
        if health!=0 or not 0<=e<.1 or not 0<=toe<g.WEEK:return
        if sys=='C':
            # MEO only; reject GEO and IGSO (special orbit/ambiguity not assumed).
            if not 5000<sqrt_a<5600:return
            toc+=BDT_OFFSET;absolute=(int(week)+BDT_WEEK_OFFSET)*g.WEEK+toe+BDT_OFFSET
            source=0
        else:
            if source is None or not 5300<sqrt_a<5600:return
            source=int(source)
            if bool(source&256)==bool(source&512):return
            if source&256 and not source&2:return
            if source&512:
                if not source&5 or bgd2 is None:return
                bgd=bgd2
            absolute=int(week)*g.WEEK+toe
        if abs(absolute-toc)>14400:return
        self.by_sat[sat].append(Kepler(sat,toc,absolute,toe,issue,*cc,crs,dn,m0,cuc,e,cus,sqrt_a,cic,omega0,cis,i0,crc,w,od,idot,bgd,source))
    def select(self,s):
        sys=s.sat[0]
        if sys=='G':return self.gps.select(s.sat,s.tx) if self.gps else None
        es=self.by_sat.get(s.sat,[])
        if sys=='R':
            k=round((s.freq-1602e6)/562500)
            es=[e for e in es if e.channel==k and abs(e.toc-s.tx)<=899]
            return min(es,key=lambda e:abs(e.toc-s.tx)) if es else None
        es=[e for e in es if abs(e.toe-s.tx)<=7199 and abs(e.toc-s.tx)<=14399]
        if sys=='E':
            # Prefer F/NAV for a consistent E1/E5a pair. I/NAV is E1-only fallback.
            fs=[e for e in es if e.source&256]
            es=fs if fs or s.sig=='C5Q' else es
        return min(es,key=lambda e:(abs(e.toe-s.tx),abs(e.toc-s.tx))) if es else None

@dataclass
class Obs:
    sat:str;group:str;p:float;sigma:float;t:float;pos:np.ndarray;key:tuple;freq:float;assumed:bool

def prepare(signals,nav):
    out={}
    for s in signals:
        eph=nav.select(s)
        if eph is None:continue
        _,cl=eph.state(s.tx)
        pos,cl=eph.state(s.tx-cl)
        if isinstance(eph,Kepler):
            cl-=eph.bgd*(F1/F5)**2 if s.sig=='C5Q' else eph.bgd
        # GPS L5 uses L1 clock as a common convention ONLY for differential
        # corrections. LNAV TGD is not a GPS L5 ISC.
        group=s.sat[0]+s.sig[1]
        out[(s.sat,s.sig)]=Obs(s.sat,group,s.p+g.C*cl,s.sigma,s.t,pos,eph.key,s.freq,s.assumed)
    return out

def atmosphere(nav,x,t,el,az,freq):
    lat,lon,h=g.geodetic(x);h=max(-100,min(h,5000))
    p=1013.25*(1-2.2557e-5*h)**5.2568;temp=288.15-.0065*h
    vap=.5*6.108*math.exp(17.15*(temp-273.15)/(234.7+temp-273.15))
    trop=.002277*(p+(1255/temp+.05)*vap)/max(.1,math.sin(el))
    if freq==0:return trop
    # Approximate GPS Klobuchar scaled to all single-frequency bands.
    # No Galileo NeQuick or BDS-specific ionosphere coefficient claim.
    return trop+(g.atmosphere(nav,x,t,el,az)-trop)*(F1/freq)**2

class Reference:
    def __init__(self,path,nav,xyz=None,allow_header=False):
        self.epochs={};self.breaks=[];self.cache={};self.nav=nav
        with g.open_text(path) as f:
            h=g.header(f,'O');types={};counts={};sys=None;position=None;ts=None;applied=0
            for l in h:
                label=l[60:80].strip()
                if label=='SYS / # / OBS TYPES':
                    if l[:1].strip():sys=l[0];counts[sys]=int(l[3:6]);types[sys]=[]
                    if sys is None:raise ValueError('Bad observation type continuation')
                    types[sys].extend(l[7:60].split())
                elif label=='APPROX POSITION XYZ':position=np.array([float(x) for x in l[:60].split()])
                elif label=='TIME OF FIRST OBS':ts=l[48:51].strip()
                elif label=='RCV CLOCK OFFS APPL':applied=int(l[:6])
            if any(len(types[k])!=counts[k] for k in types) or ts!='GPS':raise ValueError('Incomplete types or non-GPS base time')
            self.xyz=np.array(xyz) if xyz is not None else position
            if xyz is None and not allow_header:raise ValueError('Explicit reference coordinates or header opt-in required')
            if self.xyz is None or self.xyz.shape!=(3,) or not np.isfinite(self.xyz).all() or not 6e6<np.linalg.norm(self.xyz)<7e6:raise ValueError('Invalid base coordinates')
            if position is not None and np.linalg.norm(position-self.xyz)>100:raise ValueError('Base coordinate discrepancy')
            self.coordinate_source='surveyed_antenna_ecef' if xyz is not None else 'provisional_rinex_header'
            for l in f:
                if not l.startswith('>'):continue
                flag=int(l[31]);n=int(l[32:35])
                t=g.gps_seconds(l[1:31].split()[:6]) if l[1:30].strip() else None
                if flag==4:
                    if t is not None:self.breaks.append(t)
                    else:
                        # Undated event breaks next bracket as well (first following epoch).
                        self.breaks.append(max(self.epochs,default=-math.inf)+.001)
                    for _ in range(n):
                        if next(f)[60:80].strip() not in ('PRN / # OF OBS','# OF SATELLITES','COMMENT'):
                            raise ValueError('Unsupported reference header change')
                    continue
                if t is None:raise ValueError('Undated observation epoch')
                offset=float(l[41:56]) if l[41:56].strip() else 0
                if flag!=0 or (not applied and abs(offset)>.005):
                    self.breaks.append(t)
                    for _ in range(n):next(f)
                    continue
                codes=[]
                for _ in range(n):
                    line=next(f).rstrip('\r\n');sat=line[:3];sys=sat[:1]
                    for sig in SIGNALS.get(sys,()):
                        if sig not in types.get(sys,[]):continue
                        i=types[sys].index(sig);value=line[3+16*i:17+16*i].strip()
                        if not value:continue
                        p=g.fl(value)
                        if not 15e6<=p<=35e6:continue
                        freq=F5 if sig=='C5Q' else F2I if sys=='C' else F1
                        if sys=='R':
                            # Pick matching frequency from nearby broadcast record.
                            es=[e for e in nav.by_sat.get(sat,[]) if abs(e.toc-(t-p/g.C))<=899]
                            if not es:continue
                            freq=1602e6+min(es,key=lambda e:abs(e.toc-t)).channel*562500
                        codes.append(Signal(sat,sig,freq,p,1.,t,t-p/g.C,False))
                if codes:
                    if t in self.epochs:raise ValueError('Duplicate base epoch')
                    self.epochs[t]=codes
        self.times=sorted(self.epochs);self.breaks.sort()
        if not self.times:raise ValueError('No usable reference data')
    def residuals(self,t,min_el):
        k=(t,min_el)
        if k not in self.cache:
            groups=defaultdict(list);r={}
            for key,o in prepare(self.epochs[t],self.nav).items():
                rho,_,el,az=g.geometry(o.pos,self.xyz)
                if el<min_el:continue
                val=o.p-rho-atmosphere(self.nav,self.xyz,o.t,el,az,o.freq)
                r[key]=(val,o.key);groups[o.group].append(val)
            # Remove independent base receiver/signal clock offsets.
            self.cache[k]={key:(val-np.median(groups[key[0][0]+key[1][1]]),ek)
                           for key,(val,ek) in r.items() if len(groups[key[0][0]+key[1][1]])>=2}
        return self.cache[k]
    def corrections(self,t,min_el,max_span=5.1):
        i=bisect.bisect_left(self.times,t)
        if i<len(self.times) and self.times[i]==t:return self.residuals(t,min_el),0.
        if not 0<i<len(self.times):return {},None
        a,b=self.times[i-1:i+1]
        if b-a>max_span or bisect.bisect_right(self.breaks,a)!=bisect.bisect_right(self.breaks,b):return {},None
        x,y=self.residuals(a,min_el),self.residuals(b,min_el);f=(t-a)/(b-a)
        return {k:((1-f)*v+f*y[k][0],ek) for k,(v,ek) in x.items() if k in y and y[k][1]==ek},b-a

def select_observations(prepared,dual=False,corrections=None,systems='GECR'):
    primary={};pairs={}
    corrected={}
    for k,o in prepared.items():
        if o.sat[0] not in systems:continue
        if corrections is not None:
            if k not in corrections or corrections[k][1]!=o.key:continue
            o=Obs(o.sat,o.group,o.p-corrections[k][0],o.sigma,o.t,o.pos,o.key,o.freq,o.assumed)
        corrected[k]=o
        if k[1]==SIGNALS[k[0][0]][0]:primary[k[0]]=o
    if dual:
        for sat,a in primary.items():
            b=corrected.get((sat,'C5Q'))
            if b is None or sat[0] not in 'GE' or a.key!=b.key or abs(a.t-b.t)>.005:continue
            if sat[0]=='G' and corrections is None:continue
            # One IF observation per satellite; no double counting of primary.
            # Geometry uses primary-band transmit position; reject large differences.
            if np.linalg.norm(a.pos-b.pos)>10:continue
            if abs(a.p-b.p)>100:continue
            pairs[sat]=Obs(sat,sat[0]+'IF',IF_A*a.p+IF_B*b.p,
                           math.hypot(IF_A*a.sigma,IF_B*b.sigma),a.t,a.pos,a.key,0.,a.assumed or b.assumed)
        # Each IF bias class needs redundancy; retain L1/E1 when only one pair.
        cnt=Counter(o.group for o in pairs.values())
        for sat,o in pairs.items():
            if cnt[o.group]>=2:primary[sat]=o
    return list(primary.values())

def solve(obs,nav,seed,min_el,differential=False,excluded=()):
    x=np.array(seed,dtype=float);bias={};last=None
    for _ in range(15):
        entries=[]
        for o in obs:
            if o.sat in excluded:continue
            rho,gradient,el,az=g.geometry(o.pos,x)
            if el<min_el:continue
            # Allow for inter-system and inter-band receiver biases; no common clock assumption.
            err=o.p-rho-atmosphere(nav,x,o.t,el,az,o.freq)
            sigma=math.hypot(o.sigma,2 if differential else 4)/max(.2,math.sin(el))
            entries.append((o,gradient,err,sigma))
        counts=Counter(o.group for o,*_ in entries);groups=sorted(k for k,n in counts.items() if n>=2)
        entries=[v for v in entries if v[0].group in groups]
        npar=3+len(groups)
        if len(entries)<npar+1:return None,'insufficient_independent_observations'
        H=np.array([[*grad,*[float(gr==o.group) for gr in groups]] for o,grad,err,sig in entries])
        v=np.array([err-bias.get(o.group,0.) for o,grad,err,sig in entries])
        sig=np.array([sig for o,grad,err,sig in entries]);mat=H/sig[:,None]
        step,_,rank,_=np.linalg.lstsq(mat,v/sig,rcond=None)
        if rank<npar or not np.isfinite(step).all() or np.linalg.cond(mat)>1e4:return None,'poor_geometry'
        x+=step[:3]
        for k,d in zip(groups,step[3:]):bias[k]=bias.get(k,0)+d
        last=(H,v,sig,entries,groups,mat)
        if np.linalg.norm(step)<.001:break
    else:return None,'nonconvergent'
    H,v,sig,entries,groups,mat=last;v-=H@step
    if not 6.2e6<np.linalg.norm(x)<6.5e6:return None,'implausible_position'
    lat,lon,h=g.geodetic(x)
    if not -1000<h<10000:return None,'implausible_height'
    enu=g.enu_matrix(x);cov=np.linalg.inv(mat.T@mat);scale=max(1,float(np.sum((v/sig)**2))/(len(v)-H.shape[1]))
    hdop=math.sqrt(np.trace((enu@np.linalg.inv(H.T@H)[:3,:3]@enu.T)[:2,:2]))
    if hdop>10:return None,'poor_hdop'
    worst=int(np.argmax(abs(v/sig)))
    if abs(v[worst]/sig[worst])>4:
        if len(excluded)<3 and len(v)>H.shape[1]+1:return solve(obs,nav,seed,min_el,differential,(*excluded,entries[worst][0].sat))
        return None,'inconsistent_residuals'
    rms=float(np.sqrt(np.mean(v*v)))
    if rms>30:return None,'inconsistent_residuals'
    sats=[o.sat for o,*_ in entries]
    return dict(x=x,lat_deg=lat,lon_deg=lon,alt_m=h,n=len(v),rms_m=rms,hdop=hdop,
                formal_horizontal_sigma_m=math.sqrt(np.trace((enu@cov[:3,:3]@enu.T)[:2,:2])*scale),
                sats=sats,groups=groups,if_count=sum(o.freq==0 for o,*_ in entries),excluded=len(excluded),
                systems=''.join(sorted(set(s[0] for s in sats)))),None

METRICS=['lat_deg','lon_deg','alt_m','n','rms_m','hdop','formal_horizontal_sigma_m','sats','groups','if_count','excluded','systems']
FIELDS=['epoch_id','monotonic_ns','utc_epoch_ns','clock_discontinuity','mode','requested_systems','candidate_counts','prepared_counts','rejected_counts','code_type_assumed','base_bracket_span_s','base_baseline_km','standalone_status','differential_status']+[p+'_'+k for p in ('standalone','differential') for k in METRICS]

def run(rec,nav,base,output,dual=False,systems='GECR',min_el=math.radians(10),max_baseline=50):
    locations=[]
    for r in rec.rows('location'):
        if not r['quality_flags'] and r['lat_deg'] and r['lon_deg']:
            locations.append((int(r['monotonic_ns']),g.ecef(float(r['lat_deg']),float(r['lon_deg']),float(r['altitude_m'] or 0))))
    if not locations:raise ValueError('No native initialization fix')
    times=[t for t,_ in locations];seed=locations[0][1];stats=Counter()
    with open(output,'x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        for e,rx,codes,why in phone_epochs(rec):
            stats['epochs']+=1;t=int(e['monotonic_ns'])
            row=dict(epoch_id=e['epoch_id'],monotonic_ns=t,clock_discontinuity=e['hardware_clock_discontinuity_count'],
                     mode='dual' if dual else 'primary',requested_systems=systems,standalone_status='clock_missing_or_invalid',
                     differential_status='clock_missing_or_invalid' if base else 'not_requested',rejected_counts=json.dumps(why,sort_keys=True),
                     candidate_counts=json.dumps(Counter(c.sat[0]+c.sig[1] for c in codes),sort_keys=True),
                     code_type_assumed=any(c.assumed for c in codes))
            if rx is not None:
                if int(e['leap_second'])!=nav.leap:raise ValueError('Recording leap second differs from navigation assumption')
                row['utc_epoch_ns']=rx+GPS_EPOCH_NS-nav.leap*NS
                j=bisect.bisect_left(times,t)
                lt,loc=min((locations[k] for k in (j-1,j) if 0<=k<len(times)),key=lambda a:abs(a[0]-t))
                if abs(t-lt)<=10*NS:seed=loc
                prepared=prepare(codes,nav)
                row['prepared_counts']=json.dumps(Counter(o.group for o in prepared.values()),sort_keys=True)
                raw,reason=solve(select_observations(prepared,dual,systems=systems),nav,seed,min_el)
                row['standalone_status']=reason or 'ok'
                if raw:seed=raw['x']
                diff=None
                if base:
                    baseline=np.linalg.norm(seed-base.xyz)/1000;row['base_baseline_km']=baseline
                    if baseline>max_baseline:row['differential_status']='base_too_far'
                    else:
                        corr,span=base.corrections(rx/NS,min_el);row['base_bracket_span_s']=span
                        if span is None:row['differential_status']='no_matching_base_epoch'
                        else:
                            diff,reason=solve(select_observations(prepared,dual,corr,systems),nav,seed,min_el,True)
                            row['differential_status']=reason or 'ok'
                for prefix,sol in [('standalone',raw),('differential',diff)]:
                    if sol:
                        stats[prefix+'_ok']+=1;stats[prefix+'_if_observations']+=sol['if_count']
                        row.update({prefix+'_'+k:(' '.join(sol[k]) if isinstance(sol[k],list) else sol[k]) for k in METRICS})
            writer.writerow(row)
    return dict(stats,systems=systems,dual=dual,absolute_accuracy='not_validated',base_position=base.coordinate_source if base else None)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('zip');p.add_argument('--nav',nargs='+',required=True)
    p.add_argument('--base');b=p.add_mutually_exclusive_group();b.add_argument('--base-ecef',nargs=3,type=float);b.add_argument('--use-header-position',action='store_true')
    p.add_argument('--output',required=True);p.add_argument('--dual',action='store_true');p.add_argument('--systems',default='GECR');p.add_argument('--leap',type=int,default=18)
    a=p.parse_args()
    if not a.systems or any(x not in 'GECR' for x in a.systems) or len(set(a.systems))!=len(a.systems) or not 0<=a.leap<=60:raise ValueError('Invalid systems/leap')
    if not a.base and (a.base_ecef or a.use_header_position):raise ValueError('Base coordinates require base input')
    rec=Recording(a.zip)
    try:
        nav=Navigation(a.nav,a.leap);base=Reference(a.base,nav,a.base_ecef,a.use_header_position) if a.base else None
        print(json.dumps(run(rec,nav,base,a.output,a.dual,a.systems),indent=2))
    finally:rec.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,StopIteration,np.linalg.LinAlgError) as e:raise SystemExit('Error: '+str(e))
