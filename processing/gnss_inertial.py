"""Experimental, bounded offline GNSS-aided inertial motion reconstruction.
No absolute position correction or unsupported gap bridging; Android only.
"""
import argparse
import csv
import json
import math
from collections import Counter
import numpy as np
import gnss_differential as g
import gnss_motion as motion
from srl_process import Recording, clock_anchor, number, NS

MAX_SENSOR_GAP = 100_000_000  # 100 ms; no interpolation across longer gaps
GRID_NS = NS // 10

def rotate(q, v):
    """Vectorized active wxyz quaternion rotation, device to magnetic ENU."""
    u = q[..., 1:]
    a = np.cross(u, v)
    return v + 2 * (q[..., :1] * a + np.cross(u, a))

def to_true(v, declination):
    d = math.radians(declination)
    c, s = math.cos(d), math.sin(d)
    return v @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])

def read_stream(rec, name, keys, variant=None, unknown_heading=False):
    """Keep invalid rows as NaNs so interpolation cannot conceal bad samples."""
    times, values = [], []
    for r in rec.rows(name):
        if variant and r.get('variant') != variant:
            continue
        t = int(r['monotonic_ns'])
        if times and t <= times[-1]:
            raise ValueError(f'{name}: nonincreasing calibrated sensor time')
        times.append(t)
        x = [number(r, k) for k in keys]
        valid = not r['quality_flags'] and r.get('sensor_accuracy') in ('2', '3')
        if name == 'attitude':
            h = number(r, 'heading_accuracy_rad')
            valid &= (r.get('native_reference_frame') == 'android_rotation_vector_magnetic_ENU'
                      and ((h is not None and 0 < h <= math.pi/6)
                           or (unknown_heading and (h is None or h == 0))))
        values.append(x if valid and None not in x else [math.nan]*len(keys))
    return np.array(times, dtype=np.int64), np.array(values, dtype=float).reshape(-1,len(keys))

def interpolate(t, v, query, quaternion=False):
    """Bracket only, exact integer times, short-arc normalized quaternion lerp."""
    query = np.asarray(query, dtype=np.int64)
    out = np.full((len(query),v.shape[1]),np.nan)
    if not len(t): return out
    j = np.searchsorted(t,query)
    k = np.minimum(j,len(t)-1)
    exact = (j<len(t)) & (t[k]==query)
    out[exact] = v[k[exact]]
    ok = ~exact & (j>0) & (j<len(t))
    ix = np.flatnonzero(ok)
    lo, hi = j[ix]-1, j[ix]
    keep = t[hi]-t[lo]<=MAX_SENSOR_GAP
    ix,lo,hi = ix[keep],lo[keep],hi[keep]
    a,b = v[lo],v[hi]
    if quaternion: b = b*np.where(np.sum(a*b,axis=1)<0,-1.,1.)[:,None]
    f = ((query[ix]-t[lo])/(t[hi]-t[lo]))[:,None]
    out[ix] = (1-f)*a+f*b
    if quaternion:
        n = np.linalg.norm(out,axis=1)
        good = np.isfinite(n) & (n>.5)
        out[good] /= n[good,None]
        out[~good] = np.nan
    return out

def attitude_gyro_check(t,q,tg,gyro):
    """Relative rotation from consecutive q vs body gyro at midpoint.
    Compare vectors (not just angular speed); reject discontinuity/jump.
    """
    if len(t)<2:return np.zeros(len(t),dtype=bool)
    a,b=q[:-1],q[1:]
    # conj(a) * b: relative rotation expressed in previous device frame.
    w=np.sum(a*b,axis=1)
    v=a[:,:1]*b[:,1:]-b[:,:1]*a[:,1:]-np.cross(a[:,1:],b[:,1:])
    v *= np.where(w<0,-1.,1.)[:,None]
    n=np.linalg.norm(v,axis=1)
    rv = v*(2*np.arctan2(n,abs(w))/np.maximum(n,1e-12))[:,None]
    dt=(t[1:]-t[:-1])/NS
    rate=rv/dt[:,None]
    observed=interpolate(tg,gyro,t[:-1]+(t[1:]-t[:-1])//2)
    diff=np.linalg.norm(rate-observed,axis=1)
    good=(dt<=MAX_SENSOR_GAP/NS)&(diff<=.7+.3*np.linalg.norm(observed,axis=1))
    out=np.ones(len(t),dtype=bool);out[:-1]&=good;out[1:]&=good
    return out

def prepare_imu(rec,declination,unknown_heading):
    if rec.manifest.get('platform')=='ios' or 'Android' not in rec.manifest.get('raw_coordinate_frame',''):
        raise ValueError('Android magnetic ENU recording required')
    tq,q=read_stream(rec,'attitude',('q_w','q_x','q_y','q_z'),unknown_heading=unknown_heading)
    ta,a=read_stream(rec,'linear_accel',('x','y','z'))
    tg,gyro=read_stream(rec,'gyro',('x','y','z'),'calibrated_api')
    tv,gravity=read_stream(rec,'gravity',('x','y','z'))
    norm=np.linalg.norm(q,axis=1)
    ok=np.isfinite(norm)&(abs(norm-1)<.05)
    q[ok]/=norm[ok,None];q[~ok]=np.nan
    gyro_ok=attitude_gyro_check(tq,q,tg,gyro)
    q[~gyro_ok]=np.nan
    aq=interpolate(tq,q,ta,True)
    grav=rotate(aq,interpolate(tv,gravity,ta))
    gn=np.linalg.norm(grav,axis=1)
    grav_ok=(gn>=8.5)&(gn<=11)&(grav[:,2]>=gn*math.cos(math.radians(10)))
    acc=to_true(rotate(aq,a),declination)
    ang=to_true(rotate(aq,interpolate(tg,gyro,ta)),declination)
    ok=grav_ok & (np.linalg.norm(acc,axis=1)<=20) & np.isfinite(ang).all(axis=1)
    acc[~ok]=np.nan;ang[~ok]=np.nan
    return ta,np.column_stack((acc,ang)),dict(accel_rows=len(ta),valid_accel_rows=int(ok.sum()),
        attitude_rows=len(tq),gyro_consistent_attitude_rows=int(gyro_ok.sum()))

def integrate(t, a):
    """Integral of piecewise-linear acceleration; exact displacement integral."""
    dt=np.diff(t)/NS
    dv=dt[:,None]*(a[:-1]+a[1:])/2
    v=np.vstack((np.zeros((1,2)),np.cumsum(dv,axis=0)))
    dp=v[:-1]*dt[:,None]+dt[:,None]**2*(a[:-1]/3+a[1:]/6)
    return v,np.vstack((np.zeros((1,2)),np.cumsum(dp,axis=0)))

def edge_imu(times,values,t0,t1,samples):
    """Use all native samples, insert endpoints/grid only inside quality brackets."""
    native=times[np.searchsorted(times,t0,'right'):np.searchsorted(times,t1,'left')]
    t=np.unique(np.r_[t0,native,samples,t1]).astype(np.int64)
    if len(native)<10 or np.max(np.diff(t))>MAX_SENSOR_GAP:return None
    data=interpolate(times,values,t)
    if not np.isfinite(data).all():return None
    v,p=integrate(t,data[:,:2])
    ix=np.searchsorted(t,samples)
    return dict(dv=v[-1],dp=p[-1],v=v[ix],p=p[ix],data=data[ix])

def vec(row,keys):
    v=[number(row,k) for k in keys]
    return np.array(v) if None not in v else None

def load_motion(rec,path):
    rows=motion.position_rows(path);out=[]
    for raw in rec.rows('gnss_epochs'):
        eid=int(raw['epoch_id']);r=rows.pop(eid,None);c=clock_anchor(raw)
        utc=c[1] if c else None
        if r is None or int(r['monotonic_ns'])!=int(raw['monotonic_ns']) or int(r['clock_discontinuity'])!=int(raw['hardware_clock_discontinuity_count']) or (int(r['utc_epoch_ns']) if r['utc_epoch_ns'] else None)!=utc:
            raise ValueError('Motion CSV does not match recording')
        ll=vec(r,('fused_lat_deg','fused_lon_deg'))
        if r['fused_status']!='smoothed' or ll is None:ll=None
        d=vec(r,('doppler_ve_mps','doppler_vn_mps')) if r['doppler_status']=='ok' else None
        sig=number(r,'doppler_sigma_mps')
        out.append(dict(id=eid,mono=int(r['monotonic_ns']),utc=utc,clock=int(r['clock_discontinuity']),piece=r['piece_id'],
                        ll=ll,doppler=d if sig and sig>0 else None,doppler_sigma=sig,
                        edge=vec(r,('edge_e_m','edge_n_m')),edge_sigma=number(r,'edge_sigma_m'),
                        edge_source=r['edge_source'],anchor_source=r['anchor_source'],anchor_model=r.get('anchor_model','legacy_code_unspecified')))
    if rows:raise ValueError('Unmatched motion rows')
    return out

def connected(a,b):
    return motion.contiguous(a,b) and a['ll'] is not None and b['ll'] is not None and a['piece']==b['piece'] and b['edge'] is not None and b['edge_sigma'] is not None and b['edge_sigma']>0

def fit_velocities(rows,edges,use_imu):
    """WLS node velocities: Doppler, TDCP interval mean and IMU delta-v.
    Do not double count Doppler-trapezoid as a separate observation.
    """
    n=len(rows);diag=np.zeros(n);off=np.zeros(n-1);rhs=np.zeros((n,2))
    def pair(i,a,b,y,sigma):
        w=1/sigma**2
        diag[i]+=w*a*a;diag[i+1]+=w*b*b;off[i]+=w*a*b
        rhs[i]+=w*a*y;rhs[i+1]+=w*b*y
    if not any(r['doppler'] is not None for r in rows):return None
    for i,r in enumerate(rows):
        if r['doppler'] is not None:
            w=1/max(.30,r['doppler_sigma'])**2
            diag[i]+=w;rhs[i]+=w*r['doppler']
    for i,e in enumerate(edges):
        r=rows[i+1];dt=e['dt'];imu=e['imu'] if use_imu else None
        if r['edge_source']=='tdcp':
            shape=(imu['dp']/dt-imu['dv']/2) if imu else 0
            pair(i,.5,.5,r['edge']/dt-shape,max(.15,r['edge_sigma']/dt))
        if imu:
            # At most short relative acceleration constraint. Unknown residual bias
            # absorbed by a conservative per-edge floor, not integrated indefinitely.
            pair(i,-1.,1.,imu['dv']-e['bias']*dt,max(.35,.5*dt))
    if np.any(diag<=0):return None
    try:v,_=motion.tridiagonal(diag,off,rhs)
    except ValueError:return None
    if not np.isfinite(v).all() or np.max(np.linalg.norm(v,axis=1))>40:return None
    return v

def curve(p0,p1,v0,v1,dt,t,acc_v,acc_p):
    """Cubic correction of integrated acceleration, exactly matching both p/v endpoints."""
    s=t/dt;D=p1-p0-v0*dt-acc_p[-1];V=v1-v0-acc_v[-1]
    # acc arrays include endpoint at t=dt; position and velocity remain continuous.
    p=p0+t[:,None]*v0+acc_p+(3*s*s-2*s**3)[:,None]*D+(s**3-s*s)[:,None]*dt*V
    v=v0+acc_v+(6*s-6*s*s)[:,None]*D/dt+(3*s*s-2*s)[:,None]*V
    return p,v

FIELDS=['utc_epoch_ns','monotonic_ns','epoch_before','epoch_after','piece_id','anchor_source','anchor_model','motion_status','imu_status','velocity_fit_source','heading_quality_policy','declination_deg_east',
        'position_reference','lat_deg','lon_deg','ve_mps','vn_mps','speed_mps','cog_true_deg','gnss_only_lat_deg','gnss_only_lon_deg',
        'gnss_only_ve_mps','gnss_only_vn_mps','gnss_only_speed_mps','accel_e_mps2','accel_n_mps2','accel_up_mps2','gyro_up_rad_s',
        'imu_bias_e_mps2','imu_bias_n_mps2']

def run(rec,motion_path,output,declination,unknown_heading=False):
    if not math.isfinite(declination) or abs(declination)>180:raise ValueError('Invalid declination')
    rows=load_motion(rec,motion_path);times,data,quality=prepare_imu(rec,declination,unknown_heading)
    stats=Counter();stats.update(quality)
    origin=None
    for r in rows:
        if r['ll'] is not None:
            origin=g.ecef(*r['ll'],0);break
    if origin is None:raise ValueError('No valid GNSS track')
    enu=g.enu_matrix(origin)
    with open(output,'x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        i=0
        while i<len(rows)-1:
            if not connected(rows[i],rows[i+1]):i+=1;continue
            j=i+1
            while j+1<len(rows) and connected(rows[j],rows[j+1]):j+=1
            piece=rows[i:j+1];edges=[]
            for a,b in zip(piece,piece[1:]):
                utc=np.arange(((a['utc']+GRID_NS-1)//GRID_NS)*GRID_NS,b['utc'],GRID_NS,dtype=np.int64)
                # affine interpolation in exact integer relative time, no epoch float conversion.
                mono=a['mono']+np.rint((utc-a['utc'])*((b['mono']-a['mono'])/(b['utc']-a['utc']))).astype(np.int64)
                samples=np.r_[mono,b['mono']]
                imu=edge_imu(times,data,a['mono'],b['mono'],samples)
                dt=(b['utc']-a['utc'])/NS
                status='ok' if imu else 'sensor_quality_or_gap'
                if imu and a['doppler'] is not None and b['doppler'] is not None:
                    # Reject gross inconsistency; not a stationarity test.
                    if np.linalg.norm(imu['dv']-(b['doppler']-a['doppler']))>2.5:
                        imu=None;status='doppler_delta_inconsistent'
                edges.append(dict(utc=utc,mono=mono,samples=samples,dt=dt,imu=imu,status=status,bias=np.zeros(2)))
                stats['edges']+=1;stats['imu_'+status]+=1
            # Robust local earth-frame bias proxy vs endpoint Doppler change.
            # Estimate across >=10 eligible neighboring intervals in a 21-edge window.
            residual=np.full((len(edges),2),np.nan)
            for k,(a,b,e) in enumerate(zip(piece,piece[1:],edges)):
                if e['imu'] and a['doppler'] is not None and b['doppler'] is not None:
                    residual[k]=(e['imu']['dv']-b['doppler']+a['doppler'])/e['dt']
            for k,e in enumerate(edges):
                window=residual[max(0,k-10):k+11];good=window[np.isfinite(window).all(axis=1)]
                if len(good)>=10:
                    e['bias']=np.clip(np.median(good,axis=0),-.5,.5)
            vbase=fit_velocities(piece,edges,False);vf=fit_velocities(piece,edges,True)
            piece_imu=any(e['imu'] is not None for e in edges)
            if vbase is None or vf is None:
                stats['unsolved_pieces']+=1;i=j+1;continue
            xy=np.array([(enu@(g.ecef(*r['ll'],0)-origin))[:2] for r in piece])
            for k,(a,b,e) in enumerate(zip(piece,piece[1:],edges)):
                t=np.r_[(e['utc']-a['utc'])/NS,e['dt']]
                zeros=np.zeros((len(t),2));imu=e['imu']
                pb,vb=curve(xy[k],xy[k+1],vbase[k],vbase[k+1],e['dt'],t,zeros,zeros)
                p,v=curve(xy[k],xy[k+1],vf[k],vf[k+1],e['dt'],t,imu['v'] if imu else zeros,imu['p'] if imu else zeros)
                if (not np.isfinite(p).all() or not np.isfinite(v).all() or
                        not np.isfinite(pb).all() or not np.isfinite(vb).all() or
                        max(np.max(np.linalg.norm(v,axis=1)),np.max(np.linalg.norm(vb,axis=1)))>40):
                    stats['implausible_curve_edges_omitted']+=1
                    continue
                for l,(utc,mono) in enumerate(zip(e['utc'],e['mono'])):
                    lat,lon,_=g.geodetic(origin+enu.T@np.r_[p[l],0.])
                    blat,blon,_=g.geodetic(origin+enu.T@np.r_[pb[l],0.])
                    speed=float(np.linalg.norm(v[l]))
                    row=dict(utc_epoch_ns=int(utc),monotonic_ns=int(mono),epoch_before=a['id'],epoch_after=b['id'],piece_id=a['piece'],
                        anchor_source=a['anchor_source'],anchor_model=a['anchor_model'],motion_status='imu_aided' if imu else 'gnss_local_fallback',
                        velocity_fit_source='gnss_and_imu_piece' if piece_imu else 'gnss_only_piece',
                        heading_quality_policy='allow_unknown_experimental' if unknown_heading else 'reported_positive_le_30deg',
                        imu_status=e['status'],declination_deg_east=declination,position_reference='phone_antenna_uncorrected_lever_arm',
                        lat_deg=lat,lon_deg=lon,ve_mps=v[l,0],vn_mps=v[l,1],speed_mps=speed,
                        cog_true_deg=math.degrees(math.atan2(*v[l]))%360 if speed>=.3 else None,
                        gnss_only_lat_deg=blat,gnss_only_lon_deg=blon,gnss_only_ve_mps=vb[l,0],gnss_only_vn_mps=vb[l,1],
                        gnss_only_speed_mps=float(np.linalg.norm(vb[l])))
                    if imu:
                        ax,ay,az,_,_,gz=imu['data'][l]
                        row.update(accel_e_mps2=ax,accel_n_mps2=ay,accel_up_mps2=az,gyro_up_rad_s=gz,
                                   imu_bias_e_mps2=e['bias'][0],imu_bias_n_mps2=e['bias'][1])
                    writer.writerow(row);stats['rows']+=1;stats[row['motion_status']+'_rows']+=1
            i=j+1
    return dict(stats,grid_hz=10,declination_deg_east=declination,allow_unknown_heading_accuracy=unknown_heading,
                absolute_position_improvement='not_estimated',absolute_accuracy='not_validated')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('zip')
    p.add_argument('--motion',required=True);p.add_argument('--output',required=True)
    p.add_argument('--declination',required=True,type=float,help='Degrees east, independently verified for date/location')
    p.add_argument('--allow-unknown-heading-accuracy',action='store_true',help='Experimental override for missing/zero heading accuracy')
    a=p.parse_args();rec=Recording(a.zip)
    try:print(json.dumps(run(rec,a.motion,a.output,a.declination,a.allow_unknown_heading_accuracy),indent=2))
    finally:rec.close()
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,np.linalg.LinAlgError) as e:raise SystemExit('Error: '+str(e))
