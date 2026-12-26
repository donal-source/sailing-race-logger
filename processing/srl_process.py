"""Offline baseline for Sailing Race Logger 0.1-alpha ZIPs (Python 3.10+, stdlib only)."""
import argparse
import bisect
import csv
import datetime as dt
import io
import json
import math
import statistics
import sys
import zipfile
from pathlib import Path

NS = 1_000_000_000
GPS_EPOCH_NS = 315964800 * NS
STEP = NS // 2

def vector(row):
    return tuple(float(row[k]) for k in ("x", "y", "z"))

def dot(a,b):
    return sum(x*y for x,y in zip(a,b))

def cross(a,b):
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])

def norm(v):
    return math.sqrt(dot(v,v))

def unit(v):
    n=norm(v)
    if not math.isfinite(n) or n<1e-10:
        raise ValueError("Invalid zero/non-finite vector")
    return tuple(x/n for x in v)

def angle(a,b):
    return math.degrees(math.acos(max(-1,min(1,dot(unit(a),unit(b))))))

def matrix_from_poses(upright, starboard):
    """Rows = boat axes expressed in device coordinates; positive heel starboard-down."""
    z=unit(upright)
    h=unit(starboard)
    tilt=angle(z,h)
    if not 10 <= tilt <= 60:
        raise ValueError(f"Reference poses differ by {tilt:.1f} degrees; require 10–60 degrees")
    y=unit(tuple(a-dot(h,z)*b for a,b in zip(h,z)))
    x=unit(cross(y,z))
    y=cross(z,x)
    return (x,y,z),tilt

def rotate(q,v):
    """Active Android quaternion, w,x,y,z; device -> magnetic east,north,up."""
    w,x,y,z=unit(q)
    u=(x,y,z)
    a=cross(u,v); b=cross(u,a)
    return tuple(p+2*(w*r+s) for p,r,s in zip(v,a,b))

def boat_attitude(q,axes):
    f,p,u=(rotate(q,a) for a in axes)
    pitch=math.degrees(math.asin(max(-1,min(1,f[2]))))
    if abs(pitch)>85:
        return None,None,pitch
    heading=math.degrees(math.atan2(f[0],f[1]))%360
    if heading>=360: heading=0.0
    heel=math.degrees(math.atan2(p[2],u[2]))
    return heading,heel,pitch

def ios_boat_attitude(gravity, magnetic, axes):
    """Use matched iOS up vector and calibrated field, not native quaternion frame assumptions."""
    u=unit(gravity)
    f,p,z=axes
    pitch=math.degrees(math.asin(max(-1,min(1,dot(f,u)))))
    if abs(pitch)>85:
        return None,None,pitch
    heel=math.degrees(math.atan2(dot(p,u),dot(z,u)))
    if magnetic is None:
        return None,heel,pitch
    horizontal=tuple(x-dot(magnetic,u)*y for x,y in zip(magnetic,u))
    if norm(horizontal)<1:  # no stable horizontal field; do not infer heading
        return None,heel,pitch
    north=unit(horizontal)
    east=cross(north,u)
    heading=math.degrees(math.atan2(dot(f,east),dot(f,north)))%360
    return (0.0 if heading>=360 else heading),heel,pitch

def number(row,key):
    try:
        v=float(row[key])
        return v if math.isfinite(v) else None
    except (ValueError,TypeError,KeyError):
        return None

class Recording:
    def __init__(self,path):
        self.zip=zipfile.ZipFile(path)
        self.manifest=json.loads(self.zip.read("manifest.json"))
        if self.manifest.get("schema_version")!="0.1-alpha":
            raise ValueError("Unsupported schema")
        self.seg=self.manifest["segment_id"]
    def rows(self,name):
        with self.zip.open(name+".csv") as raw, io.TextIOWrapper(raw,encoding="utf-8",newline="") as src:
            i=0
            for i,row in enumerate(csv.DictReader(src),1):
                if row["segment_id"]!=self.seg or int(row["seq"])!=i:
                    raise ValueError(f"{name}: segment or sequence mismatch at row {i}")
                yield row
            expected=self.manifest["streams"][name]["rows"]
            if i!=expected:
                raise ValueError(f"{name}: manifest row count mismatch")
    def close(self):
        self.zip.close()

def timestamp(row):
    return int(row["monotonic_ns"])

def clock_anchor(row):
    """GPS UTC conversion with exact integer arithmetic before fractional bias correction."""
    keys=("time_nanos","full_bias_nanos","bias_nanos","leap_second","elapsed_realtime_nanos","hardware_clock_discontinuity_count")
    if any(not row.get(k) for k in keys) or "arrival_time_only" in row.get("quality_flags",""):
        return None
    bias=number(row,"bias_nanos")
    if bias is None: return None
    t=int(row["elapsed_realtime_nanos"])
    leap=int(row["leap_second"])
    if t!=timestamp(row) or not 0<=leap<=60: return None
    utc=int(row["time_nanos"])-int(row["full_bias_nanos"])-round(bias)+GPS_EPOCH_NS-leap*NS
    # Reject grossly implausible receiver date vs the system clock, not small offsets.
    if abs(utc-int(row["utc_epoch_ms"])*1_000_000)>86400*NS: return None
    return (t,utc,int(row["hardware_clock_discontinuity_count"]),leap)

class Clock:
    def __init__(self,anchors,source):
        self.anchors=anchors
        self.source=source
        if len(anchors)<2: raise ValueError(f"Insufficient {source} anchors")
        self.t=[a[0] for a in anchors];self.utc=[a[1] for a in anchors]
        if any(b<=a for a,b in zip(self.t,self.t[1:])) or any(b<=a for a,b in zip(self.utc,self.utc[1:])):
            raise ValueError("Nonmonotonic clock; split into segments before export")
    def time_at(self,utc):
        i=bisect.bisect_left(self.utc,utc)
        if i<len(self.utc) and self.utc[i]==utc: return self.t[i]
        if not 0<i<len(self.utc): return None
        a,b=self.anchors[i-1:i+1]
        delta=b[0]-a[0]; du=b[1]-a[1]
        if a[2:]!=b[2:] or delta>3*NS or abs(du-delta)>20_000_000:
            return None
        return a[0]+((utc-a[1])*delta+du//2)//du

def make_clock(rec,source):
    if source=="gnss":
        if rec.manifest.get("platform")=="ios":
            raise ValueError("iOS does not expose raw GNSS clocks; explicitly choose --clock system (uncalibrated OS time)")
        anchors=[a for r in rec.rows("gnss_epochs") if (a:=clock_anchor(r)) is not None]
    else:
        anchors=[]
        for r in rec.rows("diagnostics"):
            if r["kind"]!="clock_anchor": continue
            d=dict(x.split("=",1) for x in r["detail"].split(";") if "=" in x)
            if "wall_ms" in d and "elapsed_ns" in d:
                if rec.manifest.get("platform")=="ios" and not 0<=int(d.get("pair_bracket_ns","0"))<=20_000_000: continue
                anchors.append((int(d["elapsed_ns"]),int(d["wall_ms"])*1_000_000,0,0))
    return Clock(anchors,source)

def pose_window(rec,start,duration):
    start_ns=None; g=[]; motion=[]
    for r in rec.rows("gravity"):
        t=timestamp(r)
        if start_ns is None: start_ns=t+round(start*NS)
        if start_ns<=t<start_ns+duration*NS:
            if not r["quality_flags"]: g.append((t,vector(r)))
    if len(g)<max(20,duration*10) or g[-1][0]-g[0][0]<(duration-.2)*NS:
        raise ValueError("Insufficient reliable gravity data in pose window")
    avg=tuple(statistics.mean(v[i] for _,v in g) for i in range(3))
    spread=max(angle(v,avg) for _,v in g)
    if not 8.5<=norm(avg)<=11 or spread>3:
        raise ValueError(f"Pose insufficiently stable: gravity angular spread {spread:.2f} degrees")
    for r in rec.rows("gyro"):
        if r["variant"]==("raw_api" if rec.manifest.get("platform")=="ios" else "calibrated_api") and not r["quality_flags"] and start_ns<=timestamp(r)<start_ns+duration*NS:
            motion.append(norm(vector(r)))
    if len(motion)<duration*10 or max(motion)>0.15:
        raise ValueError("Boat/phone moved during reference pose or gyro coverage insufficient")
    return avg,{"samples":len(g),"max_gravity_angle_deg":spread,"max_gyro_rad_s":max(motion)}

def pose_markers(rec):
    first=next(rec.rows("gravity"),None)
    if first is None: raise ValueError("No gravity data for calibration")
    origin=timestamp(first)
    upright=None;pair=None
    for r in rec.rows("events"):
        kind=r["marker_type"]
        if kind=="calibration_upright":
            upright=int(r["target_monotonic_ns"]);pair=None
        elif kind=="calibration_starboard_down" and upright is not None:
            pair=(upright,int(r["target_monotonic_ns"]));upright=None
    if pair is None: raise ValueError("No complete upright/starboard marker pair; specify manual windows")
    return tuple((t-origin)/NS for t in pair)

def calibration(rec,args):
    if args.upright is None and args.starboard is None:
        args.upright,args.starboard=pose_markers(rec)
        if args.duration!=5: raise ValueError("Marker-based calibration uses fixed five-second windows")
    if args.upright is None or args.starboard is None:
        raise ValueError("Specify both manual windows or use neither to read app markers")
    args.mount_id=args.mount_id or rec.manifest.get("mount_id")
    if not args.mount_id or not args.mount_id.strip(): raise ValueError("Supply a mount ID")
    if rec.manifest.get("mount_id") and args.mount_id!=rec.manifest["mount_id"]:
        raise ValueError("Mount ID disagrees with session manifest")
    if not all(math.isfinite(x) for x in (args.upright,args.starboard,args.duration)) or args.upright<0 or args.starboard<0 or args.duration<3 or args.starboard-args.upright<args.duration:
        raise ValueError("Use separate upright then starboard windows, each at least 3 seconds")
    z,qa=pose_window(rec,args.upright,args.duration)
    h,qb=pose_window(rec,args.starboard,args.duration)
    axes,tilt=matrix_from_poses(z,h)
    return {"version":1,"id":__import__("uuid").uuid4().hex,"method":"upright_then_starboard_down",
            "device_id":rec.manifest["device_id"],"boat_name":rec.manifest["boat_name"],
            "session_id":rec.manifest["session_id"],"mount_id":args.mount_id,
            "device_to_boat_rows":axes,"reference_tilt_deg":tilt,"upright_quality":qa,"starboard_quality":qb,
            "upright_start_s":args.upright,"starboard_start_s":args.starboard,"duration_s":args.duration,
            "limitations":"Assumes level upright and pure starboard roll, fixed mount; no lever-arm correction."}

class Series:
    """Small position/attitude series; source rows remain unmodified."""
    def __init__(self,rows):
        # Ordered native timestamps; discard repeated/reversed time rather than interpolate across them.
        self.rows=[];self.t=[]
        for row in rows:
            t=timestamp(row)
            if not self.t or t>self.t[-1]:
                self.rows.append(row);self.t.append(t)
    def bracket(self,t,maxgap):
        i=bisect.bisect_left(self.t,t)
        if i<len(self.t) and self.t[i]==t: return self.rows[i],self.rows[i],0,"observed"
        if 0<i<len(self.t) and self.t[i]-self.t[i-1]<=maxgap:
            return self.rows[i-1],self.rows[i],(t-self.t[i-1])/(self.t[i]-self.t[i-1]),"interpolated"
        return None
    def nearest(self,t,maxage):
        i=bisect.bisect_left(self.t,t)
        candidates=[j for j in (i-1,i) if 0<=j<len(self.t)]
        if not candidates:return None
        j=min(candidates,key=lambda k:abs(self.t[k]-t))
        if abs(self.t[j]-t)>maxage:return None
        return self.rows[j],(self.t[j]-t)/1e6

def interpolate(pair,key,circular=False):
    a,b,f,_=pair;x=number(a,key);y=number(b,key)
    if x is None or y is None:return None
    if circular:
        value=(x+f*((y-x+180)%360-180))%360
        return 0.0 if value>=360 else value
    return x+f*(y-x)

FIELDS=["timestamp","utc_epoch_ns","monotonic_ns","clock_source","position_source","position_reference","latitude","longitude","sog_kts","cog","horizontal_accuracy_m","orientation_source","orientation_age_ms","heading_accuracy_rad","heading_magnetic_deg","hdg_true","heel","trim","calibration_id","quality_flags"]

def iso(ns):
    s,rest=divmod(ns,NS)
    return dt.datetime.fromtimestamp(s,dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")+f".{rest//1_000_000:03d}+00:00"

def export(rec,args):
    if args.declination is not None and (not math.isfinite(args.declination) or abs(args.declination)>180):
        raise ValueError("Declination must be finite and between -180 and 180 degrees")
    clock=make_clock(rec,args.clock)
    axes=None;cal=None
    if args.calibration:
        cal=json.loads(Path(args.calibration).read_text())
        if cal["device_id"]!=rec.manifest["device_id"] or cal["boat_name"]!=rec.manifest["boat_name"]:
            raise ValueError("Calibration belongs to another device or boat")
        if rec.manifest.get("mount_id") and rec.manifest["mount_id"]!=cal["mount_id"]:
            raise ValueError("Calibration mount ID differs from session manifest")
        if cal["session_id"]!=rec.manifest["session_id"] and args.confirm_reused_mount!=cal["mount_id"]:
            raise ValueError("Different session: explicitly confirm unchanged mount ID, or recalibrate")
        if cal["version"]!=1: raise ValueError("Unknown calibration version")
        axes=cal["device_to_boat_rows"]
        if len(axes)!=3 or any(len(a)!=3 for a in axes) or any(abs(norm(a)-1)>1e-6 for a in axes) or any(abs(dot(axes[i],axes[j]))>1e-6 for i in range(3) for j in range(i)) or dot(cross(axes[0],axes[1]),axes[2])<.999999:
            raise ValueError("Invalid calibration rotation")
    loc=Series(r for r in rec.rows("location") if not r["quality_flags"] and number(r,"lat_deg") is not None and number(r,"lon_deg") is not None)
    ios=rec.manifest.get("platform")=="ios"
    if ios and axes:
        gravity=Series(r for r in rec.rows("gravity") if not r["quality_flags"] and all(number(r,k) is not None for k in ("x","y","z")))
        mag=Series(r for r in rec.rows("magnetometer") if r["variant"]=="calibrated_api" and not r["quality_flags"] and all(number(r,k) is not None for k in ("x","y","z")))
    elif not ios:
        att=Series(r for r in rec.rows("attitude") if r["native_reference_frame"]=="android_rotation_vector_magnetic_ENU")
    count=0; positions=0; orientations=0; missing_clock=0
    with open(args.output,"x",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,FIELDS);writer.writeheader()
        for utc in range(((clock.utc[0]+STEP-1)//STEP)*STEP,clock.utc[-1]+1,STEP):
            t=clock.time_at(utc)
            row={"timestamp":iso(utc),"utc_epoch_ns":utc,"monotonic_ns":t,"clock_source":args.clock+"_estimated" if t is not None else "unavailable",
                 "position_source":"missing","orientation_source":"missing","position_reference":"phone_antenna","calibration_id":cal["id"] if cal else None}
            flags=["ios_system_clock_unvalidated","ios_location_wall_mapped"] if ios else []
            if t is None: missing_clock+=1;flags.append("clock_gap")
            else:
                pair=loc.bracket(t,2_500_000_000)
                if pair:
                    row.update(latitude=interpolate(pair,"lat_deg"),longitude=((interpolate(pair,"lon_deg",True)+180)%360-180),position_source=pair[3])
                    speed=interpolate(pair,"sog_mps")
                    row["sog_kts"]=speed/0.5144444444444445 if speed is not None and speed>=0 else None
                    if speed is not None and speed>=.3 and all((number(r,"sog_mps") or 0)>=.3 for r in pair[:2]):row["cog"]=interpolate(pair,"cog_true_deg",True)
                    else:flags.append("cog_low_speed_or_missing")
                    acc=[number(r,"h_acc_m") for r in pair[:2]]
                    row["horizontal_accuracy_m"]=max(acc) if all(a is not None for a in acc) else None
                    positions+=1
                else:flags.append("position_gap")
                if axes and ios:
                    nearest=gravity.nearest(t,100_000_000)
                    if nearest:
                        a,age=nearest
                        # Calibrated magnetic and gravity are emitted from the same
                        # Core Motion callback, require exact source-time match.
                        m=mag.nearest(timestamp(a),0)
                        if 8.5<=norm(vector(a))<=11:
                            head,heel,pitch=ios_boat_attitude(vector(a),vector(m[0]) if m else None,axes)
                            row.update(orientation_source="nearest_ios_gravity_magnetic_estimate",orientation_age_ms=age,heading_magnetic_deg=head,heel=heel,trim=pitch)
                            if head is not None and args.declination is not None:row["hdg_true"]=(head+args.declination)%360
                            else:flags.append("true_heading_unavailable")
                            flags.append("magnetic_heading_unvalidated" if head is not None else "magnetic_heading_unavailable")
                            orientations+=1
                    if row["orientation_source"]=="missing":flags.append("orientation_gap_or_unreliable")
                elif axes:
                    nearest=att.nearest(t,100_000_000)
                    if nearest:
                        a,age=nearest
                        q=[number(a,k) for k in ("q_w","q_x","q_y","q_z")]
                        if all(v is not None for v in q) and .95<=norm(q)<=1.05 and "unreliable" not in a["quality_flags"]:
                            head,heel,pitch=boat_attitude(q,axes)
                            row.update(orientation_source="nearest_android_estimate",orientation_age_ms=age,heading_magnetic_deg=head,heel=heel,trim=pitch,heading_accuracy_rad=number(a,"heading_accuracy_rad"))
                            if head is not None and args.declination is not None:row["hdg_true"]=(head+args.declination)%360
                            else:flags.append("true_heading_unavailable")
                            flags.append("magnetic_heading_unvalidated")
                            orientations+=1
                    if row["orientation_source"]=="missing":flags.append("orientation_gap_or_unreliable")
                else:flags.append("mount_uncalibrated")
            row["quality_flags"]=";".join(flags)
            writer.writerow(row);count+=1
    return {"rows":count,"position_rows":positions,"orientation_rows":orientations,"clock_gap_rows":missing_clock,"clock_anchor_count":len(clock.anchors),"clock_source":args.clock,"position_is_phone_not_hull_reference":True}

def inspect(rec):
    out={}
    for name in rec.manifest["streams"]:
        stats={}
        for r in rec.rows(name):
            variant=r.get("variant") or "all"
            s=stats.setdefault(variant,{"rows":0,"first":None,"last":None,"max_gap_ns":0,"backwards":0})
            t=timestamp(r);last=s["last"]
            if last is not None:
                if t<last:s["backwards"]+=1
                else:s["max_gap_ns"]=max(s["max_gap_ns"],t-last)
            if s["first"] is None:s["first"]=t
            s["last"]=t;s["rows"]+=1
        for s in stats.values():
            span=s["last"]-s["first"]
            s["mean_hz"]=(s["rows"]-1)*NS/span if span>0 else None
        out[name]=stats
    anchors=[(a,int(r["utc_epoch_ms"])) for r in rec.rows("gnss_epochs") if (a:=clock_anchor(r)) is not None]
    offsets=[(a[1]-wall*1_000_000)/1e6 for a,wall in anchors]
    return {"state":rec.manifest["state"],"streams":out,"gnss_clock_anchors":len(anchors),"gnss_minus_system_ms_median":statistics.median(offsets) if offsets else None}

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="cmd",required=True)
    for name in ("inspect","calibrate","export"):
        q=sub.add_parser(name);q.add_argument("zip")
        if name=="calibrate":
            q.add_argument("--upright",type=float,help="Seconds from first gravity observation")
            q.add_argument("--starboard",type=float)
            q.add_argument("--duration",type=float,default=5)
            q.add_argument("--mount-id");q.add_argument("--output",required=True)
        if name=="export":
            q.add_argument("--clock",choices=["gnss","system"],default="gnss")
            q.add_argument("--calibration");q.add_argument("--confirm-reused-mount")
            q.add_argument("--declination",type=float,help="Independently supplied degrees east-positive, not automatically verified")
            q.add_argument("--output",required=True)
    a=p.parse_args();rec=Recording(a.zip)
    try:
        if a.cmd=="inspect":result=inspect(rec)
        elif a.cmd=="calibrate":
            result=calibration(rec,a)
            with open(a.output,"x",encoding="utf-8") as f:json.dump(result,f,indent=2)
        else:result=export(rec,a)
        print(json.dumps(result,indent=2))
    finally:rec.close()

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,zipfile.BadZipFile) as e:
        print(f"Error: {e}",file=sys.stderr);sys.exit(1)
